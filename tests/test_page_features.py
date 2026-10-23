from pathlib import Path

from app.database import Repository
from app.models import ObservedElement
from app.parsers import PageParser


def test_page_parser_detects_product_links_buttons_and_ignores_css_only_changes():
    parser = PageParser()
    first = parser.scan(
        """<main><section aria-label='Details'><a class='product-card old' href='/p/a'>Product A</a>
        <button class='generated-1'>Exclusive</button></section></main>""",
        "https://example.test/category",
    )
    second = parser.scan(
        """<main><section aria-label='Details'><a class='product-card changed' href='/p/a'>Product A</a>
        <button class='generated-2'>Exclusive</button></section></main>""",
        "https://example.test/category",
    )
    assert {element.element_type for element in first} == {"PRODUCT", "BUTTON"}
    assert {element.identity_key for element in first} == {element.identity_key for element in second}


def test_page_presence_requires_two_misses_and_emits_each_reappearance(tmp_path: Path):
    repo = Repository(tmp_path / "fixture.db")
    element = ObservedElement(
        "https://example.test/category", "PRODUCT", "product:https://example.test/p/a",
        "Product A", "https://example.test/p/a", "Details", "PAGE_NAVIGATION", "PRODUCT",
    )
    assert [event["event_type"] for event in repo.observe_page_elements(element.page_url, [element], "fixture")] == ["NEW_PRODUCT"]
    assert repo.observe_page_elements(element.page_url, [], "fixture") == []
    assert repo.observe_page_elements(element.page_url, [], "fixture")[0]["event_type"] == "PRODUCT_DISAPPEARED"
    assert repo.observe_page_elements(element.page_url, [element], "fixture")[0]["event_type"] == "PRODUCT_REAPPEARED"
    assert repo.observe_page_elements(element.page_url, [], "fixture") == []
    assert repo.observe_page_elements(element.page_url, [], "fixture")[0]["event_type"] == "PRODUCT_DISAPPEARED"
    assert repo.observe_page_elements(element.page_url, [element], "fixture")[0]["event_type"] == "PRODUCT_REAPPEARED"
    events = [row["event_type"] for row in repo.events(20)]
    assert events.count("NEW_PRODUCT") == 1
    assert events.count("PRODUCT_REAPPEARED") == 2
    repo.close()


def test_product_stock_transition_emits_restocked(tmp_path: Path):
    repo = Repository(tmp_path / "stock.db")
    sold_out = ObservedElement(
        "https://example.test/category", "PRODUCT", "product:https://example.test/p/a",
        "Product A", "https://example.test/p/a", "Details", "PAGE_NAVIGATION", "PRODUCT",
        payload_extra={"stock_status": "SOLD_OUT"},
    )
    available = ObservedElement(
        sold_out.page_url, sold_out.element_type, sold_out.identity_key, sold_out.text,
        sold_out.href, sold_out.parent_section, sold_out.action_type, sold_out.node_type,
        payload_extra={"stock_status": "AVAILABLE"},
    )
    repo.observe_page_elements(sold_out.page_url, [sold_out], "fixture")
    events = repo.observe_page_elements(available.page_url, [available], "fixture")
    assert [event["event_type"] for event in events] == ["RESTOCKED"]
    repo.close()
