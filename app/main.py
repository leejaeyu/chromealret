from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

import uvicorn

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
from app.telegram import TelegramCommandBot
from app.testsimulator import Simulator
from app.web import create_app


def build() -> tuple[Settings, MonitorService, MonitorScheduler, Simulator]:
    settings = Settings.from_env()
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    log_dir = settings.database_path.parent.parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    root_logger = logging.getLogger()
    root_logger.setLevel(settings.log_level)
    if not root_logger.handlers:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root_logger.addHandler(console)
        file_handler = RotatingFileHandler(log_dir / "monitor.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)
    fetcher = {"http": HttpMenuFetcher, "fixture": lambda: FixtureMenuFetcher(settings.fixture_path), "browser": BrowserMenuFetcher}[settings.fetch_mode]()
    repository = Repository(settings.database_path)
    for key, value in {
        "check_interval_seconds": settings.check_interval_seconds,
        "category_interval_seconds": settings.category_interval_seconds,
        "detail_interval_seconds": settings.detail_interval_seconds,
        "missing_confirmation_count": settings.missing_confirmation_count,
    }.items():
        if repository.get_setting(key) is None:
            repository.set_setting(key, str(value))
    notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    page_scanner = (PageScanService(fetcher, PageParser(), repository, settings.fetch_mode,
                                    settings.missing_confirmation_count,
                                    category_interval_seconds=settings.category_interval_seconds,
                                    detail_interval_seconds=settings.detail_interval_seconds,
                                    notify_disappearances=settings.notify_disappearances)
                    if settings.enable_page_scan else None)
    monitor = MonitorService(repository, fetcher, ShopParser(), notifier, settings.check_interval_seconds,
                             settings.fetch_mode, page_scanner=page_scanner,
                             missing_confirmation_count=settings.missing_confirmation_count,
                             notify_disappearances=settings.notify_disappearances)
    return settings, monitor, MonitorScheduler(monitor), Simulator(settings.fixture_path.parent, notifier)


settings, monitor, scheduler, simulator = build()
app = create_app(monitor, simulator, scheduler)

@app.on_event("startup")
def startup() -> None:
    scheduler.start()
    TelegramCommandBot(settings.telegram_bot_token, settings.telegram_allowed_chat_id, monitor, simulator, scheduler).start()

@app.on_event("shutdown")
def shutdown() -> None:
    scheduler.shutdown()
    monitor.repo.close()

if __name__ == "__main__":
    uvicorn.run(app, host=settings.host, port=settings.port)
