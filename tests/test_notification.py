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
    repo.close()
