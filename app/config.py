from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    fetch_mode: str
    check_interval_seconds: int
    database_path: Path
    fixture_path: Path
    telegram_bot_token: str | None
    telegram_chat_id: str | None
    telegram_allowed_chat_id: str | None
    host: str
    port: int
    log_level: str
    enable_page_scan: bool = False
    missing_confirmation_count: int = 2
    category_interval_seconds: int = 900
    detail_interval_seconds: int = 3600
    notify_disappearances: bool = False
    enable_stock_probe: bool = True
    stock_check_interval_seconds: int = 180
    stock_quantity_cap: int = 1000

    @classmethod
    def from_env(cls) -> "Settings":
        # Resolve paths relative to the project directory when launched from a
        # different working directory (for example by systemd or Docker).
        root = Path(__file__).resolve().parents[1]
        configured_root = os.getenv("PROJECT_ROOT")
        if configured_root:
            root = Path(configured_root).expanduser().resolve()
        load_dotenv(root / ".env")
        mode = os.getenv("FETCH_MODE", "http").lower()
        if mode not in {"http", "browser", "fixture"}:
            raise ValueError("FETCH_MODE must be http, browser, or fixture")
        interval = int(os.getenv("CHECK_INTERVAL_SECONDS", "180"))
        if not 30 <= interval <= 86400:
            raise ValueError("CHECK_INTERVAL_SECONDS must be between 30 and 86400")
        token = os.getenv("TELEGRAM_BOT_TOKEN") or None
        chat_id = os.getenv("TELEGRAM_CHAT_ID") or None
        missing_count = int(os.getenv("MISSING_CONFIRMATION_COUNT", "2"))
        if missing_count < 1:
            raise ValueError("MISSING_CONFIRMATION_COUNT must be at least 1")
        category_interval = int(os.getenv("CATEGORY_CHECK_INTERVAL_SECONDS", "900"))
        detail_interval = int(os.getenv("DETAIL_CHECK_INTERVAL_SECONDS", "3600"))
        if category_interval < 30 or detail_interval < 30:
            raise ValueError("page check intervals must be at least 30 seconds")
        stock_interval = int(os.getenv("STOCK_CHECK_INTERVAL_SECONDS", "180"))
        stock_cap = int(os.getenv("STOCK_QUANTITY_CAP", "1000"))
        if stock_interval < 30 or stock_cap < 1:
            raise ValueError("stock interval must be at least 30 seconds and quantity cap must be positive")
        return cls(
            fetch_mode=mode,
            check_interval_seconds=interval,
            database_path=(root / os.getenv("DATABASE_PATH", "data/monitor.db")).resolve(),
            fixture_path=(root / os.getenv("FIXTURE_PATH", "fixtures/baseline.html")).resolve(),
            telegram_bot_token=token,
            telegram_chat_id=chat_id,
            telegram_allowed_chat_id=os.getenv("TELEGRAM_ALLOWED_CHAT_ID") or chat_id,
            host=os.getenv("HOST", "127.0.0.1"),
            port=int(os.getenv("PORT", "8000")),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            enable_page_scan=os.getenv("ENABLE_PAGE_SCAN", "0").strip().lower() in {"1", "true", "yes", "on"},
            missing_confirmation_count=missing_count,
            category_interval_seconds=category_interval,
            detail_interval_seconds=detail_interval,
            notify_disappearances=os.getenv("NOTIFY_DISAPPEARANCES", "0").strip().lower() in {"1", "true", "yes", "on"},
            enable_stock_probe=os.getenv("ENABLE_STOCK_PROBE", "1").strip().lower() in {"1", "true", "yes", "on"},
            stock_check_interval_seconds=stock_interval,
            stock_quantity_cap=stock_cap,
        )
