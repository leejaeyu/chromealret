from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import logging
import re
import threading
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
import httpx

from app.database import Repository
from app.parsers import PageParser
from app.models import ObservedElement


logger = logging.getLogger(__name__)


class StockProbeError(RuntimeError):
    def __init__(self, code: str, message: str, circuit_seconds: int = 0) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.circuit_seconds = circuit_seconds


class StockProbeService:
    """Read-only SFCC stock-boundary monitor.

    Product variants are discovered from server-provided Product-Variation
    URLs. Attribute names are deliberately opaque: size, color, shoe size,
    one-size and future attributes all use the same generic representation.
    """

    ALLOWED_HOST = "www.chromehearts.com"
    VARIATION_PATH_SUFFIX = "/Product-Variation"

    def __init__(self, repository: Repository, client,
                 interval_seconds: int = 180, quantity_cap: int = 1000,
                 request_interval_seconds: float = 1.0,
                 max_requests_per_run: int = 120,
                 max_variant_urls: int = 500,
                 max_variants: int = 200) -> None:
        self.repository = repository
        self.client = client
        self.interval_seconds = max(30, interval_seconds)
        self.quantity_cap = max(1, quantity_cap)
        self.request_interval_seconds = max(0.0, request_interval_seconds)
        self.max_requests_per_run = max(2, max_requests_per_run)
        self.max_variant_urls = max(1, max_variant_urls)
        self.max_variants = max(1, max_variants)
        self._lock = threading.Lock()
        self._last_request_at = 0.0
        self._request_count = 0
        self._blocked_until = 0.0
        self._worker_round = 0

    def enqueue_events(self, events: list[dict]) -> int:
        """Apply product appearance events to the durable tracking lifecycle."""
        updated = 0
        for event in events:
            event_type = event.get("event_type")
            if event_type not in {"NEW_PRODUCT", "PRODUCT_REAPPEARED", "PRODUCT_DISAPPEARED"}:
                continue
            data = event.get("new") or event.get("old") or {}
            product = data.get("product") if isinstance(data.get("product"), dict) else {}
            url = product.get("url") or data.get("final_url") or data.get("href")
            key = str(
                product.get("master_product_id") or product.get("product_id")
                or data.get("master_product_id") or data.get("node_identity") or ""
            ).strip()
            if key.startswith("product:"):
                key = key.split(":", 1)[1]
            if not key:
                identity = str(data.get("identity_key") or event.get("menu_identity") or "")
                match = re.search(r"(?:^|\|)product:([^|]+)$", identity)
                key = match.group(1) if match else ""
            if event_type == "PRODUCT_DISAPPEARED":
                updated += self.repository.disable_stock_probe(key or None, str(url) if url else None)
                continue
            if not key or not self._is_product_url(str(url or "")):
                continue
            name = str(product.get("name") or data.get("text") or data.get("name") or "").strip()
            self.repository.schedule_stock_probe(key, str(url), name, self.interval_seconds)
            updated += 1
        return updated

    def run_due_once(self) -> dict:
        if not self._lock.acquire(blocking=False):
            return {"result": "SKIPPED", "reason": "stock worker is already running"}
        try:
            if time.monotonic() < self._blocked_until:
                return {"result": "CIRCUIT_OPEN"}
            self._worker_round += 1
            # Reserve capacity for disappeared products even while an active
            # product repeatedly fails or the initial queue is large.
            if self._worker_round % 6 == 0:
                presence_job = self.repository.claim_due_stock_presence_job()
                if presence_job is not None:
                    self._request_count = 0
                    return self._check_presence(presence_job)
            job = self.repository.claim_due_stock_job()
            if job is None:
                presence_job = self.repository.claim_due_stock_presence_job()
                if presence_job is None:
                    return {"result": "IDLE"}
                self._request_count = 0
                return self._check_presence(presence_job)
            self._request_count = 0
            try:
                variants, observations = self._probe_product(job)
                if not variants:
                    raise StockProbeError("NO_VARIANTS", "no server-confirmed variants were discovered")
                events = self.repository.complete_stock_probe(job["id"], variants, observations)
                return {
                    "result": "SUCCESS", "job_id": job["id"],
                    "variants": len(variants), "observations": len(observations),
                    "requests": self._request_count, "events": events,
                }
            except StockProbeError as exc:
                if exc.circuit_seconds:
                    self._blocked_until = time.monotonic() + exc.circuit_seconds
                # Only the presence scanner ends an appearance, after two
                # independent observations. A failed quantity request cannot.
                delay = exc.circuit_seconds or self.interval_seconds
                self.repository.fail_stock_probe(job["id"], str(exc), delay)
                logger.warning("stock probe failed product=%s error=%s", job["product_key"], exc)
                return {"result": "FAILED", "job_id": job["id"], "error": str(exc)}
            except Exception as exc:
                self.repository.fail_stock_probe(job["id"], f"{type(exc).__name__}: {exc}")
                logger.exception("stock probe failed product=%s", job["product_key"])
                return {"result": "FAILED", "job_id": job["id"], "error": f"{type(exc).__name__}: {exc}"}
        finally:
            self._lock.release()

    def _check_presence(self, job: dict) -> dict:
        try:
            html = self._get_text(str(job["product_url"]))
            details = PageParser().extract_product_details_many(html, str(job["product_url"]))
            found = any(str(p.get("master_product_id") or p.get("product_id")) == str(job["product_key"]) for p in details)
            seeds = self._variation_urls_from_html(html, str(job["product_url"]))
            matching_seed = not details and any(
                dict(parse_qsl(urlsplit(url).query)).get("pid") == str(job["product_key"])
                for url in seeds
            )
            if not found and not matching_seed:
                self.repository.defer_stock_presence(job["id"], "PRODUCT_NOT_CONFIRMED")
                return {"result": "STILL_DISABLED", "job_id": job["id"]}
            self.repository.start_new_stock_appearance(job["id"])
            events = []
            if found:
                url = str(job["product_url"])
                elements = []
                for product in details:
                    key = str(product.get("master_product_id") or product.get("product_id") or "")
                    if not key:
                        continue
                    elements.append(ObservedElement(
                        url, "PRODUCT", f"product-detail:{url}|product:{key}",
                        product.get("name") or key, url,
                        "PRODUCT_DETAIL", "PAGE_NAVIGATION", "PRODUCT",
                        payload_extra={"product": product, "master_product_id": key, "page_kind": "DETAIL"},
                    ))
                # This is a full-page observation; omitting siblings would
                # incorrectly count them as missing on each presence check.
                events = self.repository.observe_page_elements(url, elements, "stock-presence", page_type="PRODUCT")
            return {"result": "NEW_APPEARANCE", "job_id": job["id"], "events": events}
        except StockProbeError as exc:
            if exc.circuit_seconds:
                self._blocked_until = time.monotonic() + exc.circuit_seconds
            self.repository.defer_stock_presence(job["id"], str(exc))
            return {"result": "STILL_DISABLED", "job_id": job["id"], "reason": exc.code}
        except Exception as exc:
            self.repository.defer_stock_presence(job["id"], f"{type(exc).__name__}: {exc}")
            return {"result": "STILL_DISABLED", "job_id": job["id"], "reason": type(exc).__name__}

    def _probe_product(self, job: dict) -> tuple[list[dict], list[dict]]:
        product_url = str(job["product_url"])
        if not self._is_product_url(product_url):
            raise StockProbeError("INVALID_PRODUCT_URL", product_url)
        html = self._get_text(product_url)
        scoped_html = self._product_html(html, product_url, str(job["product_key"]))
        seeds = self._variation_urls_from_html(scoped_html, product_url)
        allowed_pids = {str(job["product_key"])} | {self._request_pid(url) for url in seeds}
        # Simple/one-size products have no swatch URLs. Derive the read-only
        # sibling route only from this page's own SFCC cart endpoint and PID.
        if not seeds:
            soup = BeautifulSoup(scoped_html, "html.parser")
            root = soup.select_one(".product-detail[data-pid]")
            cart = soup.select_one("input.add-to-cart-url[value]")
            if root and str(root.get("data-pid")) == str(job["product_key"]) and cart:
                endpoint = urljoin(product_url, str(cart.get("value")))
                parts = urlsplit(endpoint)
                if parts.hostname == self.ALLOWED_HOST and parts.path.endswith("/Cart-AddProduct"):
                    seeds.append(urlunsplit((parts.scheme, parts.netloc,
                        parts.path.removesuffix("/Cart-AddProduct") + self.VARIATION_PATH_SUFFIX,
                        urlencode({"pid": job["product_key"]}), "")))
        for variant in self.repository.stock_variants(job["product_key"]):
            if self._is_variation_url(variant["probe_url"]) and self._request_pid(variant["probe_url"]) in allowed_pids:
                seeds.append(variant["probe_url"])
        if not seeds:
            raise StockProbeError("NO_VARIATION_URL", "product page did not expose Product-Variation URLs")

        queue = deque(self._quantity_url(url, 1) for url in seeds)
        seen_urls: set[str] = set()
        variants: dict[str, dict] = {}
        quantity_one: dict[str, dict] = {}
        while queue:
            url = queue.popleft()
            identity = self._canonical_request_url(url)
            if identity in seen_urls:
                continue
            if len(seen_urls) >= self.max_variant_urls:
                raise StockProbeError("VARIANT_GRAPH_LIMIT", f"more than {self.max_variant_urls} option URLs")
            seen_urls.add(identity)
            payload = self._get_json(url)
            product = self._product(payload)
            master_id = str(product.get("masterProductId") or "")
            if master_id and master_id not in allowed_pids:
                raise StockProbeError("PRODUCT_MISMATCH", "response belongs to another product family")
            for linked_url in self._variation_urls_from_product(product, product_url):
                if self._request_pid(linked_url) not in allowed_pids:
                    continue
                linked_identity = self._canonical_request_url(linked_url)
                if linked_identity not in seen_urls:
                    queue.append(self._quantity_url(linked_url, 1))
            variant_id = str(product.get("id") or "").strip()
            options = self._selected_options(product)
            product_type = str(product.get("productType") or "").casefold()
            simple = (product_type in {"simple", "standard", "variant"}
                      and not product.get("variationAttributes")
                      and variant_id == str(job["product_key"]))
            if not variant_id or not (simple or (product_type == "variant" and options)):
                continue
            if len(variants) >= self.max_variants and variant_id not in variants:
                raise StockProbeError("VARIANT_LIMIT", f"more than {self.max_variants} variants")
            self._validate_observation(product, 1, variant_id, options)
            variants[variant_id] = {
                "variant_id": variant_id,
                "probe_url": self._quantity_url(url, 1),
                "options": options,
            }
            quantity_one[variant_id] = product

        observations = [
            self._probe_variant(variant, quantity_one.get(variant_id))
            for variant_id, variant in variants.items()
        ]
        return list(variants.values()), observations

    @staticmethod
    def _request_pid(url: str) -> str:
        return dict(parse_qsl(urlsplit(url).query)).get("pid", "")

    def _product_html(self, html: str, page_url: str, product_key: str) -> str:
        """Scope options to an observed purchase root, never the whole set."""
        roots = PageParser().product_purchase_roots(html)
        for root in roots:
            ids = {str(root.get("data-pid") or "")}
            ids.update(str(node.get("data-pid") or "") for node in root.select("[data-pid][data-name]"))
            seeds = self._variation_urls_from_html(str(root), page_url)
            ids.update(self._request_pid(url) for url in seeds)
            if product_key in ids:
                return str(root)
        if roots:
            raise StockProbeError("PRODUCT_NOT_CONFIRMED", "target purchase area is absent from the page")
        # Legacy markup without purchase roots is usable only for explicitly
        # matching PIDs; unrelated recommendations/cached URLs are not seeds.
        soup = BeautifulSoup(html, "html.parser")
        for node in soup.select("[data-defaultvariant-url], [data-url], [data-pdpurl]"):
            for attribute in ("data-defaultvariant-url", "data-url", "data-pdpurl"):
                raw = str(node.get(attribute) or "")
                if raw and self._request_pid(urljoin(page_url, raw)) != product_key:
                    del node[attribute]
        return str(soup)

    def _probe_variant(self, variant: dict, first_product: dict | None) -> dict:
        variant_id = variant["variant_id"]
        options = variant["options"]
        base_url = variant["probe_url"]
        first = first_product or self._product(self._get_json(self._quantity_url(base_url, 1)))
        self._validate_observation(first, 1, variant_id, options)
        checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        common = {
            "variant_id": variant_id, "options": options,
            "quantity_cap": self.quantity_cap, "checked_at": checked_at,
        }
        if first["available"] is False:
            second = self._product(self._get_json(self._quantity_url(base_url, 1)))
            self._validate_observation(second, 1, variant_id, options)
            if second["available"] is False:
                return common | {"status": "OUT_OF_STOCK", "quantity": 0, "lower_bound": None}
            return common | {"status": "UNSTABLE", "quantity": None, "lower_bound": None,
                             "error": "quantity=1 changed from unavailable to available"}

        upper = self._observe(base_url, self.quantity_cap, variant_id, options)
        if upper["available"] is True:
            return common | {"status": "LOWER_BOUND", "quantity": None,
                             "lower_bound": self.quantity_cap}

        low, high = 1, self.quantity_cap
        while high - low > 1:
            mid = (low + high) // 2
            result = self._observe(base_url, mid, variant_id, options)
            if result["available"]:
                low = mid
            else:
                high = mid
        confirmations = [self._observe(base_url, value, variant_id, options)["available"]
                         for value in (low, high, high, low)]
        if confirmations == [True, False, False, True]:
            return common | {"status": "EXACT", "quantity": low, "lower_bound": None}
        return common | {"status": "UNSTABLE", "quantity": None, "lower_bound": None,
                         "error": f"boundary confirmation was {confirmations}"}

    def _observe(self, base_url: str, quantity: int, variant_id: str, options: dict) -> dict:
        product = self._product(self._get_json(self._quantity_url(base_url, quantity)))
        self._validate_observation(product, quantity, variant_id, options)
        return product

    def _validate_observation(self, product: dict, quantity: int,
                              variant_id: str, options: dict) -> None:
        if str(product.get("id") or "") != variant_id:
            raise StockProbeError("VARIANT_CHANGED", f"expected {variant_id}")
        try:
            selected_quantity = int(product.get("selectedQuantity"))
        except (TypeError, ValueError):
            raise StockProbeError("INVALID_QUANTITY", "selectedQuantity is missing") from None
        if selected_quantity != quantity:
            raise StockProbeError("QUANTITY_CHANGED", f"requested {quantity}, got {selected_quantity}")
        if self._selected_options(product) != options:
            raise StockProbeError("OPTIONS_CHANGED", f"variant {variant_id} resolved to different options")
        if product.get("online") is False or (product.get("readyToOrder") is not True and product.get("available") is not False):
            raise StockProbeError("NOT_ORDER_READY", f"variant {variant_id} is not order-ready")
        if not isinstance(product.get("available"), bool):
            raise StockProbeError("INVALID_AVAILABILITY", "response has no boolean available field")

    def _get_text(self, url: str) -> str:
        response = self._request(url, "text/html,application/xhtml+xml")
        return response.text

    def _get_json(self, url: str) -> dict:
        response = self._request(url, "application/json")
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise StockProbeError("INVALID_JSON", str(exc)) from exc
        if not isinstance(payload, dict):
            raise StockProbeError("INVALID_JSON", "top-level response is not an object")
        return payload

    def _request(self, url: str, accept: str):
        if not (self._is_product_url(url) or self._is_variation_url(url)):
            raise StockProbeError("DISALLOWED_URL", url)
        if self.client is None:
            raise StockProbeError("HTTP_CLIENT_UNAVAILABLE", "fetcher has no reusable HTTP client")
        if self._request_count >= self.max_requests_per_run:
            raise StockProbeError("REQUEST_LIMIT", f"more than {self.max_requests_per_run} requests")
        delay = self.request_interval_seconds - (time.monotonic() - self._last_request_at)
        if delay > 0:
            time.sleep(delay)
        self._request_count += 1
        try:
            response = self.client.get(url, headers={"Accept": accept})
        except httpx.TimeoutException as exc:
            raise StockProbeError("HTTP_TIMEOUT", str(exc)) from exc
        except httpx.HTTPError as exc:
            raise StockProbeError("HTTP_ERROR", str(exc)) from exc
        finally:
            self._last_request_at = time.monotonic()
        status = int(response.status_code)
        if status == 429:
            raise StockProbeError("HTTP_429", "rate limited", circuit_seconds=900)
        if status == 403:
            raise StockProbeError("HTTP_403", "access denied", circuit_seconds=900)
        if status != 200:
            raise StockProbeError(f"HTTP_{status}", "unexpected response")
        return response

    @staticmethod
    def _product(payload: dict) -> dict:
        product = payload.get("product")
        if not isinstance(product, dict):
            raise StockProbeError("INVALID_RESPONSE", "product object is missing")
        return product

    @staticmethod
    def _selected_options(product: dict) -> dict:
        selected: dict[str, dict[str, str]] = {}
        for attribute in product.get("variationAttributes") or []:
            if not isinstance(attribute, dict):
                continue
            attribute_id = str(attribute.get("id") or attribute.get("attributeId") or "").strip()
            if not attribute_id:
                continue
            for value in attribute.get("values") or []:
                if isinstance(value, dict) and value.get("selected") is True:
                    selected[attribute_id] = {
                        "name": str(attribute.get("displayName") or attribute_id),
                        "value": str(value.get("value") or value.get("id") or ""),
                        "label": str(value.get("displayValue") or value.get("value") or value.get("id") or ""),
                    }
                    break
        return selected

    def _variation_urls_from_html(self, html: str, page_url: str) -> list[str]:
        soup = BeautifulSoup(html or "", "html.parser")
        urls: list[str] = []
        for node in soup.select("[data-defaultvariant-url], [data-url], [data-pdpurl]"):
            for attribute in ("data-defaultvariant-url", "data-url", "data-pdpurl"):
                raw = str(node.get(attribute) or "").strip()
                url = urljoin(page_url, raw)
                if raw and self._is_variation_url(url):
                    urls.append(url)
        return list(dict.fromkeys(urls))

    def _variation_urls_from_product(self, product: dict, page_url: str) -> list[str]:
        urls: list[str] = []
        for attribute in product.get("variationAttributes") or []:
            if not isinstance(attribute, dict):
                continue
            for value in attribute.get("values") or []:
                if not isinstance(value, dict) or value.get("selectable") is False:
                    continue
                raw = str(value.get("url") or "").strip()
                url = urljoin(page_url, raw)
                if raw and self._is_variation_url(url):
                    urls.append(url)
        return list(dict.fromkeys(urls))

    @classmethod
    def _is_product_url(cls, url: str) -> bool:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.hostname == cls.ALLOWED_HOST and parts.path.casefold().endswith(".html")

    @classmethod
    def _is_variation_url(cls, url: str) -> bool:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.hostname == cls.ALLOWED_HOST and parts.path.endswith(cls.VARIATION_PATH_SUFFIX)

    @staticmethod
    def _quantity_url(url: str, quantity: int) -> str:
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["quantity"] = str(quantity)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))

    @staticmethod
    def _canonical_request_url(url: str) -> str:
        parts = urlsplit(url)
        query = sorted(parse_qsl(parts.query, keep_blank_values=True))
        return urlunsplit((parts.scheme.casefold(), parts.netloc.casefold(), parts.path, urlencode(query), ""))
