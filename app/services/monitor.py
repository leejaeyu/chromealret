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
                 notify_disappearances: bool = False, stock_probe=None) -> None:
        self.repo, self.fetcher, self.parser, self.notifier = repo, fetcher, parser, notifier
        self.interval_seconds, self.source = interval_seconds, source
        self.test_notifications = test_notifications
        self.page_scanner = page_scanner
        self.missing_confirmation_count = max(1, missing_confirmation_count)
        self.notify_disappearances = notify_disappearances
        self.stock_probe = stock_probe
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
            # Notify immediately on discovery. Stock probing is deliberately
            # queued only after delivery so a slow measurement can never delay
            # the new-product alert; the linked dashboard fills in afterward.
            delivery = self.deliver_outbox()
            stock_jobs_queued = 0
            if self.stock_probe is not None:
                try:
                    stock_jobs_queued = self.stock_probe.enqueue_events(page_events)
                except Exception as exc:
                    logger.warning("stock probe enqueue skipped error=%s", exc)
            event_payloads = [change.payload() for change in changes]
            event_payloads.extend(presence_events)
            event_payloads.extend(page_events)
            has_events = bool(changes or presence_events or page_events)
            return {"result": "BASELINE" if not previous else ("CHANGED" if has_events else "NO_CHANGE"),
                    "menu_count": len(items), "changes": event_payloads,
                    "delivery": delivery, "stock_jobs_queued": stock_jobs_queued}
        except Exception as exc:
            logger.exception("menu check failed source=%s", self.source)
            self.repo.mark_failure(str(exc), future_iso(self.interval_seconds))
            return {"result": "ERROR", "error": str(exc)}
        finally:
            self.repo.set_running(False)
            self._lock.release()

    def deliver_outbox(self) -> dict:
        sent, failed = 0, 0
        pending = self.repo.pending_outbox()
        work = []
        batches = {}
        for row in pending:
            payload = json.loads(row["payload"])
            batch_key = self._list_batch_key(payload)
            if batch_key is None:
                work.append((row, payload))
                continue
            if batch_key not in batches:
                batch = []
                batches[batch_key] = batch
                work.append((batch_key, batch))
            batches[batch_key].append((row, payload))

        for item in work:
            if isinstance(item[0], tuple):
                rows = item[1]
                payload = self._list_batch_payload(rows)
                try:
                    self.notifier.send_event(payload, test=self.test_notifications)
                    for row, _ in rows:
                        self.repo.outbox_sent(row["id"])
                    sent += len(rows)
                except Exception as exc:
                    for row, _ in rows:
                        self.repo.outbox_failed(row["id"], str(exc))
                    failed += len(rows)
                continue
            row, payload = item
            try:
                # Preserve the central event identity for per-member deduplication.
                # The notifier ignores this private field when formatting Telegram text.
                payload["_delivery_event_id"] = row["event_id"]
                self.notifier.send_event(payload, test=self.test_notifications)
                self.repo.outbox_sent(row["id"]); sent += 1
            except Exception as exc:
                self.repo.outbox_failed(row["id"], str(exc)); failed += 1
        return {"sent": sent, "failed": failed}

    @staticmethod
    def _list_batch_key(payload: dict) -> tuple[str, str] | None:
        if payload.get("event_type") != "NEW_PRODUCT":
            return None
        data = payload.get("new") or {}
        if data.get("page_kind") != "LIST" or not isinstance(data.get("product"), dict):
            return None
        page_url = data.get("page_url")
        return ("LIST", page_url) if page_url else None

    @staticmethod
    def _list_batch_payload(rows: list[tuple[object, dict]]) -> dict:
        first = rows[0][1].get("new") or {}
        products = []
        seen = set()
        for _, payload in rows:
            data = payload.get("new") or {}
            product = data.get("product")
            if not isinstance(product, dict):
                continue
            product = dict(product)
            for key in ("page_kind", "list_index", "list_count"):
                if data.get(key) is not None:
                    product.setdefault(key, data[key])
            identity = str(product.get("master_product_id") or product.get("product_id") or product.get("url") or product.get("name"))
            if identity in seen:
                continue
            seen.add(identity)
            products.append(product)
        products.sort(key=lambda product: (product.get("list_index") or 0, product.get("name") or ""))
        page_url = first.get("page_url")
        return {
            "event_type": "NEW_PRODUCT_BATCH",
            "menu_identity": f"list:{page_url}",
            "new": {
                "name": first.get("parent") or first.get("name") or "상품 목록",
                "text": first.get("parent") or first.get("name") or "상품 목록",
                "page_kind": "LIST",
                "page_url": page_url,
                "href": page_url,
                "url": page_url,
                "list_count": len(products),
                "products": products,
            },
        }
