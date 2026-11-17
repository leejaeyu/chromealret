from __future__ import annotations

from dataclasses import replace
import sqlite3

from django.conf import settings as django_settings
from django.db.utils import OperationalError, ProgrammingError

from app.config import Settings

from .models import MonitorSetting


RUNTIME_DEFAULTS = {
    "fetch_mode": "http",
    "check_interval_seconds": "180",
    "category_interval_seconds": "900",
    "detail_interval_seconds": "3600",
    "missing_confirmation_count": "2",
    "enable_page_scan": "0",
    "notify_disappearances": "0",
    "enable_stock_probe": "1",
    "stock_check_interval_seconds": "180",
    "stock_quantity_cap": "1000",
}


def _as_bool(value: object) -> bool:
    return str(value).strip().casefold() in {"1", "true", "yes", "on"}


def _safe_settings() -> dict[str, str]:
    db_name = django_settings.DATABASES["default"]["NAME"]
    if str(django_settings.DATABASES["default"]["ENGINE"]).endswith("sqlite3"):
        try:
            with sqlite3.connect(db_name) as connection:
                placeholders = ",".join("?" for _ in RUNTIME_DEFAULTS)
                rows = connection.execute(
                    f"SELECT key, value FROM dashboard_monitorsetting WHERE key IN ({placeholders})",
                    tuple(RUNTIME_DEFAULTS),
                ).fetchall()
                return {key: value for key, value in rows}
        except sqlite3.Error:
            return {}
    try:
        rows = MonitorSetting.objects.filter(key__in=RUNTIME_DEFAULTS).values("key", "value")
        return {row["key"]: row["value"] for row in rows}
    except (OperationalError, ProgrammingError):
        return {}


def ensure_defaults(base: Settings) -> None:
    db_name = django_settings.DATABASES["default"]["NAME"]
    if str(django_settings.DATABASES["default"]["ENGINE"]).endswith("sqlite3"):
        try:
            with sqlite3.connect(db_name) as connection:
                for key, default in RUNTIME_DEFAULTS.items():
                    value = str(getattr(base, key, default))
                    connection.execute("INSERT OR IGNORE INTO dashboard_monitorsetting (key, value, description, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)", (key, value, "운영 모니터 설정"))
                connection.commit()
            return
        except sqlite3.Error:
            pass
    for key, default in RUNTIME_DEFAULTS.items():
        MonitorSetting.objects.get_or_create(key=key, defaults={"value": str(getattr(base, key, default)), "description": "운영 모니터 설정"})


def load_runtime_settings(base: Settings) -> Settings:
    values = _safe_settings()
    fetch_mode = values.get("fetch_mode", base.fetch_mode)
    if fetch_mode not in {"http", "browser", "fixture"}:
        fetch_mode = base.fetch_mode
    try:
        interval = max(30, int(values.get("check_interval_seconds", base.check_interval_seconds)))
        category = max(30, int(values.get("category_interval_seconds", base.category_interval_seconds)))
        detail = max(30, int(values.get("detail_interval_seconds", base.detail_interval_seconds)))
        missing = max(1, int(values.get("missing_confirmation_count", base.missing_confirmation_count)))
        stock_interval = max(30, int(values.get("stock_check_interval_seconds", base.stock_check_interval_seconds)))
        stock_cap = max(1, int(values.get("stock_quantity_cap", base.stock_quantity_cap)))
    except ValueError:
        interval, category, detail, missing = base.check_interval_seconds, base.category_interval_seconds, base.detail_interval_seconds, base.missing_confirmation_count
        stock_interval, stock_cap = base.stock_check_interval_seconds, base.stock_quantity_cap
    return replace(
        base,
        fetch_mode=fetch_mode,
        check_interval_seconds=interval,
        category_interval_seconds=category,
        detail_interval_seconds=detail,
        missing_confirmation_count=missing,
        enable_page_scan=_as_bool(values.get("enable_page_scan", base.enable_page_scan)),
        notify_disappearances=_as_bool(values.get("notify_disappearances", base.notify_disappearances)),
        enable_stock_probe=_as_bool(values.get("enable_stock_probe", base.enable_stock_probe)),
        stock_check_interval_seconds=stock_interval,
        stock_quantity_cap=stock_cap,
    )


def set_runtime_setting(key: str, value: object, description: str = "운영 모니터 설정") -> None:
    MonitorSetting.objects.update_or_create(key=key, defaults={"value": str(value), "description": description})
