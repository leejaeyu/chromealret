from pathlib import Path

from app.database import Repository
from app.fetchers.base import FetchResult
from app.models import Change, MenuItem, ObservedElement
from app.parsers import PageParser
from app.services.page_scan import PageScanService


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


def test_page_monitoring_ignores_buttons_and_internal_links(tmp_path: Path):
    repo = Repository(tmp_path / "products-only.db")
    page_url = "https://example.test/category"
    elements = [
        ObservedElement(page_url, "PRODUCT", "product:item-a", "Item A",
                        "https://example.test/item-a", "Products", "PAGE_NAVIGATION", "PRODUCT"),
        ObservedElement(page_url, "BUTTON", "button:add-to-bag", "Add to bag",
                        None, "Products", "STATE_CHANGE", "UNKNOWN"),
        ObservedElement(page_url, "INTERNAL_LINK", "link:returns", "Returns",
                        "https://example.test/returns", "Footer", "PAGE_NAVIGATION", "UNKNOWN"),
    ]

    events = repo.observe_page_elements(page_url, elements, "fixture")

    assert [event["event_type"] for event in events] == ["NEW_PRODUCT"]
    rows = repo.connection.execute(
        "SELECT element_type,COUNT(*) FROM monitored_elements GROUP BY element_type"
    ).fetchall()
    assert [(row[0], row[1]) for row in rows] == [("PRODUCT", 1)]
    repo.close()


def test_monitoring_summary_counts_unique_products_across_list_and_detail_observations(tmp_path: Path):
    repo = Repository(tmp_path / "unique-products.db")
    list_url = "https://example.test/category"
    detail_url = "https://example.test/item-a.html"
    repo.observe_page_elements(list_url, [
        ObservedElement(list_url, "PRODUCT", "product:/item-a|product:MASTER-A", "Item A",
                        detail_url, "Products", "PAGE_NAVIGATION", "PRODUCT"),
        ObservedElement(list_url, "PRODUCT", "product:/item-b|product:MASTER-B", "Item B",
                        "https://example.test/item-b.html", "Products", "PAGE_NAVIGATION", "PRODUCT"),
    ], "fixture")
    repo.observe_page_elements(detail_url, [
        ObservedElement(detail_url, "PRODUCT", f"product-detail:{detail_url}|product:MASTER-A", "Item A",
                        detail_url, "PRODUCT_DETAIL", "PAGE_NAVIGATION", "PRODUCT"),
    ], "fixture")

    summary = repo.monitoring_summary()

    assert summary["elements"]["PRODUCT"]["VISIBLE"] == 3
    assert summary["unique_products"] == 2
    repo.close()


def test_fixed_tabs_are_recorded_but_only_hoodie_is_queued_for_notification(tmp_path: Path):
    repo = Repository(tmp_path / "notification-policy.db")
    fixed_url = "https://www.chromehearts.com/boxers-leggings"
    hoodie_url = "https://www.chromehearts.com/hoodie"
    repo.observe_page_elements(fixed_url, [
        ObservedElement(fixed_url, "PRODUCT", "product:fixed", "Fixed Item",
                        f"{fixed_url}/fixed.html", "BOXERS & LEGGINGS",
                        "PAGE_NAVIGATION", "PRODUCT"),
    ], "fixture")
    assert repo.pending_outbox() == []
    assert repo.connection.execute("SELECT COUNT(*) FROM change_events").fetchone()[0] == 1

    repo.observe_page_elements(hoodie_url, [
        ObservedElement(hoodie_url, "PRODUCT", "product:hoodie", "Hoodie Item",
                        f"{hoodie_url}/hoodie.html", "Hoodie",
                        "PAGE_NAVIGATION", "PRODUCT"),
    ], "fixture")
    assert len(repo.pending_outbox()) == 1
    repo.close()


def test_fixed_menu_tab_is_recorded_without_telegram_queue(tmp_path: Path):
    repo = Repository(tmp_path / "fixed-menu-policy.db")
    fixed = MenuItem.make("Socks", "https://www.chromehearts.com/socks", None, None, 0, 0)
    hoodie = MenuItem.make("Hoodie", "https://www.chromehearts.com/hoodie", None, None, 0, 1)

    repo.save_snapshot([fixed], "fixture", [
        Change("NEW_MENU", fixed.identity_key, None, fixed),
    ])
    assert repo.pending_outbox() == []
    repo.save_snapshot([fixed, hoodie], "fixture", [
        Change("NEW_MENU", hoodie.identity_key, None, hoodie),
    ])
    assert len(repo.pending_outbox()) == 1
    repo.close()


def test_notification_cutover_archives_old_queue_once_and_keeps_new_hoodie_event(tmp_path: Path):
    repo = Repository(tmp_path / "cutover.db")
    hoodie_url = "https://www.chromehearts.com/hoodie"
    repo.observe_page_elements(hoodie_url, [
        ObservedElement(hoodie_url, "PRODUCT", "product:old", "Old Hoodie",
                        f"{hoodie_url}/old.html", "Hoodie", "PAGE_NAVIGATION", "PRODUCT"),
    ], "fixture")
    assert repo.archive_pending_notifications_once() == 1
    assert repo.pending_outbox() == []

    repo.observe_page_elements(hoodie_url, [
        ObservedElement(hoodie_url, "PRODUCT", "product:old", "Old Hoodie",
                        f"{hoodie_url}/old.html", "Hoodie", "PAGE_NAVIGATION", "PRODUCT"),
        ObservedElement(hoodie_url, "PRODUCT", "product:new", "New Hoodie",
                        f"{hoodie_url}/new.html", "Hoodie", "PAGE_NAVIGATION", "PRODUCT"),
    ], "fixture")
    assert repo.archive_pending_notifications_once() == 0
    assert len(repo.pending_outbox()) == 1
    archived = repo.connection.execute(
        "SELECT COUNT(*) FROM notification_outbox WHERE status='SKIPPED'"
    ).fetchone()[0]
    assert archived == 1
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
    assert repo.connection.execute(
        """SELECT COUNT(*) FROM notification_outbox o
           JOIN change_events e ON e.id=o.event_id
           WHERE e.event_type='RESTOCKED'"""
    ).fetchone()[0] == 0
    repo.close()


