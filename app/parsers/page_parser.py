from __future__ import annotations

import re
import json
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from app.models import ObservedElement, canonical_url, normalize_name


STATE_CHANGING_LABELS = {"add to bag", "buy", "checkout", "login", "submit", "delete", "remove"}


class PageParseError(ValueError):
    pass


class PageParser:
    """Extract stable, read-only page graph elements without relying on CSS IDs."""

    def classify_page(self, html: str, page_url: str) -> str:
        """Classify a discovered SHOP destination before product notifications.

        A tab can land on a product detail page or on a product listing.  The
        DOM is the source of truth, with the ``.html`` URL as a fallback for
        redirects where the server has rendered a detail document without a
        product link graph.
        """
        soup = BeautifulSoup(html or "", "html.parser")
        if urlsplit(page_url).path.casefold().endswith(".html") or soup.select_one(".product-detail[data-pid]"):
            return "DETAIL"
        if soup.select_one(".product[data-pid], .product-tile, .product-card, a.pdp-link-image"):
            return "LIST"
        return "PAGE"

    def scan(self, html: str, page_url: str) -> list[ObservedElement]:
        if not html or not html.strip():
            raise PageParseError("empty page HTML")
        soup = BeautifulSoup(html, "html.parser")
        elements: list[ObservedElement] = []
        seen: set[tuple[str, str]] = set()
        for anchor in soup.find_all("a"):
            raw_href = anchor.get("href") or self._onclick_url(anchor.get("onclick"))
            href = self._resolve_url(page_url, raw_href)
            text = " ".join(anchor.get_text(" ", strip=True).split())
            product_parent = anchor.find_parent(
                lambda candidate: isinstance(candidate, Tag) and (
                    candidate.get("data-pid") or any("product" in str(value).casefold() for value in candidate.get("class", []))
                )
            )
            data_id = anchor.get("data-product-id") or anchor.get("data-pid") or (product_parent.get("data-pid") if product_parent else None)
            classes = " ".join(anchor.get("class", []))
            product_like = bool(data_id or "product" in classes.casefold() or "product" in (anchor.get("href") or "").casefold())
            if not product_like and href and product_parent:
                product_like = urlsplit(href).path.casefold().endswith(".html")
            if href and not self._is_internal(page_url, href):
                continue
            element_type = "PRODUCT" if product_like else "INTERNAL_LINK"
            if not href and not text:
                continue
            identity_value = href or f"text:{normalize_name(text)}"
            identity = f"{element_type.lower()}:{data_id or identity_value}"
            key = (element_type, identity)
            if key in seen:
                continue
            seen.add(key)
            elements.append(ObservedElement(page_url, element_type, identity, text, href,
                                             self._section(anchor), "PAGE_NAVIGATION", "PRODUCT" if product_like else "UNKNOWN",
                                             payload_extra={"stock_status": self._stock_status(anchor)} if product_like and self._stock_status(anchor) else None,
                                             aria_label=anchor.get("aria-label")))
        for button in soup.select("button, [role='button']"):
            if not isinstance(button, Tag):
                continue
            text = " ".join(button.get_text(" ", strip=True).split())
            aria = button.get("aria-label") or ""
            href = self._resolve_url(page_url, self._onclick_url(button.get("onclick")))
            label = normalize_name(aria or text)
            if not label and not href:
                continue
            action = "STATE_CHANGE" if label in STATE_CHANGING_LABELS else ("BUTTON_NAVIGATION" if href else "CONTENT_REVEAL")
            identity = f"button:{normalize_name(aria)}|{normalize_name(text)}|{href or ''}|{self._section(button) or ''}"
            key = ("BUTTON", identity)
            if key in seen:
                continue
            seen.add(key)
            elements.append(ObservedElement(page_url, "BUTTON", identity, text or aria, href,
                                             self._section(button), action, "UNKNOWN", aria_label=aria or None))
        if not elements and not soup.find(["main", "section", "article"]):
            raise PageParseError("page has no trustworthy content container")
        return elements

    def product_purchase_roots(self, html: str) -> list[Tag]:
        """Return isolated purchase areas, not their shared product-set wrapper.

        A parent with its own metadata is still a product, but must not inherit
        the metadata/options of a nested purchase area. Keep this selection
        shared by discovery and stock probing so they agree on product scope.
        """
        soup = BeautifulSoup(html or "", "html.parser")
        selector = ".product-detail[data-pid], .product[data-pid]"
        roots: list[Tag] = list(soup.select(selector))
        if not roots:
            for metadata in soup.select("[data-pid][data-name]"):
                root = metadata
                for parent in metadata.parents:
                    if not isinstance(parent, Tag):
                        continue
                    classes = {str(value).casefold() for value in parent.get("class", [])}
                    has_cart = bool(parent.select_one("input.add-to-cart-url, button.add-to-cart, form[action*='Cart-AddProduct']"))
                    if parent.get("data-pid") == metadata.get("data-pid") and ("product-detail" in classes or has_cart):
                        root = parent
                        break
                roots.append(root)
        isolated: list[Tag] = []
        for root in roots:
            if root.select(selector):
                root = BeautifulSoup(str(root), "html.parser").find()
                # Reverse order keeps nested nodes valid until removed.
                for child in reversed(root.select(selector)):
                    child.decompose()
                if not root.get("data-name") and not root.select_one("[data-pid][data-name]"):
                    continue
            isolated.append(root)
        return isolated

    def extract_product_details_many(self, html: str, page_url: str) -> list[dict]:
        """Extract each independent product once, even if rendered twice."""
        roots = self.product_purchase_roots(html)
        if not roots:
            details = self.extract_product_details(html, page_url)
            return [details] if details.get("product_id") or details.get("name") else []
        products: list[dict] = []
        seen: set[str] = set()
        for root in roots:
            details = self.extract_product_details(str(root), page_url)
            identity = str(details.get("product_id") or root.get("data-pid") or "")
            if identity and identity in seen:
                continue
            seen.add(identity)
            products.append(details)
        return products

    def extract_product_details(self, html: str, page_url: str) -> dict:
        """Extract product/option data used by the Telegram cart flow.

        This deliberately remains a read-only HTML parser.  Variation IDs are
        resolved later, immediately before the cart request, so stale buttons
        cannot add a sold-out option.
        """
        soup = BeautifulSoup(html or "", "html.parser")
        metadata = soup.select_one(".product-metadata[data-pid]") or soup.select_one("[data-pid][data-name]")
        product_id = (metadata.get("data-pid") if metadata else "") or ""
        name = (metadata.get("data-name") if metadata else "") or ""
        price = (metadata.get("data-price") if metadata else "") or ""
        image_url = ""
        image = soup.select_one("img[data-large-img], .product-detail img, .product-tile img.tile-image")
        if image:
            image_url = image.get("data-large-img") or image.get("src") or ""
        cart_url = ""
        cart_input = soup.select_one("input.add-to-cart-url")
        if cart_input:
            cart_url = self._resolve_url(page_url, cart_input.get("value")) or ""

        json_product = {}
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                value = json.loads(script.get_text(strip=True))
            except (TypeError, ValueError):
                continue
            values = value if isinstance(value, list) else [value]
            for candidate in values:
                if isinstance(candidate, dict) and (candidate.get("@type") == "Product" or "offers" in candidate):
                    json_product = candidate
                    break
            if json_product:
                break
        name = name or str(json_product.get("name") or "").strip()
        product_id = product_id or str(json_product.get("sku") or "").strip()
        offers = json_product.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        price = price or str(offers.get("price") or "").strip()
        if not image_url and json_product.get("image"):
            image_url = json_product["image"][0] if isinstance(json_product["image"], list) else str(json_product["image"])
        availability = str(offers.get("availability") or "").casefold()
        available = availability not in {"", "http://schema.org/soldout", "https://schema.org/soldout"}
        if not availability:
            available = bool(soup.select("button.swatch-attribute, .add-to-cart-url"))
            if not available and soup.select_one(".product-tile, a.pdp-link-image"):
                card_text = soup.get_text(" ", strip=True).casefold()
                available = not any(marker in card_text for marker in ("sold out", "out of stock", "unavailable"))

        product_url = canonical_url(page_url)
        product_link = soup.select_one("a.pdp-link-image[href], a.product-tile[href]")
        if product_link:
            product_url = self._resolve_url(page_url, product_link.get("href")) or product_url

        def options(selector: str, value_attr: str = "data-url") -> list[dict]:
            is_size = "size" in selector.casefold()
            size_labels = {"SML": "S", "MED": "M", "LRG": "L", "1XL": "XL", "2XL": "XXL"}
            result = []
            for button in soup.select(selector):
                label = " ".join(button.get_text(" ", strip=True).split())
                aria_label = " ".join(str(button.get("aria-label") or "").split())
                # Chrome Hearts appends the state marker to the visible text
                # (for example, ``S selected``).  It is state, not an option
                # label, and must never be sent to Telegram.
                label = re.sub(r"\bselected\b", "", label, flags=re.IGNORECASE).strip()
                if not label or label.casefold().startswith("http"):
                    label = re.sub(r"^select\s+(?:color|size)\s+", "", aria_label, flags=re.IGNORECASE).strip() or label
                swatch_value = button.get("data-swatchid")
                swatch_image = button.select_one("img[alt]")
                if not label and swatch_image:
                    label = " ".join(str(swatch_image.get("alt") or "").split())
                value = swatch_value or button.get("data-value") or button.get("aria-describedby") or button.get(value_attr) or label
                url = self._resolve_url(page_url, button.get("data-pdpurl") or button.get("data-url")) or ""
                disabled = button.has_attr("disabled") or any("disabled" in c.casefold() or "unavailable" in c.casefold() for c in button.get("class", []))
                if is_size and str(value).upper() in size_labels:
                    label = size_labels[str(value).upper()]
                if label or value:
                    result.append({"label": label or str(value), "value": str(value), "url": url, "available": not disabled})
            return result

        colors = options("button.swatch-attribute.colorVal-attribute, button.swatch-attribute.color-attribute, button.swatch-plp")
        sizes = options("button.swatch-attribute.size-attribute")
        return {
            "product_id": product_id,
            "master_product_id": product_id,
            "name": name,
            "price": price,
            "currency": "USD",
            "image_url": self._resolve_url(page_url, image_url) or image_url,
            "url": product_url,
            "cart_add_url": cart_url,
            "cart_url": "https://www.chromehearts.com/cart",
            "colors": colors,
            "sizes": sizes,
            "available": available,
        }

    def extract_variation_details(self, payload: dict, page_url: str = "") -> dict:
        """Normalize Demandware Product-Variation JSON into cart-flow options.

        ``value`` is the internal option code, ``displayValue`` is the human
        label, and ``selected``/``selectable`` are state flags.  URLs are kept
        only as request targets; they are never used as button labels.
        """
        product = payload.get("product") if isinstance(payload, dict) else None
        if not isinstance(product, dict):
            return {}

        size_labels = {"SML": "S", "MED": "M", "LRG": "L", "1XL": "XL", "2XL": "XXL"}

        def normalize(attribute: dict) -> list[dict]:
            is_size = str(attribute.get("id") or attribute.get("attributeId") or "").casefold() == "size"
            values = attribute.get("values") or []
            result = []
            seen = set()
            for item in values:
                if not isinstance(item, dict):
                    continue
                value = str(item.get("value") or "").strip()
                if not value or value in seen:
                    continue
                seen.add(value)
                label = str(item.get("displayValue") or value).strip()
                label = re.sub(r"\bselected\b", "", label, flags=re.IGNORECASE).strip()
                if is_size:
                    label = size_labels.get(value.upper(), label)
                result.append({
                    "label": label or value,
                    "value": value,
                    "url": self._resolve_url(page_url, str(item.get("url") or "")) or str(item.get("url") or ""),
                    "available": bool(item.get("selectable", True)),
                    "selected": bool(item.get("selected", False)),
                })
            return result

        attributes = product.get("variationAttributes") or []
        colors = []
        sizes = []
        for attribute in attributes:
            if not isinstance(attribute, dict):
                continue
            attribute_id = str(attribute.get("id") or attribute.get("attributeId") or "").casefold()
            values = normalize(attribute)
            if "color" in attribute_id:
                colors = values
            elif attribute_id == "size" or "size" in attribute_id:
                sizes = values
        return {
            "product_id": str(product.get("id") or ""),
            "name": str(product.get("productName") or ""),
            "price": str(product.get("price") or product.get("renderedPrice") or ""),
            "colors": colors,
            "sizes": sizes,
            "available": bool(product.get("available", True)),
            "ready_to_order": bool(product.get("readyToOrder", False)),
        }

    def _resolve_url(self, page_url: str, raw: str | None) -> str | None:
        if not raw:
            return None
        return canonical_url(urljoin(page_url, raw))

    def _is_internal(self, page_url: str, href: str) -> bool:
        source_host = urlsplit(page_url).netloc.casefold()
        target_host = urlsplit(href).netloc.casefold()
        return not target_host or target_host == source_host

    def _section(self, element: Tag) -> str | None:
        parent = element.find_parent(["section", "article", "main", "header", "nav"])
        if not parent:
            return None
        heading = parent.find(["h1", "h2", "h3", "h4"])
        return " ".join(heading.get_text(" ", strip=True).split()) if heading else parent.get("aria-label")

    def _stock_status(self, element: Tag) -> str | None:
        card = element.find_parent(["article", "li"])
        if card is None:
            for parent in element.parents:
                if isinstance(parent, Tag) and any("product" in cls.casefold() or "card" in cls.casefold() for cls in parent.get("class", [])):
                    card = parent
                    break
        card = card or element
        text = " ".join(card.get_text(" ", strip=True).split()).casefold()
        if any(token in text for token in ("sold out", "out of stock", "unavailable")):
            return "SOLD_OUT"
        if any(token in text for token in ("add to bag", "in stock", "available")):
            return "AVAILABLE"
        return None

    def _onclick_url(self, onclick: str | None) -> str | None:
        if not onclick:
            return None
        match = re.search(r"(?:location(?:\.href)?|window\.open)\s*\(?\s*['\"]([^'\"]+)", onclick)
        return canonical_url(match.group(1)) if match else None
