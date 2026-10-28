from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import replace
import time

from app.database import Repository
from app.models import MenuItem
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
        self._product_details_cache: dict[str, dict] = {}

    def scan(self, items: Iterable[MenuItem], emit_new: bool = True) -> list[dict]:
        now = time.monotonic()
        category_due = self.category_interval_seconds is None or now - self._last_category_scan >= self.category_interval_seconds
        detail_due = self.detail_interval_seconds is None or now - self._last_detail_scan >= self.detail_interval_seconds
        if not category_due and not detail_due:
            return []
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
        if category_due:
            self._last_category_scan = now
            for url in category_urls:
                parsed, page_events = self._scan_one(url, "CATEGORY", emit_new)
                events.extend(page_events)
                for element in parsed:
                    if element.element_type == "PRODUCT" and element.href:
                        self._known_detail_urls.add(element.href)

        if detail_due:
            self._last_detail_scan = now
            for url in list(self._known_detail_urls)[: self.max_detail_pages]:
                _, page_events = self._scan_one(url, "PRODUCT", emit_new)
                events.extend(page_events)
        return events

    def _scan_one(self, url: str, page_type: str, emit_new: bool):
        try:
            result = self.fetcher.fetch_url(url)
            if result.status_code != 200 or not result.html:
                return [], []
            elements = self.parser.scan(result.html, url)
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
                    details = self._load_product_details(element.href)
                    self._product_details_cache[element.href] = details or {}
                if details:
                    extra = dict(element.payload_extra or {})
                    extra["product"] = details
                    enriched.append(replace(element, payload_extra=extra))
                else:
                    enriched.append(element)
            elements = enriched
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
                url, elements, self.source, self.confirmation_count, page_type=page_type,
                emit_new=emit_new,
                notify_disappearances=self.notify_disappearances,
            )
            return elements, events
        except Exception as exc:
            self.repository.mark_page_unknown(url, page_type)
            logger.warning("page scan skipped url=%s error=%s", url, exc)
            return [], []

    def _load_product_details(self, url: str) -> dict | None:
        try:
            result = self.fetcher.fetch_url(url)
            if result.status_code != 200 or not result.html:
                return None
            details = self.parser.extract_product_details(result.html, url)
            return details if details.get("name") and details.get("available") else None
        except Exception as exc:
            logger.debug("product detail enrichment skipped url=%s error=%s", url, exc)
            return None
