from __future__ import annotations

from pathlib import Path
import threading
import os

from app.config import Settings
from app.database import Repository
from app.fetchers.browser_fetcher import BrowserMenuFetcher
from app.fetchers.fixture_fetcher import FixtureMenuFetcher
from app.fetchers.http_fetcher import HttpMenuFetcher
from app.parsers import PageParser, ShopParser
from app.services.monitor import MonitorService
from app.services.notifier import TelegramNotifier
from app.services.page_scan import PageScanService
from app.services.scheduler import MonitorScheduler
from app.services.stock_probe import StockProbeService
from app.testsimulator import Simulator
from app.telegram import TelegramCommandBot
from .telegram_service import fanout_event
from .cart_service import TelegramCartPoller
from .settings_service import ensure_defaults, load_runtime_settings


class FanoutNotifier:
    """Deliver one central monitor event independently to every connected member."""

    def __init__(self, fallback: TelegramNotifier):
        self.fallback = fallback

    @property
    def configured(self) -> bool:
        return self.fallback.configured

    def send_event(self, payload: dict, test: bool = False) -> None:
        recipients = fanout_event(payload, test=test)
        if recipients == 0:
            self.fallback.send_event(payload, test=test)

    def send_test(self) -> None:
        self.fallback.send_test()

    def close(self) -> None:
        self.fallback.close()

_runtime = None
_lock = threading.Lock()


class MonitorRuntime:
    def __init__(self):
        self.settings = Settings.from_env()
        ensure_defaults(self.settings)
        self.settings = load_runtime_settings(self.settings)
        self.settings.database_path.parent.mkdir(parents=True, exist_ok=True)
        fetcher = {
            "http": HttpMenuFetcher,
            "fixture": lambda: FixtureMenuFetcher(self.settings.fixture_path),
            "browser": BrowserMenuFetcher,
        }[self.settings.fetch_mode]()
        self.repository = Repository(self.settings.database_path)
        # Archive the pre-cutover queue before any scheduler can deliver it.
        # The marker makes this a one-time, non-destructive migration.
        self.repository.archive_pending_notifications_once()
        self.repository.archive_pending_stock_notifications()
        for key, value in {
            "check_interval_seconds": self.settings.check_interval_seconds,
            "category_interval_seconds": self.settings.category_interval_seconds,
            "detail_interval_seconds": self.settings.detail_interval_seconds,
            "missing_confirmation_count": self.settings.missing_confirmation_count,
            "stock_check_interval_seconds": self.settings.stock_check_interval_seconds,
        }.items():
            if self.repository.get_setting(key) is None:
                self.repository.set_setting(key, str(value))
        self.notifier = FanoutNotifier(TelegramNotifier(self.settings.telegram_bot_token, self.settings.telegram_chat_id))
        stock_probe = None
        if self.settings.enable_stock_probe:
            stock_probe = StockProbeService(
                self.repository, getattr(fetcher, "client", None),
                interval_seconds=self.settings.stock_check_interval_seconds,
                quantity_cap=self.settings.stock_quantity_cap,
            )
        page_scanner = (PageScanService(
            fetcher, PageParser(), self.repository, self.settings.fetch_mode,
            self.settings.missing_confirmation_count,
            category_interval_seconds=self.settings.category_interval_seconds,
            detail_interval_seconds=self.settings.detail_interval_seconds,
            notify_disappearances=self.settings.notify_disappearances,
        ) if self.settings.enable_page_scan else None)
        self.monitor = MonitorService(
            self.repository, fetcher, ShopParser(), self.notifier,
            self.settings.check_interval_seconds, self.settings.fetch_mode,
            page_scanner=page_scanner,
            missing_confirmation_count=self.settings.missing_confirmation_count,
            notify_disappearances=self.settings.notify_disappearances,
            stock_probe=stock_probe,
        )
        self.stock_probe = stock_probe
        self.scheduler = MonitorScheduler(self.monitor, stock_probe)
        self.simulator = Simulator(self.settings.fixture_path.parent, self.notifier)
        self.bot = TelegramCommandBot(self.settings.telegram_bot_token, self.settings.telegram_allowed_chat_id, self.monitor, self.simulator, self.scheduler)
        self.cart_poller = TelegramCartPoller()
        self.cart_poller.start()
        if os.getenv("LEGACY_TELEGRAM_COMMANDS", "0") == "1":
            self.bot.start()

    def shutdown(self):
        self.cart_poller.shutdown()
        self.scheduler.shutdown()
        self.repository.close()


def get_runtime() -> MonitorRuntime:
    global _runtime
    if _runtime is None:
        with _lock:
            if _runtime is None:
                _runtime = MonitorRuntime()
    return _runtime
