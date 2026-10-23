from pathlib import Path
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
