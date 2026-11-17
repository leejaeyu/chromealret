from pathlib import Path

from app.database import Repository
from app.fetchers.fixture_fetcher import FixtureMenuFetcher
from app.parsers import ShopParser
from app.services.monitor import MonitorService
from app.services.notifier import TelegramNotifier
from app.testsimulator import Simulator


class FakeResponse:
    def __init__(self, ok=True):
        self.ok = ok
        self.text = "ok" if ok else "failed"

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.text)

    def json(self):
        return {"ok": self.ok}


class FakeClient:
    def __init__(self, ok=True):
        self.calls = []
        self.ok = ok

    def post(self, url, json):
        self.calls.append((url, json))
        return FakeResponse(self.ok)

    def close(self):
        pass


def test_simulation_sends_test_marked_event_without_operating_db(tmp_path):
    client = FakeClient()
    notifier = TelegramNotifier("token", "123", client)
    result = Simulator(Path("fixtures"), notifier).run("new_top", send_telegram=True)
    assert result["success"] and result["telegram"] == "SENT"
    assert "[TEST]" in client.calls[0][1]["text"]


def test_failed_delivery_stays_in_outbox(tmp_path):
    repo = Repository(tmp_path / "monitor.db")
    failing = TelegramNotifier("token", "123", FakeClient(ok=False))
    service = MonitorService(repo, FixtureMenuFetcher(Path("fixtures/baseline.html")), ShopParser(), failing, 300, "test")
    assert service.check_once()["result"] == "BASELINE"
    service.fetcher = FixtureMenuFetcher(Path("fixtures/new_menu.html"))
    result = service.check_once()
    assert result["delivery"]["failed"] == 1
    row = repo.pending_outbox()[0]
    assert row["status"] == "PENDING" and row["attempt_count"] == 1
    service.deliver_outbox()
    service.deliver_outbox()
    assert repo.pending_outbox() == []
    row = repo.connection.execute("SELECT * FROM notification_outbox").fetchone()
    assert row["status"] == "FAILED" and row["attempt_count"] == 3
    repo.close()


def test_disappearance_notification_is_not_formatted_as_new_tab():
    client = FakeClient()
    notifier = TelegramNotifier("token", "123", client)
    notifier.send_event({"event_type": "MENU_DISAPPEARED", "old": {"name": "Hoodie"}})
    message = client.calls[0][1]["text"]
    assert "상품/탭 종료" in message
    assert "신규 SHOP 탭" not in message


def test_each_product_gets_its_own_short_cart_offer():
    client = FakeClient()
    notifier = TelegramNotifier("token", "123", client)
    products = [
        {"name": "ITEM A", "price": "$10", "url": "https://www.chromehearts.com/a.html", "image_url": ""},
        {"name": "ITEM B", "price": "$20", "url": "https://www.chromehearts.com/b.html", "image_url": ""},
    ]
    for product in products:
        notifier.send_product_offer(product, product["name"])
    assert len(client.calls) == 2
    for call, product in zip(client.calls, products):
        payload = call[1]
        assert product["name"] in payload["text"]
        assert product["url"] not in payload["text"]
        assert payload["reply_markup"]["inline_keyboard"][0][0]["text"] == "🔎 상품 보기"


def test_product_alert_names_listing_or_detail_page_kind():
    client = FakeClient()
    notifier = TelegramNotifier("token", "123", client)
    notifier.send_event({"event_type": "NEW_PRODUCT", "new": {
        "text": "ITEM A", "page_kind": "LIST", "list_index": 1, "list_count": 2,
    }})
    notifier.send_event({"event_type": "NEW_PRODUCT", "new": {
        "text": "ITEM B", "page_kind": "DETAIL",
    }})
    assert "상품 목록 (1/2)" in client.calls[0][1]["text"]
    assert "상품 상세페이지" in client.calls[1][1]["text"]


def test_new_product_alert_includes_current_stock_url():
    client = FakeClient()
    stock_url = "http://130.94.29.233:3000/stock"
    notifier = TelegramNotifier("token", "123", client, stock_dashboard_url=stock_url)
    notifier.send_event({"event_type": "NEW_PRODUCT", "new": {
        "text": "BLUE GLITTER HOODIE",
        "href": "https://www.chromehearts.com/hoodie/blue-glitter-hoodie/item.html",
        "page_kind": "DETAIL",
    }})
    assert f"📈 현재 재고 확인\n{stock_url}" in client.calls[0][1]["text"]


def test_product_offer_names_listing_or_detail_page_kind():
    client = FakeClient()
    notifier = TelegramNotifier("token", "123", client)
    base = {"name": "ITEM", "price": "$10", "url": "https://www.chromehearts.com/item.html", "image_url": ""}
    notifier.send_product_offer({**base, "page_kind": "LIST", "list_index": 2, "list_count": 6}, "list-id")
    notifier.send_product_offer({**base, "page_kind": "DETAIL"}, "detail-id")
    assert "상품 목록에서 확인된 상품" in client.calls[0][1]["text"]
    assert "위치: 상품 목록 2/6" in client.calls[0][1]["text"]
    assert "상품 상세페이지에서 확인된 상품" in client.calls[1][1]["text"]


def test_product_list_offer_uses_one_message_with_per_product_actions():
    client = FakeClient()
    notifier = TelegramNotifier("token", "123", client)
    products = [
        {"name": "ITEM A", "price": "95.00", "url": "https://www.chromehearts.com/a.html"},
        {"name": "ITEM B", "price": "100.00", "url": "https://www.chromehearts.com/b.html"},
    ]
    notifier.send_product_list_offer(products, ["request-a", "request-b"], list_url="https://www.chromehearts.com/list")
    assert len(client.calls) == 1
    payload = client.calls[0][1]
    assert "상품 수: 2개" in payload["text"]
    assert "ITEM A" in payload["text"] and "ITEM B" in payload["text"]
    assert len(payload["reply_markup"]["inline_keyboard"]) == 3
    assert payload["reply_markup"]["inline_keyboard"][1][0]["callback_data"] == "cart:confirm:request-a"
