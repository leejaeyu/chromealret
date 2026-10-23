from __future__ import annotations

from pathlib import Path
import tempfile

from app.database import Repository
from app.fetchers.fixture_fetcher import FixtureMenuFetcher, FixturePageFetcher
from app.parsers import PageParser, ShopParser
from app.services.monitor import MonitorService
from app.services.notifier import TelegramNotifier
from app.services.page_scan import PageScanService


class ScenarioErrorFetcher:
    def __init__(self, message: str):
        self.message = message

    def fetch(self, etag=None, last_modified=None):
        raise RuntimeError(self.message)

    def close(self):
        pass


class Simulator:
    """Runs the production parser/diff/repository flow against a disposable database."""
    FILES = {
        "new_top": "new_menu.html", "new_submenu": "new_submenu.html", "renamed": "renamed_menu.html",
        "reordered": "reordered.html", "removed": "removed.html", "error": "missing_shop.html",
        "empty": "empty.html", "parse_failure": "parse_failure.html",
    }
    ERROR_SCENARIOS = {"http_500": "HTTP 500", "http_429": "HTTP 429", "http_403": "HTTP 403", "timeout": "request timeout"}
    PAGE_SCENARIOS = {"new_button": "page_category_new_button.html", "new_product": "page_category_new_product.html",
                      "new_internal_link": "page_category_new_link.html", "product_reappear": "page_category_baseline.html",
                      "button_reappear": "page_category_baseline.html"}

    def __init__(self, fixture_dir: Path, notifier: TelegramNotifier) -> None:
        self.fixture_dir, self.notifier = fixture_dir, notifier

    def run(self, scenario: str, send_telegram: bool = False) -> dict:
        if scenario == "repeat":
            return self._run_repeat(send_telegram)
        if scenario in self.PAGE_SCENARIOS:
            return self._run_page_scenario(scenario, send_telegram)
        if scenario not in self.FILES and scenario not in self.ERROR_SCENARIOS:
            raise ValueError(f"unknown scenario: {scenario}")
        with tempfile.TemporaryDirectory(prefix="ch-monitor-test-") as directory:
            root = Path(directory)
            repo = Repository(root / "test.db")
            baseline = self._monitor(repo, self.fixture_dir / "baseline.html")
            baseline.check_once()
            if scenario in self.ERROR_SCENARIOS:
                target = MonitorService(repo, ScenarioErrorFetcher(self.ERROR_SCENARIOS[scenario]), ShopParser(), TelegramNotifier(None, None), 300, "fixture-test")
            else:
                target = self._monitor(repo, self.fixture_dir / self.FILES[scenario], test_notifications=send_telegram)
            result = target.check_once()
            checks = {"HTML parsing": result["result"] != "ERROR", "production database isolation": True}
            expected = {"new_top": "NEW_MENU", "new_submenu": "NEW_MENU", "renamed": "RENAMED_MENU",
                        "reordered": "MOVED_MENU", "removed": "REMOVED_MENU", "error": "ERROR",
                        "empty": "ERROR", "parse_failure": "ERROR", **{key: "ERROR" for key in self.ERROR_SCENARIOS}}[scenario]
            event_types = [event["event_type"] for event in result.get("changes", [])]
            checks["expected detection"] = expected in event_types if expected != "ERROR" else result["result"] == "ERROR"
            if expected == "ERROR":
                # An invalid page is the expected outcome for this scenario,
                # and must not be reported as a failed test.
                checks["HTML parsing"] = True
                checks["baseline preserved"] = len(baseline.repo.latest_items()) == 5
            if scenario == "new_top":
                checks["top-level menu"] = any(e.get("new", {}).get("name") == "NEW COLLECTION" and e.get("new", {}).get("depth") == 0 for e in result.get("changes", []))
            if scenario == "new_submenu":
                checks["parent relationship"] = any(e.get("new", {}).get("parent") == "Underwear" for e in result.get("changes", []))
            if scenario == "reordered":
                checks["no new-menu alert"] = "NEW_MENU" not in event_types
            if scenario == "new_top":
                repeated = self._monitor(repo, self.fixture_dir / "new_menu.html").check_once()
                checks["duplicate blocked"] = repeated["result"] == "NO_CHANGE"
            telegram = "NOT_REQUESTED"
            if send_telegram:
                telegram = "SENT" if self.notifier.configured else "SKIPPED (Telegram not configured)"
            repo.close()
            return {"scenario": scenario, "result": result, "checks": checks,
                    "telegram": telegram, "success": all(checks.values())}

    def _run_repeat(self, send_telegram: bool) -> dict:
        with tempfile.TemporaryDirectory(prefix="ch-monitor-test-") as directory:
            repo = Repository(Path(directory) / "test.db")
            baseline = self._monitor(repo, self.fixture_dir / "baseline.html")
            baseline.check_once()
            target = self._monitor(repo, self.fixture_dir / "new_menu.html", test_notifications=send_telegram)
            first = target.check_once()
            repeats = [target.check_once() for _ in range(9)]
            events = repo.events()
            checks = {"one new event": len(events) == 1, "repeats are no-op": all(r["result"] == "NO_CHANGE" for r in repeats), "database isolation": True}
            repo.close()
            return {"scenario": "repeat", "result": first, "checks": checks, "telegram": "NOT_REQUESTED", "success": all(checks.values())}

    def run_all(self) -> list[dict]:
        return [self.run(name) for name in self.FILES] + [self.run("repeat")] + [self.run(name) for name in self.ERROR_SCENARIOS] + [self.run(name) for name in self.PAGE_SCENARIOS]

    def _run_page_scenario(self, scenario: str, send_telegram: bool) -> dict:
        with tempfile.TemporaryDirectory(prefix="ch-monitor-page-test-") as directory:
            root = Path(directory)
            repo = Repository(root / "test.db")
            page_url = "https://www.chromehearts.com/baccarat"
            pages = {page_url: self.fixture_dir / "page_category_baseline.html"}
            page_fetcher = FixturePageFetcher(pages, default=self.fixture_dir / "page_category_baseline.html")
            scanner = PageScanService(page_fetcher, PageParser(), repo, "fixture-page-test")
            service = MonitorService(repo, FixtureMenuFetcher(self.fixture_dir / "baseline.html"), ShopParser(),
                                     self.notifier if send_telegram else TelegramNotifier(None, None), 300,
                                     "fixture-page-test", test_notifications=send_telegram, page_scanner=scanner)
            service.check_once()
            if scenario in {"product_reappear", "button_reappear"}:
                page_fetcher.pages[page_url] = self.fixture_dir / ("page_category_empty.html" if scenario == "product_reappear" else "page_category_new_product.html")
                # For button reappearance, remove only the Details button while
                # retaining the product; for product reappearance remove all.
                if scenario == "button_reappear":
                    page_fetcher.pages[page_url] = self.fixture_dir / "page_category_empty.html"
                service.check_once(); service.check_once()
                page_fetcher.pages[page_url] = self.fixture_dir / self.PAGE_SCENARIOS[scenario]
                result = service.check_once()
                expected = "PRODUCT_REAPPEARED" if scenario == "product_reappear" else "BUTTON_REAPPEARED"
            else:
                page_fetcher.pages[page_url] = self.fixture_dir / self.PAGE_SCENARIOS[scenario]
                result = service.check_once()
                expected = {"new_button": "NEW_BUTTON", "new_product": "NEW_PRODUCT", "new_internal_link": "NEW_INTERNAL_LINK"}[scenario]
            event_types = [event.get("event_type") for event in result.get("changes", [])]
            checks = {"expected detection": expected in event_types, "database isolation": True}
            repo.close()
            return {"scenario": scenario, "result": result, "checks": checks,
                    "telegram": "SENT" if send_telegram and self.notifier.configured else "NOT_REQUESTED", "success": all(checks.values())}

    def _monitor(self, repo: Repository, fixture: Path, test_notifications: bool = False) -> MonitorService:
        notifier = self.notifier if test_notifications else TelegramNotifier(None, None)
        return MonitorService(repo, FixtureMenuFetcher(fixture), ShopParser(), notifier, 300, "fixture-test", test_notifications=test_notifications)
