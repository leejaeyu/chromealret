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
            data_id = anchor.get("data-product-id") or anchor.get("data-pid")
            classes = " ".join(anchor.get("class", []))
            product_like = bool(data_id or "product" in classes.casefold() or "product" in (anchor.get("href") or "").casefold())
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
        image = soup.select_one("img[data-large-img], .product-detail img")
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

        def options(selector: str, value_attr: str = "data-url") -> list[dict]:
            result = []
            for button in soup.select(selector):
                label = " ".join(button.get_text(" ", strip=True).split())
                aria_label = " ".join(str(button.get("aria-label") or "").split())
                if not label or label.casefold() == "selected":
                    label = re.sub(r"^select\s+(?:color|size)\s+", "", aria_label, flags=re.IGNORECASE).strip() or label
                value = button.get("data-value") or button.get("aria-describedby") or button.get(value_attr) or label
                url = self._resolve_url(page_url, button.get("data-url")) or ""
                disabled = button.has_attr("disabled") or any("disabled" in c.casefold() or "unavailable" in c.casefold() for c in button.get("class", []))
                if label or value:
                    result.append({"label": label or str(value), "value": str(value), "url": url, "available": not disabled})
            return result

        colors = options("button.swatch-attribute.colorVal-attribute, button.swatch-attribute.color-attribute")
        sizes = options("button.swatch-attribute.size-attribute")
        return {
            "product_id": product_id,
            "name": name,
            "price": price,
            "currency": "USD",
            "image_url": self._resolve_url(page_url, image_url) or image_url,
            "url": canonical_url(page_url),
            "cart_add_url": cart_url,
            "cart_url": "https://www.chromehearts.com/cart",
            "colors": colors,
            "sizes": sizes,
            "available": available,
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