def test_detail_page_extracts_multiple_independent_products():
    html = """
    <main>
      <div class='product-detail' data-pid='MASTER-A'>
        <span class='product-metadata' data-pid='MASTER-A' data-name='ITEM A' data-price='$10'></span>
        <img data-large-img='/images/a.jpg'>
        <button class='swatch-attribute colorVal-attribute' aria-label='Select Color Black' aria-describedby='BLK'>Black</button>
        <button class='swatch-attribute size-attribute' aria-label='Select Size S' aria-describedby='SML'>S selected</button>
        <input class='add-to-cart-url' value='/Cart-AddProduct'>
      </div>
      <div class='product-detail' data-pid='MASTER-B'>
        <span class='product-metadata' data-pid='MASTER-B' data-name='ITEM B' data-price='$20'></span>
        <img data-large-img='/images/b.jpg'>
        <button class='swatch-attribute colorVal-attribute' aria-label='Select Color White' aria-describedby='WHT'>White</button>
        <button class='swatch-attribute size-attribute' aria-label='Select Size M' aria-describedby='MED'>M</button>
        <input class='add-to-cart-url' value='/Cart-AddProduct'>
      </div>
    </main>
    """
    products = PageParser().extract_product_details_many(html, "https://example.test/detail")
    assert [product["master_product_id"] for product in products] == ["MASTER-A", "MASTER-B"]
    assert [product["name"] for product in products] == ["ITEM A", "ITEM B"]
    assert [product["sizes"][0]["label"] for product in products] == ["S", "M"]


def test_page_scan_emits_one_event_per_product_area_without_same_scan_duplicates(tmp_path: Path):
    category_url = "https://example.test/category"
    detail_url = "https://example.test/detail"
    category_html = "<main><a class='product-card' href='/detail?dwvar_color=BLK'>new shop product</a><a class='product-card' href='/detail'>same product area</a></main>"
    detail_html = """
    <main>
      <div class='product-detail' data-pid='MASTER-A'><span class='product-metadata' data-pid='MASTER-A' data-name='ITEM A' data-price='$10'></span><input class='add-to-cart-url' value='/Cart-AddProduct'></div>
      <div class='product-detail' data-pid='MASTER-B'><span class='product-metadata' data-pid='MASTER-B' data-name='ITEM B' data-price='$20'></span><input class='add-to-cart-url' value='/Cart-AddProduct'></div>
    </main>
    """

    class Fetcher:
        def fetch_url(self, url, **kwargs):
            return FetchResult(200, category_html if url == category_url else detail_html, final_url=url)

    repo = Repository(tmp_path / "multi.db")
    scanner = PageScanService(Fetcher(), PageParser(), repo, "fixture", category_interval_seconds=None, detail_interval_seconds=None)
    events = scanner.scan([MenuItem.make("New Shop", category_url, None, None, 0, 0)], emit_new=True)
    product_events = [event for event in events if event["event_type"] == "NEW_PRODUCT"]
    assert {event["new"]["product"]["master_product_id"] for event in product_events} == {"MASTER-A", "MASTER-B"}
    assert len(product_events) == 2
    assert {event["new"]["page_kind"] for event in product_events} == {"LIST"}
    assert {event["new"]["list_count"] for event in product_events} == {2}
    repo.close()


def test_page_scan_promotes_shop_tab_redirect_to_product_detail(tmp_path: Path):
    tab_url = "https://example.test/shop-tab"
    final_url = "https://example.test/product/item-a.html"
    detail_html = """
    <main>
      <div class='product-detail' data-pid='MASTER-A'>
        <span class='product-metadata' data-pid='MASTER-A' data-name='ITEM A' data-price='$10'></span>
        <img data-large-img='/images/a.jpg'>
        <input class='add-to-cart-url' value='/Cart-AddProduct'>
      </div>
    </main>
    """

    class Fetcher:
        def fetch_url(self, url, **kwargs):
            return FetchResult(200, detail_html, final_url=final_url)

    repo = Repository(tmp_path / "redirect-detail.db")
    scanner = PageScanService(Fetcher(), PageParser(), repo, "fixture", category_interval_seconds=None, detail_interval_seconds=None)
    events = scanner.scan([MenuItem.make("Direct Product", tab_url, None, None, 0, 0)], emit_new=True)
    product_events = [event for event in events if event["event_type"] == "NEW_PRODUCT"]
    assert len(product_events) == 1
    assert product_events[0]["new"]["product"]["master_product_id"] == "MASTER-A"
    assert product_events[0]["new"]["final_url"] == final_url
    assert product_events[0]["new"]["page_kind"] == "DETAIL"
    repo.close()
