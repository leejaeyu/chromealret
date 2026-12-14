from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import replace
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from bs4 import BeautifulSoup

from app.database import Repository
from app.models import MenuItem, ObservedElement
from app.parsers import PageParseError, PageParser

logger = logging.getLogger(__name__)


class PageScanService:
    """Scan discovered category/detail pages with the existing HTTP session.

    The scanner is deliberately read-only.  It never clicks a state-changing
    control; JavaScript/browser interaction can be layered on later for pages
    that explicitly require it.  A failed page does not call the repository,
    so missing counters are not advanced on HTTP or parser errors.
    """

    def __init__(self, fetcher, parser: PageParser, repository: Repository,
                 source: str, confirmation_count: int = 2,
                 max_category_pages: int = 20, max_detail_pages: int = 20,
                 category_interval_seconds: int | None = None,
                 detail_interval_seconds: int | None = None,
                 notify_disappearances: bool = False) -> None:
        self.fetcher = fetcher
        self.parser = parser
        self.repository = repository
        self.source = source
        self.confirmation_count = max(1, confirmation_count)
        self.max_category_pages = max(1, max_category_pages)
        self.max_detail_pages = max(0, max_detail_pages)
        self.category_interval_seconds = category_interval_seconds
        self.detail_interval_seconds = detail_interval_seconds
        self.notify_disappearances = notify_disappearances
        self._last_category_scan = 0.0
        self._last_detail_scan = 0.0
        self._known_detail_urls: set[str] = set()
        self._product_details_cache: dict[str, list[dict]] = {}
        self._visited_pages: set[str] = set()
        self._detail_cursor = 0
        self._category_urls_seen: set[str] = set()

    @staticmethod
    def _detail_page_url(url: str) -> str:
        """Use one page target for query variants of the same product URL."""
        parts = urlsplit(url)
        query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                 if not key.casefold().startswith("dwvar_") and key.casefold() != "quantity"]
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))

    def scan(self, items: Iterable[MenuItem], emit_new: bool = True) -> list[dict]:
        now = time.monotonic()
        self._product_details_cache.clear()
        self._visited_pages.clear()
        # Persisted targets survive restarts and remain eligible after a tab
        # disappears. Rotate the bounded detail batch so no target starves.
        self._known_detail_urls.update(self._detail_page_url(url) for url in self.repository.known_product_pages())
        category_due = self.category_interval_seconds is None or now - self._last_category_scan >= self.category_interval_seconds
        detail_due = self.detail_interval_seconds is None or now - self._last_detail_scan >= self.detail_interval_seconds
        category_urls = []
        seen: set[str] = set()
        for item in items:
            if not item.url or item.url in seen:
                continue
            seen.add(item.url)
            category_urls.append(item.url)
            if len(category_urls) >= self.max_category_pages:
                break

        events: list[dict] = []
        new_urls = set(category_urls) - self._category_urls_seen
        self._category_urls_seen = set(category_urls)
        if not category_due and not detail_due and not new_urls:
            return []
        if category_due or new_urls:
            if category_due:
                self._last_category_scan = now
            for url in category_urls:
                if not category_due and url not in new_urls:
                    continue
                parsed, page_events = self._scan_one(url, "CATEGORY", emit_new)
                events.extend(page_events)
                for element in parsed:
                    if element.element_type == "PRODUCT" and element.href:
                        self._known_detail_urls.add(self._detail_page_url(element.href))

        if detail_due:
            self._last_detail_scan = now
            urls = sorted(self._known_detail_urls)
            start = self._detail_cursor % len(urls) if urls else 0
            batch = (urls[start:] + urls[:start])[:self.max_detail_pages]
            self._detail_cursor += len(batch)
            for url in batch:
                _, page_events = self._scan_one(url, "PRODUCT", emit_new)
                events.extend(page_events)
        events.extend(self.repository.finalize_product_absence(self.source, self.notify_disappearances))
        return events

    def _scan_one(self, url: str, page_type: str, emit_new: bool):
        try:
            result = self.fetcher.fetch_url(url)
            if result.status_code != 200 or not result.html:
                self.repository.mark_page_unknown(url, page_type)
                return [], []
            # A SHOP item can point straight at a product detail page.  The
            # HTTP client follows redirects, so classify the final document
            # from its resolved .html URL before parsing it.  Without this,
            # the detail page is treated as a category and its purchase roots
            # are never promoted to product observations.
            resolved_url = getattr(result, "final_url", None) or url
            effective_page_type = page_type
            page_kind = self.parser.classify_page(result.html, resolved_url)
            if page_type == "CATEGORY" and page_kind == "DETAIL":
                effective_page_type = "PRODUCT"
                url = resolved_url
            elif effective_page_type == "PRODUCT":
                page_kind = "DETAIL"
            page_key = self._detail_page_url(url)
            if page_key in self._visited_pages:
                return [], []
            self._visited_pages.add(page_key)
            # Parse current HTML, never a process-lifetime cached product.
            self._product_details_cache[url] = [
                product for product in self.parser.extract_product_details_many(result.html, resolved_url)
                if product.get("name") and product.get("product_id")
            ]
            elements = self.parser.scan(result.html, url)
            if effective_page_type == "CATEGORY" and page_kind == "PAGE":
                soup = BeautifulSoup(result.html, "html.parser")
                if not soup.select_one(".product-grid, .search-results, .no-results-message, section[aria-label='Featured products']"):
                    raise PageParseError("category response has no trustworthy product listing")
            # A product detail page may contain recommendation links. The
            # purchase areas for the current page are added from validated
            # roots below; recommendation links must not create duplicate
            # discovery events for the same Master Product ID.
            if effective_page_type == "PRODUCT":
                elements = [element for element in elements if element.element_type != "PRODUCT"]
            # Enrich product discovery events from the real detail page so a
            # Telegram cart offer is only sent when name/price/image/options
            # have actually been confirmed.  Failures are intentionally
            # non-fatal: the normal LEVEL1-4 alert still works.
            enriched = []
            for element in elements:
                if element.element_type != "PRODUCT" or not element.href:
                    enriched.append(element)
                    continue
                details = self._product_details_cache.get(element.href)
                if details is None:
                    details = self._load_product_details_many(element.href)
                    self._product_details_cache[element.href] = details
                if details:
                    for position, product in enumerate(details):
                        master_id = str(product.get("master_product_id") or product.get("product_id") or position)
                        final_url = product.get("url") or element.href
                        extra = dict(element.payload_extra or {})
                        extra["product"] = product
                        extra["master_product_id"] = master_id
                        extra["discovered_href"] = element.href
                        extra["final_url"] = final_url
                        extra["page_kind"] = page_kind
                        enriched.append(replace(
                            element,
                            identity_key=f"{element.identity_key}|product:{master_id}",
                            text=product.get("name") or element.text,
                            href=final_url,
                            payload_extra=extra,
                        ))
                else:
                    enriched.append(element)
            elements = enriched
            product_elements = [element for element in elements if element.element_type == "PRODUCT"]
            if page_kind == "LIST" and product_elements:
                unique_product_keys: dict[str, int] = {}
                for element in product_elements:
                    product = (element.payload_extra or {}).get("product") or {}
                    key = str((element.payload_extra or {}).get("master_product_id") or
                              product.get("master_product_id") or product.get("product_id") or element.href or element.identity_key)
                    unique_product_keys.setdefault(key, len(unique_product_keys) + 1)
                total_products = len(unique_product_keys)
                for index, element in enumerate(elements):
                    if element.element_type != "PRODUCT":
                        continue
                    product = (element.payload_extra or {}).get("product") or {}
                    key = str((element.payload_extra or {}).get("master_product_id") or
                              product.get("master_product_id") or product.get("product_id") or element.href or element.identity_key)
                    extra = dict(element.payload_extra or {})
                    extra["list_index"] = unique_product_keys[key]
                    extra["list_count"] = total_products
                    elements[index] = replace(element, payload_extra=extra)
            # A detail URL can itself contain multiple independent purchase
            # areas and may not have product links in its anchor graph. Add
            # one synthetic product observation per validated product root.
            if effective_page_type == "PRODUCT":
                details = self._product_details_cache.get(url)
                if details is None:
                    details = self._load_product_details_many(url)
                    self._product_details_cache[url] = details
                if not details and not (
                    urlsplit(resolved_url).path in {"", "/"}
                    and urlsplit(url).path not in {"", "/"}
                    and urlsplit(resolved_url).hostname == urlsplit(url).hostname
                ):
                    raise PageParseError("detail page has no validated product roots")
                observed_ids = {
                    str((element.payload_extra or {}).get("master_product_id") or "")
                    for element in elements if element.element_type == "PRODUCT"
                }
                for position, product in enumerate(details):
                    master_id = str(product.get("master_product_id") or product.get("product_id") or position)
                    if master_id in observed_ids:
                        continue
                    observed_ids.add(master_id)
                    final_url = product.get("url") or url
                    elements.append(ObservedElement(
                        page_url=url,
                        element_type="PRODUCT",
                        identity_key=f"product-detail:{url}|product:{master_id}",
                        text=product.get("name") or master_id,
                        href=final_url,
                        parent_section="PRODUCT_DETAIL",
                        action_type="PAGE_NAVIGATION",
                        node_type="PRODUCT",
                        payload_extra={
                            "product": product,
                            "master_product_id": master_id,
                            "discovered_href": url,
                            "final_url": final_url,
                            "page_kind": page_kind,
                        },
                    ))
            reveal_fetcher = getattr(self.fetcher, "fetch_url_with_reveals", None)
            if reveal_fetcher and any(element.action_type == "CONTENT_REVEAL" for element in elements):
                revealed = reveal_fetcher(url)
                if revealed.status_code == 200 and revealed.html:
                    merged = {element.identity_key: element for element in elements}
                    for element in self.parser.scan(revealed.html, url):
                        if element.identity_key not in merged:
                            element = replace(element, payload_extra={"revealed": True})
                        merged[element.identity_key] = element
                    elements = list(merged.values())
            events = self.repository.observe_page_elements(
                url, elements, self.source, self.confirmation_count, page_type=effective_page_type,
                emit_new=emit_new,
                notify_disappearances=self.notify_disappearances,
                defer_missing=True,
            )
            logger.info("page observation url=%s final_url=%s kind=%s products=%d events=%s",
                        url, resolved_url, page_kind,
                        sum(e.element_type == "PRODUCT" for e in elements),
                        [event["event_type"] for event in events])
            return elements, events
        except Exception as exc:
            # A definitive missing detail response counts once per scan;
            # blocked/partial/unparseable responses remain UNKNOWN.
            if page_type == "PRODUCT" and any(code in str(exc) for code in ("HTTP 404", "HTTP 410")):
                key = self._detail_page_url(url)
                if key not in self._visited_pages:
                    self._visited_pages.add(key)
                    events = self.repository.observe_page_elements(
                        url, [], self.source, self.confirmation_count, page_type="PRODUCT",
                        notify_disappearances=self.notify_disappearances, defer_missing=True,
                    )
                    logger.info("page observation absent url=%s reason=%s", url, exc)
                    return [], events
            self.repository.mark_page_unknown(url, page_type)
            logger.warning("page scan skipped url=%s error=%s", url, exc)
            return [], []

    def _load_product_details_many(self, url: str) -> list[dict]:
        try:
            result = self.fetcher.fetch_url(url)
            if result.status_code != 200 or not result.html:
                return []
            final_url = getattr(result, "final_url", None) or url
            details = self.parser.extract_product_details_many(result.html, final_url)
            # Sold-out is an inventory state, not proof of disappearance.
            return [product for product in details if product.get("name") and product.get("product_id")]
        except Exception as exc:
            logger.debug("product detail enrichment skipped url=%s error=%s", url, exc)
            return []

    def _load_product_details(self, url: str) -> dict | None:
        """Compatibility helper for callers that only need the first product."""
        return (self._load_product_details_many(url) or [None])[0]
