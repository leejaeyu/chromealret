from pathlib import Path
import json
from app.database import Repository
from app.fetchers.fixture_fetcher import FixtureMenuFetcher
from app.parsers import ShopParser
from app.services.monitor import MonitorService
from app.services.notifier import TelegramNotifier

def make(db, fixture):
    return MonitorService(Repository(db), FixtureMenuFetcher(Path("fixtures") / fixture), ShopParser(), TelegramNotifier(None, None), 300, "test")

def test_baseline_silent_and_repeat_deduplicated(tmp_path):
    service = make(tmp_path / "monitor.db", "baseline.html")
    assert service.check_once()["result"] == "BASELINE"
    service.fetcher = FixtureMenuFetcher(Path("fixtures/new_menu.html"))
    assert service.check_once()["result"] == "CHANGED"
    assert len(service.repo.events()) == 1
    assert service.check_once()["result"] == "NO_CHANGE"
    assert len(service.repo.events()) == 1
    service.repo.close()

def test_parser_error_preserves_last_snapshot(tmp_path):
    service = make(tmp_path / "monitor.db", "baseline.html")
    service.check_once(); original = len(service.repo.latest_items())
    service.fetcher = FixtureMenuFetcher(Path("fixtures/missing_shop.html"))
    assert service.check_once()["result"] == "ERROR"
    assert len(service.repo.latest_items()) == original
    service.repo.close()


def test_list_product_outbox_events_are_delivered_as_one_batch():
    class Repo:
        def __init__(self, rows):
            self.rows = rows
            self.sent = []
            self.failed = []

        def pending_outbox(self):
            return self.rows

        def outbox_sent(self, row_id):
            self.sent.append(row_id)

        def outbox_failed(self, row_id, error):
            self.failed.append((row_id, error))

    class Notifier:
        def __init__(self):
            self.calls = []

        def send_event(self, payload, test=False):
            self.calls.append(payload)

    page_url = "https://example.test/boxers"
    rows = []
    for index, name in enumerate(("ITEM A", "ITEM B"), 1):
        payload = {"event_type": "NEW_PRODUCT", "new": {
            "page_url": page_url, "page_kind": "LIST", "list_index": index, "list_count": 2,
            "parent": "BOXERS", "product": {"master_product_id": f"ID-{index}", "name": name,
                                             "price": str(index), "url": f"https://example.test/{index}", "available": True},
        }}
        rows.append({"id": index, "event_id": index, "payload": json.dumps(payload)})
    notifier = Notifier()
    service = MonitorService(Repo(rows), None, None, notifier, 300, "test")
    result = service.deliver_outbox()
    assert result == {"sent": 2, "failed": 0}
    assert len(notifier.calls) == 1
    assert notifier.calls[0]["event_type"] == "NEW_PRODUCT_BATCH"
    assert [product["name"] for product in notifier.calls[0]["new"]["products"]] == ["ITEM A", "ITEM B"]
