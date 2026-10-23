from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import threading

from app.database import Repository
from app.fetchers.base import MenuFetcher
from app.parsers import ShopParser
from app.services.diff_engine import DiffEngine
from app.services.notifier import TelegramNotifier

logger = logging.getLogger(__name__)


def future_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


class MonitorService:
    def __init__(self, repo: Repository, fetcher: MenuFetcher, parser: ShopParser,
                 notifier: TelegramNotifier, interval_seconds: int, source: str,
                 test_notifications: bool = False, page_scanner=None,
                 missing_confirmation_count: int = 2,
                 notify_disappearances: bool = False) -> None:
        self.repo, self.fetcher, self.parser, self.notifier = repo, fetcher, parser, notifier
        self.interval_seconds, self.source = interval_seconds, source
        self.test_notifications = test_notifications
        self.page_scanner = page_scanner
        self.missing_confirmation_count = max(1, missing_confirmation_count)
        self.notify_disappearances = notify_disappearances
        self._lock = threading.Lock()

    def check_once(self, force: bool = False) -> dict:
        if not self._lock.acquire(blocking=False):
            return {"result": "SKIPPED", "reason": "a check is already running"}
        try:
            current = self.repo.status()
            if current["paused"] and not force:
                return {"result": "SKIPPED", "reason": "monitoring is paused"}
            self.repo.set_running(True)
            logger.info("menu check started source=%s", self.source)
            result = self.fetcher.fetch(current.get("etag"), current.get("last_modified"))
            if result.not_modified:
                self.repo.mark_success(result.etag, result.last_modified, future_iso(self.interval_seconds))
                return {"result": "NO_CHANGE", "reason": "HTTP 304"}
            items = self.parser.parse(result.html or "")
            previous = self.repo.latest_items()
            changes = DiffEngine().compare(previous, items)
            self.repo.save_snapshot(items, self.source, changes)
            presence_events = self.repo.observe_menu_presence(
                items, self.source, self.missing_confirmation_count,
                self.notify_disappearances,
            )
            page_events = []
            if self.page_scanner is not None:
                try:
                    page_events = self.page_scanner.scan(items, emit_new=bool(previous))
                except TypeError:
                    # Keep compatibility with small test doubles that expose
                    # the original scan(items) signature.
                    try:
                        page_events = self.page_scanner.scan(items)
                    except Exception as exc:
                        logger.warning("page scan skipped source=%s error=%s", self.source, exc)
                except Exception as exc:
                    logger.warning("page scan skipped source=%s error=%s", self.source, exc)
            logger.info("menu check parsed source=%s count=%d changes=%s", self.source, len(items), [c.event_type for c in changes])
            self.repo.mark_success(result.etag, result.last_modified, future_iso(self.interval_seconds))
            delivery = self.deliver_outbox()
            event_payloads = [change.payload() for change in changes]
            event_payloads.extend(presence_events)
            event_payloads.extend(page_events)
            has_events = bool(changes or presence_events or page_events)
            return {"result": "BASELINE" if not previous else ("CHANGED" if has_events else "NO_CHANGE"),
                    "menu_count": len(items), "changes": event_payloads,
                    "delivery": delivery}
        except Exception as exc:
            logger.exception("menu check failed source=%s", self.source)
            self.repo.mark_failure(str(exc), future_iso(self.interval_seconds))
            return {"result": "ERROR", "error": str(exc)}
        finally:
            self.repo.set_running(False)
            self._lock.release()

    def deliver_outbox(self) -> dict:
        sent, failed = 0, 0
        for row in self.repo.pending_outbox():
            try:
                payload = json.loads(row["payload"])
                # Preserve the central event identity for per-member deduplication.
                # The notifier ignores this private field when formatting Telegram text.
                payload["_delivery_event_id"] = row["event_id"]
                self.notifier.send_event(payload, test=self.test_notifications)
                self.repo.outbox_sent(row["id"]); sent += 1
            except Exception as exc:
                self.repo.outbox_failed(row["id"], str(exc)); failed += 1
        return {"sent": sent, "failed": failed}
