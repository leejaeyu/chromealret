from __future__ import annotations

from bs4 import BeautifulSoup, Tag
from urllib.parse import urljoin

from app.models import MenuItem


class ParseError(ValueError):
    pass


class ShopParser:
    """Parser for the server-rendered Chrome Hearts navigation observed 2026-10-24 KST."""
    BASE_URL = "https://www.chromehearts.com/"

    def parse(self, html: str) -> list[MenuItem]:
        if not html or not html.strip():
            raise ParseError("empty HTML")
        soup = BeautifulSoup(html, "html.parser")
        shop = soup.select_one("#shop")
        if not shop or shop.get_text(" ", strip=True).casefold() != "shop":
            raise ParseError("SHOP navigation anchor (#shop) not found")
        container = shop.find_parent("li")
        if not container:
            raise ParseError("SHOP navigation container not found")

        items: list[MenuItem] = []
        top_nodes = container.find_all("div", class_="b-dropdown-menu", recursive=False)
        if not top_nodes:
            raise ParseError("no direct SHOP menu nodes found")
        for top_position, node in enumerate(top_nodes):
            anchor = node.select_one("a.b-dropdown-menu_item")
            if not anchor:
                continue
            parent_name = anchor.get_text(" ", strip=True)
            parent_url = self._url(anchor.get("href"))
            parent_item = MenuItem.make(parent_name, parent_url, None, None, 0, top_position)
            items.append(parent_item)
            # In the observed DOM, submenu is a sibling directly following the parent div.
            submenu = node.find_next_sibling("div", class_="b-dropdown-sub-menu")
            if submenu and submenu.get("data-dropdown-sub-menu") == anchor.get("id"):
                self._append_submenu(items, submenu, parent_item, 1)
        if not items:
            raise ParseError("SHOP navigation did not contain valid menu links")
        return items

    def _append_submenu(self, items: list[MenuItem], submenu: Tag, parent: MenuItem, depth: int) -> None:
        children = submenu.find_all("div", class_="b-dropdown-menu", recursive=False)
        for child_position, child_node in enumerate(children):
            child_anchor = child_node.select_one("a.b-dropdown-menu_item")
            if not child_anchor:
                continue
            child = MenuItem.make(
                child_anchor.get_text(" ", strip=True), self._url(child_anchor.get("href")),
                parent.name, parent.identity_key, depth, child_position,
            )
            items.append(child)
            nested = child_node.find_next_sibling("div", class_="b-dropdown-sub-menu")
            if nested and nested.get("data-dropdown-sub-menu") == child_anchor.get("id"):
                self._append_submenu(items, nested, child, depth + 1)

    def _url(self, href: str | None) -> str | None:
        if not href or href.startswith("javascript:") or href == "#":
            return None
        return urljoin(self.BASE_URL, href)
