from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import threading
from typing import Iterator
from urllib.parse import urlsplit

from app.models import Change, MenuItem, ObservedElement, normalize_name, snapshot_hash, utc_now


SILENT_NOTIFICATION_TAB_NAMES = {
    "baccarat",
    "scents",
    "underwear",
    "boxers & leggings",
    "intimates",
    "socks",
}
SILENT_NOTIFICATION_PATHS = {
    "/baccarat",
    "/scents",
    "/underwear",
    "/boxers-leggings",
    "/intimates",
    "/socks",
}
NOTIFICATION_CUTOVER_KEY = "notification_cutover_hoodie_only_v1"
MAX_NOTIFICATION_ATTEMPTS = 3
SILENT_NOTIFICATION_EVENT_TYPES = {
    "RESTOCKED",
    "STOCK_CHANGED",
    "VARIANT_RESTOCKED",
}


class Repository:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self._schema()

    def _schema(self) -> None:
        self.connection.executescript("""
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS menu_snapshots (
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL, hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS menu_items (
          id INTEGER PRIMARY KEY, snapshot_id INTEGER NOT NULL REFERENCES menu_snapshots(id), name TEXT NOT NULL,
          normalized_name TEXT NOT NULL, url TEXT, parent_identifier TEXT, parent_name TEXT, depth INTEGER NOT NULL,
          position INTEGER NOT NULL, identity_key TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS change_events (
          id INTEGER PRIMARY KEY, event_type TEXT NOT NULL, menu_identity TEXT NOT NULL, old_data_json TEXT,
          new_data_json TEXT, detected_at TEXT NOT NULL, source TEXT NOT NULL, notification_status TEXT NOT NULL DEFAULT 'PENDING',
          target_type TEXT, target_identity TEXT, appearance_episode INTEGER, previous_state TEXT, new_state TEXT, source_page TEXT,
          UNIQUE(event_type, menu_identity, old_data_json, new_data_json));
        CREATE TABLE IF NOT EXISTS notification_outbox (
          id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL UNIQUE REFERENCES change_events(id), destination TEXT NOT NULL,
          payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING', attempt_count INTEGER NOT NULL DEFAULT 0,
          last_error TEXT, created_at TEXT NOT NULL, sent_at TEXT, chat_id TEXT, message TEXT);
        CREATE TABLE IF NOT EXISTS monitor_status (
          id INTEGER PRIMARY KEY CHECK(id=1), last_check_at TEXT, last_success_at TEXT, last_failure_at TEXT,
          last_error TEXT, next_check_at TEXT, is_running INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0,
          error_count INTEGER NOT NULL DEFAULT 0, etag TEXT, last_modified TEXT);
        INSERT OR IGNORE INTO monitor_status(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS monitored_nodes (
          id INTEGER PRIMARY KEY, node_type TEXT NOT NULL, identity_key TEXT NOT NULL UNIQUE,
          name TEXT, url TEXT, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
          last_normal_seen_at TEXT, presence_state TEXT NOT NULL DEFAULT 'VISIBLE',
          suspected_missing_count INTEGER NOT NULL DEFAULT 0, last_missing_at TEXT,
          last_reappeared_at TEXT, reappearance_count INTEGER NOT NULL DEFAULT 0,
          appearance_episode INTEGER NOT NULL DEFAULT 1,
          observation_status TEXT NOT NULL DEFAULT 'KNOWN'
        );
        CREATE TABLE IF NOT EXISTS monitored_edges (
          id INTEGER PRIMARY KEY, source_node_id INTEGER NOT NULL, target_node_id INTEGER NOT NULL,
          edge_type TEXT NOT NULL, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
          presence_state TEXT NOT NULL DEFAULT 'VISIBLE', missing_count INTEGER NOT NULL DEFAULT 0,
          appearance_episode INTEGER NOT NULL DEFAULT 1,
          UNIQUE(source_node_id,target_node_id,edge_type)
        );
        CREATE TABLE IF NOT EXISTS monitored_elements (
          id INTEGER PRIMARY KEY, page_node_id INTEGER NOT NULL, element_type TEXT NOT NULL,
          identity_key TEXT NOT NULL, text TEXT, href TEXT, parent_section TEXT, action_type TEXT,
          first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, presence_state TEXT NOT NULL DEFAULT 'VISIBLE',
          missing_count INTEGER NOT NULL DEFAULT 0, appearance_episode INTEGER NOT NULL DEFAULT 1,
          reappearance_count INTEGER NOT NULL DEFAULT 0, observation_status TEXT NOT NULL DEFAULT 'KNOWN', stock_status TEXT,
          UNIQUE(page_node_id,identity_key)
        );
        CREATE TABLE IF NOT EXISTS stock_probe_jobs (
          id INTEGER PRIMARY KEY, product_key TEXT NOT NULL UNIQUE, product_url TEXT NOT NULL,
          product_name TEXT, status TEXT NOT NULL DEFAULT 'PENDING', interval_seconds INTEGER NOT NULL DEFAULT 180,
          next_run_at TEXT NOT NULL, last_started_at TEXT, last_finished_at TEXT,
          failure_count INTEGER NOT NULL DEFAULT 0, last_error TEXT,
          activation_episode INTEGER NOT NULL DEFAULT 1, enabled_at TEXT, disabled_at TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stock_variants (
          id INTEGER PRIMARY KEY, product_key TEXT NOT NULL, variant_id TEXT NOT NULL,
          probe_url TEXT NOT NULL, options_json TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
          first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
          UNIQUE(product_key,variant_id)
        );
        CREATE TABLE IF NOT EXISTS stock_observations (
          id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES stock_probe_jobs(id),
          product_key TEXT NOT NULL, variant_id TEXT NOT NULL, options_json TEXT NOT NULL,
          status TEXT NOT NULL, quantity INTEGER, lower_bound INTEGER, quantity_cap INTEGER NOT NULL,
          source TEXT NOT NULL, error TEXT, activation_episode INTEGER NOT NULL DEFAULT 1,
          checked_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stock_tracking_episodes (
          id INTEGER PRIMARY KEY, product_key TEXT NOT NULL, episode INTEGER NOT NULL,
          started_at TEXT NOT NULL, ended_at TEXT,
          UNIQUE(product_key,episode)
        );
        CREATE TABLE IF NOT EXISTS stock_product_appearances (
          id INTEGER PRIMARY KEY, product_key TEXT NOT NULL, appearance_number INTEGER NOT NULL,
          product_url TEXT NOT NULL, product_name TEXT, started_at TEXT NOT NULL,
          ended_at TEXT, end_reason TEXT,
          UNIQUE(product_key,appearance_number)
        );
        CREATE INDEX IF NOT EXISTS idx_stock_jobs_due ON stock_probe_jobs(status,next_run_at);
        CREATE INDEX IF NOT EXISTS idx_stock_observations_variant ON stock_observations(product_key,variant_id,checked_at DESC);
        CREATE INDEX IF NOT EXISTS idx_stock_appearances_time ON stock_product_appearances(started_at,ended_at);
        """)
        # Lightweight forward-compatible migration for databases created by
        # an earlier development build.
        try:
            self.connection.execute("ALTER TABLE monitored_elements ADD COLUMN aria_label TEXT")
        except sqlite3.OperationalError:
            pass
        for table in ("monitored_nodes", "monitored_elements"):
            try:
                self.connection.execute(f"ALTER TABLE {table} ADD COLUMN observation_status TEXT NOT NULL DEFAULT 'KNOWN'")
            except sqlite3.OperationalError:
                pass
        try:
            self.connection.execute("ALTER TABLE monitored_elements ADD COLUMN stock_status TEXT")
        except sqlite3.OperationalError:
            pass
        for column, definition in (
            ("target_type", "TEXT"), ("target_identity", "TEXT"),
            ("appearance_episode", "INTEGER"), ("previous_state", "TEXT"),
            ("new_state", "TEXT"), ("source_page", "TEXT"),
        ):
            try:
                self.connection.execute(f"ALTER TABLE change_events ADD COLUMN {column} {definition}")
            except sqlite3.OperationalError:
                pass
        for column in ("chat_id", "message"):
            try:
                self.connection.execute(f"ALTER TABLE notification_outbox ADD COLUMN {column} TEXT")
            except sqlite3.OperationalError:
                pass
        for column, definition in (
            ("activation_episode", "INTEGER NOT NULL DEFAULT 1"),
            ("enabled_at", "TEXT"),
            ("disabled_at", "TEXT"),
        ):
            try:
                self.connection.execute(f"ALTER TABLE stock_probe_jobs ADD COLUMN {column} {definition}")
            except sqlite3.OperationalError:
                pass
        try:
            self.connection.execute(
                "ALTER TABLE stock_observations ADD COLUMN activation_episode INTEGER NOT NULL DEFAULT 1"
            )
        except sqlite3.OperationalError:
            pass
        self.connection.execute(
            "UPDATE stock_probe_jobs SET enabled_at=COALESCE(enabled_at,created_at)"
        )
        self.connection.execute(
            """INSERT OR IGNORE INTO stock_tracking_episodes(product_key,episode,started_at,ended_at)
               SELECT product_key,activation_episode,COALESCE(enabled_at,created_at),
                      CASE WHEN status='DISABLED' THEN COALESCE(disabled_at,updated_at) ELSE NULL END
               FROM stock_probe_jobs"""
        )
        # Migrate the earlier episode-shaped history into independent product
        # appearances. The legacy tables/columns stay in place so existing
        # SQLite files remain readable without destructive migrations.
        self.connection.execute(
            """INSERT OR IGNORE INTO stock_product_appearances(
                 product_key,appearance_number,product_url,product_name,started_at,ended_at,end_reason)
               SELECT e.product_key,e.episode,j.product_url,j.product_name,e.started_at,e.ended_at,
                      CASE WHEN e.ended_at IS NOT NULL THEN 'PRODUCT_DISAPPEARED' ELSE NULL END
               FROM stock_tracking_episodes e
               JOIN stock_probe_jobs j ON j.product_key=e.product_key"""
        )
        # A process can stop while a worker owns a job. Requeue it on the next
        # startup instead of leaving the product permanently stuck in RUNNING.
        self.connection.execute("UPDATE stock_probe_jobs SET status='PENDING' WHERE status='RUNNING'")
        self.connection.commit()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self.connection
                self.connection.commit()
            except Exception:
                self.connection.rollback()
                raise

    def get_setting(self, key: str) -> str | None:
        row = self.connection.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self.transaction() as con:
            con.execute("INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at", (key, value, utc_now()))

    @staticmethod
    def _is_silent_notification_context(*records: dict | None) -> bool:
        """Keep fixed SHOP tabs in history without sending Telegram alerts."""
        name_keys = {"name", "text", "parent", "parent_name", "parent_section"}
        url_keys = {"url", "href", "page_url", "source_page", "final_url", "discovered_href"}

        def inspect(value, key: str | None = None) -> bool:
            if isinstance(value, dict):
                return any(inspect(child, str(child_key)) for child_key, child in value.items())
            if isinstance(value, (list, tuple)):
                return any(inspect(child, key) for child in value)
            if not isinstance(value, str):
                return False
            if key in name_keys and normalize_name(value) in SILENT_NOTIFICATION_TAB_NAMES:
                return True
            if key in url_keys:
                path = (urlsplit(value).path or "/").rstrip("/").casefold() or "/"
                return any(path == prefix or path.startswith(prefix + "/")
                           for prefix in SILENT_NOTIFICATION_PATHS)
            return False

        return any(inspect(record) for record in records if record)

    def archive_pending_notifications_once(self) -> int:
        """One-time deployment cutover so old failures cannot flood Telegram."""
        now = utc_now()
        with self.transaction() as con:
            marker = con.execute("SELECT 1 FROM settings WHERE key=?", (NOTIFICATION_CUTOVER_KEY,)).fetchone()
            if marker:
                return 0
            rows = con.execute("SELECT event_id FROM notification_outbox WHERE status='PENDING'").fetchall()
            event_ids = [int(row["event_id"]) for row in rows]
            con.execute(
                """UPDATE notification_outbox
                   SET status='SKIPPED',last_error=?,sent_at=?
                   WHERE status='PENDING'""",
                ("Archived before Hoodie-only notification cutover", now),
            )
            if event_ids:
                placeholders = ",".join("?" for _ in event_ids)
                con.execute(
                    f"UPDATE change_events SET notification_status='SKIPPED' WHERE id IN ({placeholders})",
                    event_ids,
                )
            con.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES(?,?,?)",
                (NOTIFICATION_CUTOVER_KEY, str(len(event_ids)), now),
            )
            return len(event_ids)

    def archive_pending_stock_notifications(self) -> int:
        """Discard legacy stock alerts before the scheduler can deliver them."""
        now = utc_now()
        with self.transaction() as con:
            rows = con.execute(
                """SELECT o.id,o.event_id
                   FROM notification_outbox o
                   JOIN change_events e ON e.id=o.event_id
                   WHERE o.status='PENDING'
                     AND e.event_type IN ('RESTOCKED','STOCK_CHANGED','VARIANT_RESTOCKED')"""
            ).fetchall()
            if not rows:
                return 0
            outbox_ids = [int(row["id"]) for row in rows]
            event_ids = [int(row["event_id"]) for row in rows]
            outbox_marks = ",".join("?" for _ in outbox_ids)
            event_marks = ",".join("?" for _ in event_ids)
            con.execute(
                f"""UPDATE notification_outbox
                    SET status='SKIPPED',last_error=?,sent_at=?
                    WHERE id IN ({outbox_marks})""",
                ["Automatic stock Telegram notifications disabled", now, *outbox_ids],
            )
            con.execute(
                f"UPDATE change_events SET notification_status='SKIPPED' WHERE id IN ({event_marks})",
                event_ids,
            )
            return len(outbox_ids)

    def latest_items(self) -> list[MenuItem]:
        row = self.connection.execute("SELECT id FROM menu_snapshots WHERE status='SUCCESS' ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return []
        rows = self.connection.execute("SELECT * FROM menu_items WHERE snapshot_id=? ORDER BY depth, parent_identifier, position", (row["id"],)).fetchall()
        return [MenuItem(r["name"], r["normalized_name"], r["url"], r["parent_name"], r["parent_identifier"], r["depth"], r["position"], r["identity_key"]) for r in rows]

    def save_snapshot(self, items: list[MenuItem], source: str, changes: list[Change]) -> list[int]:
        now = utc_now()
        event_ids: list[int] = []
        with self.transaction() as con:
            cur = con.execute("INSERT INTO menu_snapshots(created_at,source,status,hash) VALUES(?,?,?,?)", (now, source, "SUCCESS", snapshot_hash(items)))
            snapshot_id = cur.lastrowid
            con.executemany("""INSERT INTO menu_items(snapshot_id,name,normalized_name,url,parent_identifier,parent_name,depth,position,identity_key)
                             VALUES(?,?,?,?,?,?,?,?,?)""", [(snapshot_id, i.name, i.normalized_name, i.url, i.parent_identifier, i.parent, i.depth, i.position, i.identity_key) for i in items])
            for change in changes:
                stored_event_type = ("NEW_SUBMENU" if change.event_type == "NEW_MENU" and change.new and change.new.depth > 0
                                     else change.event_type)
                old_json = json.dumps(change.old.payload(), ensure_ascii=False, sort_keys=True) if change.old else None
                new_json = json.dumps(change.new.payload(), ensure_ascii=False, sort_keys=True) if change.new else None
                cur = con.execute("""INSERT OR IGNORE INTO change_events(
                    event_type,menu_identity,old_data_json,new_data_json,detected_at,source,
                    target_type,target_identity,appearance_episode,previous_state,new_state,source_page)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (stored_event_type, change.menu_identity, old_json, new_json,
                                                             now, source, "MENU", change.menu_identity, 1,
                                                             "VISIBLE" if change.old else None,
                                                             "VISIBLE" if change.new else "MISSING",
                                                             (change.new or change.old).url if (change.new or change.old) else None))
                if cur.rowcount:
                    event_id = cur.lastrowid
                    event_ids.append(event_id)
                    if (change.event_type == "NEW_MENU"
                            and not self._is_silent_notification_context(
                                change.old.payload() if change.old else None,
                                change.new.payload() if change.new else None,
                            )):
                        payload = change.payload() | {"event_type": stored_event_type}
                        payload_json = json.dumps(payload, ensure_ascii=False)
                        con.execute("INSERT INTO notification_outbox(event_id,destination,payload,created_at,chat_id,message) VALUES(?,?,?,?,?,?)", (event_id, "telegram", payload_json, now, "telegram", payload_json))
        return event_ids

    def _record_event_locked(self, con: sqlite3.Connection, event_type: str, identity: str,
                             old_data: dict | None, new_data: dict | None, source: str,
                             notify: bool = True) -> int | None:
        now = utc_now()
        old_json = json.dumps(old_data, ensure_ascii=False, sort_keys=True) if old_data is not None else None
        new_json = json.dumps(new_data, ensure_ascii=False, sort_keys=True) if new_data is not None else None
        target_type = (new_data or old_data or {}).get("element_type") or ("MENU" if event_type.endswith("MENU") or "MENU" in event_type else "UNKNOWN")
        episode = (new_data or old_data or {}).get("appearance_episode")
        previous_state = (old_data or {}).get("presence_state")
        new_state = (new_data or {}).get("presence_state") or ("VISIBLE" if new_data else "MISSING")
        cur = con.execute("""INSERT OR IGNORE INTO change_events(
            event_type,menu_identity,old_data_json,new_data_json,detected_at,source,
            target_type,target_identity,appearance_episode,previous_state,new_state,source_page)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (event_type, identity, old_json, new_json, now, source,
                                                     target_type, identity, episode, previous_state, new_state,
                                                     (new_data or old_data or {}).get("page_url")))
        if not cur.rowcount:
            return None
        event_id = cur.lastrowid
        if (notify
                and event_type not in SILENT_NOTIFICATION_EVENT_TYPES
                and not self._is_silent_notification_context(old_data, new_data)):
            payload = {"event_type": event_type, "menu_identity": identity, "old": old_data, "new": new_data}
            payload_json = json.dumps(payload, ensure_ascii=False)
            con.execute("INSERT OR IGNORE INTO notification_outbox(event_id,destination,payload,created_at,chat_id,message) VALUES(?,?,?,?,?,?)", (event_id, "telegram", payload_json, now, "telegram", payload_json))
        return event_id

    def _upsert_node_locked(self, con: sqlite3.Connection, node_type: str,
                            identity: str, name: str | None, url: str | None,
                            now: str) -> tuple[int, bool]:
        row = con.execute("SELECT * FROM monitored_nodes WHERE identity_key=?", (identity,)).fetchone()
        if row is None:
            cur = con.execute(
                "INSERT INTO monitored_nodes(node_type,identity_key,name,url,first_seen_at,last_seen_at,last_normal_seen_at) VALUES(?,?,?,?,?,?,?)",
                (node_type, identity, name, url, now, now, now),
            )
            return int(cur.lastrowid), True
        con.execute("UPDATE monitored_nodes SET node_type=?,name=?,url=?,last_seen_at=?,last_normal_seen_at=?,observation_status='KNOWN' WHERE id=?",
                    (node_type, name, url, now, now, row["id"]))
        return int(row["id"]), False

    def _upsert_edge_locked(self, con: sqlite3.Connection, source_id: int, target_id: int,
                            edge_type: str, now: str) -> None:
        con.execute(
            """INSERT INTO monitored_edges(source_node_id,target_node_id,edge_type,first_seen_at,last_seen_at)
               VALUES(?,?,?,?,?)
               ON CONFLICT(source_node_id,target_node_id,edge_type) DO UPDATE SET
               last_seen_at=excluded.last_seen_at,presence_state='VISIBLE',missing_count=0""",
            (source_id, target_id, edge_type, now, now),
        )

    def observe_menu_presence(self, items: list[MenuItem], source: str, confirmation_count: int = 2,
                              notify_disappearances: bool = False) -> list[dict]:
        """Track menu visibility separately from one-snapshot diff history."""
        now = utc_now()
        current = {item.identity_key: item for item in items}
        events: list[dict] = []
        with self.transaction() as con:
            rows = con.execute("SELECT * FROM monitored_nodes WHERE node_type='MENU'").fetchall()
            previous = {row["identity_key"]: row for row in rows}
            for identity, item in current.items():
                row = previous.get(identity)
                if row is None:
                    con.execute("INSERT INTO monitored_nodes(node_type,identity_key,name,url,first_seen_at,last_seen_at,last_normal_seen_at) VALUES('MENU',?,?,?,?,?,?)", (identity, item.name, item.url, now, now, now))
                    continue
                if row["presence_state"] == "MISSING":
                    new = item.payload()
                    new_episode = row["appearance_episode"] + 1
                    con.execute("UPDATE monitored_nodes SET name=?,url=?,last_seen_at=?,last_normal_seen_at=?,presence_state='VISIBLE',suspected_missing_count=0,last_reappeared_at=?,reappearance_count=reappearance_count+1,appearance_episode=?,observation_status='KNOWN' WHERE id=?", (item.name, item.url, now, now, now, new_episode, row["id"]))
                    self._record_event_locked(con, "MENU_REAPPEARED", identity, dict(row), new, source)
                    events.append({"event_type": "MENU_REAPPEARED", "menu_identity": identity, "new": new, "appearance_episode": new_episode})
                else:
                    con.execute("UPDATE monitored_nodes SET name=?,url=?,last_seen_at=?,last_normal_seen_at=?,presence_state='VISIBLE',suspected_missing_count=0,observation_status='KNOWN' WHERE id=?", (item.name, item.url, now, now, row["id"]))
            for identity, row in previous.items():
                if identity in current or row["presence_state"] == "MISSING":
                    continue
                missing_count = row["suspected_missing_count"] + 1
                state = "MISSING" if missing_count >= confirmation_count else "SUSPECTED_MISSING"
                con.execute("UPDATE monitored_nodes SET last_seen_at=?,presence_state=?,suspected_missing_count=?,last_missing_at=?,observation_status='KNOWN' WHERE id=?", (now, state, missing_count, now, row["id"]))
                if state == "MISSING":
                    self._record_event_locked(con, "MENU_DISAPPEARED", identity, dict(row), None, source, notify=notify_disappearances)
                    events.append({"event_type": "MENU_DISAPPEARED", "menu_identity": identity, "old": dict(row)})
        return events

    def observe_page_elements(self, page_url: str, elements: list[ObservedElement], source: str,
                              confirmation_count: int = 2, page_type: str = "CATEGORY",
                              emit_new: bool = True, notify_disappearances: bool = False) -> list[dict]:
        # Product tabs are the monitoring boundary. Page controls and ordinary
        # navigation links change whenever Chrome Hearts adjusts its UI and
        # must not become inventory events or dashboard counts.
        elements = [element for element in elements if element.element_type == "PRODUCT"]
        now = utc_now()
        page_identity = f"page:{page_url}"
        events: list[dict] = []
        with self.transaction() as con:
            page = con.execute("SELECT * FROM monitored_nodes WHERE identity_key=?", (page_identity,)).fetchone()
            if page is None:
                cur = con.execute("INSERT INTO monitored_nodes(node_type,identity_key,name,url,first_seen_at,last_seen_at,last_normal_seen_at) VALUES(?,?,?,?,?,?,?)", (page_type, page_identity, page_url, page_url, now, now, now))
                page_id = cur.lastrowid
                previous = {}
            else:
                page_id = page["id"]
                con.execute("UPDATE monitored_nodes SET node_type=?,last_seen_at=?,last_normal_seen_at=?,presence_state='VISIBLE',suspected_missing_count=0,observation_status='KNOWN' WHERE id=?", (page_type, now, now, page_id))
                previous = {
                    row["identity_key"]: row
                    for row in con.execute(
                        "SELECT * FROM monitored_elements WHERE page_node_id=? AND element_type='PRODUCT'",
                        (page_id,),
                    ).fetchall()
                }
            current = {element.identity_key: element for element in elements}
            previous_edges = {
                (row["target_node_id"], row["edge_type"]): row
                for row in con.execute(
                    "SELECT * FROM monitored_edges WHERE source_node_id=? AND edge_type='PRODUCT_LINK'",
                    (page_id,),
                ).fetchall()
            }
            current_edges: set[tuple[int, str]] = set()
            product_nodes_seen_on_page: set[str] = set()
            for identity, element in current.items():
                row = previous.get(identity)
                # Products are globally keyed by URL so the same product found
                # through a second category becomes a new path, not a new
                # product. If one detail URL contains several purchase areas,
                # include its validated Master Product ID so each area remains
                # independently observable. Buttons remain page-scoped because
                # identical labels on different pages are distinct controls.
                if element.element_type == "PRODUCT" and element.href:
                    product_data = (element.payload_extra or {}).get("product") or {}
                    master_id = (element.payload_extra or {}).get("master_product_id") or product_data.get("master_product_id") or product_data.get("product_id")
                    node_identity = f"product:{master_id}" if master_id else f"product:{element.href}"
                    node_type = "PRODUCT"
                    duplicate_product_on_page = node_identity in product_nodes_seen_on_page
                    product_nodes_seen_on_page.add(node_identity)
                elif element.element_type == "INTERNAL_LINK" and element.href:
                    node_identity = f"link:{element.href}"
                    node_type = "COLLECTION" if "collection" in element.href.casefold() else "UNKNOWN"
                    duplicate_product_on_page = False
                else:
                    node_identity = f"button:{page_url}:{identity}"
                    node_type = "INTERACTIVE_SECTION"
                    duplicate_product_on_page = False
                target_id, node_is_new = self._upsert_node_locked(con, node_type, node_identity,
                                                                    element.text or identity, element.href, now)
                edge_type = ("PRODUCT_LINK" if element.element_type == "PRODUCT" else
                             "BUTTON_NAVIGATION" if element.element_type == "BUTTON" and element.href else
                             "CONTENT_REVEAL" if element.element_type == "BUTTON" else "NAVIGATION_LINK")
                self._upsert_edge_locked(con, int(page_id), target_id, edge_type, now)
                current_edges.add((target_id, edge_type))
                if row is None:
                    stock_status = (element.payload_extra or {}).get("stock_status")
                    con.execute("INSERT INTO monitored_elements(page_node_id,element_type,identity_key,text,href,parent_section,action_type,aria_label,stock_status,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (page_id, element.element_type, identity, element.text, element.href, element.parent_section, element.action_type, element.aria_label, stock_status, now, now))
                    if emit_new and element.payload_extra and element.payload_extra.get("revealed"):
                        revealed_data = element.payload()
                        self._record_event_locked(con, "NEW_REVEALED_CONTENT", identity, None, revealed_data, source)
                        events.append({"event_type": "NEW_REVEALED_CONTENT", "menu_identity": identity, "new": revealed_data})
                    if not emit_new:
                        event_type = None
                    elif element.element_type == "PRODUCT" and duplicate_product_on_page:
                        event_type = None
                    elif element.element_type == "PRODUCT" and not node_is_new and not duplicate_product_on_page:
                        event_type = "NEW_PRODUCT_PATH"
                    else:
                        event_type = {"PRODUCT": "NEW_PRODUCT", "BUTTON": "NEW_BUTTON", "INTERNAL_LINK": "NEW_INTERNAL_LINK"}.get(element.element_type)
                    if event_type:
                        data = element.payload()
                        data["node_identity"] = node_identity
                        self._record_event_locked(con, event_type, identity, None, data, source)
                        events.append({"event_type": event_type, "menu_identity": identity, "new": data})
                    continue
                if row["presence_state"] == "MISSING":
                    stock_status = (element.payload_extra or {}).get("stock_status")
                    con.execute("UPDATE monitored_elements SET text=?,href=?,aria_label=?,stock_status=?,last_seen_at=?,presence_state='VISIBLE',missing_count=0,appearance_episode=appearance_episode+1,reappearance_count=reappearance_count+1,observation_status='KNOWN' WHERE id=?", (element.text, element.href, element.aria_label, stock_status, now, row["id"]))
                    event_type = {"PRODUCT": "PRODUCT_REAPPEARED", "BUTTON": "BUTTON_REAPPEARED", "INTERNAL_LINK": "LINK_REAPPEARED"}.get(element.element_type)
                    if event_type:
                        data = element.payload()
                        self._record_event_locked(con, event_type, identity, dict(row), data, source)
                        events.append({"event_type": event_type, "menu_identity": identity, "new": data})
                else:
                    stock_status = (element.payload_extra or {}).get("stock_status")
                    con.execute("UPDATE monitored_elements SET text=?,href=?,aria_label=?,stock_status=?,last_seen_at=?,presence_state='VISIBLE',missing_count=0,observation_status='KNOWN' WHERE id=?", (element.text, element.href, element.aria_label, stock_status, now, row["id"]))
                    if element.element_type == "PRODUCT" and row["stock_status"] == "SOLD_OUT" and stock_status == "AVAILABLE":
                        data = element.payload()
                        data["stock_status"] = stock_status
                        self._record_event_locked(con, "RESTOCKED", identity, dict(row), data, source)
                        events.append({"event_type": "RESTOCKED", "menu_identity": identity, "new": data})
            for (target_id, edge_type), edge in previous_edges.items():
                if (target_id, edge_type) in current_edges or edge["presence_state"] == "MISSING":
                    continue
                count = edge["missing_count"] + 1
                state = "MISSING" if count >= confirmation_count else "SUSPECTED_MISSING"
                con.execute("UPDATE monitored_edges SET presence_state=?,missing_count=? WHERE id=?", (state, count, edge["id"]))
            for identity, row in previous.items():
                if identity in current or row["presence_state"] == "MISSING":
                    continue
                count = row["missing_count"] + 1
                state = "MISSING" if count >= confirmation_count else "SUSPECTED_MISSING"
                con.execute("UPDATE monitored_elements SET presence_state=?,missing_count=?,observation_status='KNOWN' WHERE id=?", (state, count, row["id"]))
                if state == "MISSING":
                    event_type = {"PRODUCT": "PRODUCT_DISAPPEARED", "BUTTON": "BUTTON_DISAPPEARED", "INTERNAL_LINK": "LINK_DISAPPEARED"}.get(row["element_type"])
                    if event_type:
                        self._record_event_locked(con, event_type, identity, dict(row), None, source, notify=notify_disappearances)
                        events.append({"event_type": event_type, "menu_identity": identity, "old": dict(row)})
        return events

    def mark_success(self, etag: str | None, last_modified: str | None, next_check: str) -> None:
        with self.transaction() as con:
            con.execute("UPDATE monitor_status SET last_check_at=?,last_success_at=?,last_error=NULL,error_count=0,etag=?,last_modified=?,next_check_at=?,is_running=0 WHERE id=1", (utc_now(), utc_now(), etag, last_modified, next_check))

    def mark_page_unknown(self, page_url: str, page_type: str = "CATEGORY") -> None:
        """Record an untrusted observation without changing presence state."""
        now = utc_now()
        identity = f"page:{page_url}"
        with self.transaction() as con:
            row = con.execute("SELECT id FROM monitored_nodes WHERE identity_key=?", (identity,)).fetchone()
            if row is None:
                con.execute(
                    "INSERT INTO monitored_nodes(node_type,identity_key,name,url,first_seen_at,last_seen_at,observation_status) VALUES(?,?,?,?,?,?,?)",
                    (page_type, identity, page_url, page_url, now, now, "UNKNOWN"),
                )
            else:
                con.execute("UPDATE monitored_nodes SET observation_status='UNKNOWN',last_seen_at=? WHERE id=?", (now, row["id"]))
                con.execute("UPDATE monitored_elements SET observation_status='UNKNOWN' WHERE page_node_id=?", (row["id"],))

    def mark_failure(self, error: str, next_check: str) -> None:
        with self.transaction() as con:
            con.execute("UPDATE monitor_status SET last_check_at=?,last_failure_at=?,last_error=?,next_check_at=?,error_count=error_count+1,is_running=0 WHERE id=1", (utc_now(), utc_now(), error[:2000], next_check))

    def set_running(self, value: bool) -> None:
        with self.transaction() as con:
            con.execute("UPDATE monitor_status SET is_running=? WHERE id=1", (int(value),))

    def status(self) -> dict:
        row = self.connection.execute("SELECT * FROM monitor_status WHERE id=1").fetchone()
        return dict(row) | {
            "menu_count": len(self.latest_items()),
            "interval_seconds": self.get_setting("check_interval_seconds"),
            "category_interval_seconds": self.get_setting("category_interval_seconds"),
            "detail_interval_seconds": self.get_setting("detail_interval_seconds"),
            "missing_confirmation_count": self.get_setting("missing_confirmation_count"),
        }

    def monitoring_summary(self) -> dict:
        """Compact counts used by the local control-room dashboard."""
        node_rows = self.connection.execute(
            "SELECT node_type,presence_state,COUNT(*) AS count FROM monitored_nodes GROUP BY node_type,presence_state"
        ).fetchall()
        element_rows = self.connection.execute(
            "SELECT element_type,presence_state,COUNT(*) AS count FROM monitored_elements GROUP BY element_type,presence_state"
        ).fetchall()
        summary = {"nodes": {}, "elements": {}, "disappeared": 0, "reappeared": 0}
        for row in node_rows:
            summary["nodes"].setdefault(row["node_type"], {})[row["presence_state"]] = row["count"]
            if row["presence_state"] == "MISSING":
                summary["disappeared"] += row["count"]
        for row in element_rows:
            summary["elements"].setdefault(row["element_type"], {})[row["presence_state"]] = row["count"]
            if row["presence_state"] == "MISSING":
                summary["disappeared"] += row["count"]
        visible_product_ids = set()
        for row in self.connection.execute(
            "SELECT identity_key FROM monitored_elements WHERE element_type='PRODUCT' AND presence_state='VISIBLE'"
        ).fetchall():
            identity = str(row["identity_key"] or "")
            if "|product:" in identity:
                product_id = identity.rsplit("|product:", 1)[1]
            elif identity.startswith("product:"):
                product_id = identity.removeprefix("product:")
            else:
                product_id = identity
            if product_id:
                visible_product_ids.add(product_id)
        summary["unique_products"] = len(visible_product_ids)
        summary["reappeared"] = int(self.connection.execute(
            "SELECT COUNT(*) FROM change_events WHERE event_type IN ('MENU_REAPPEARED','PRODUCT_REAPPEARED')"
        ).fetchone()[0])
        summary["new_product_paths"] = int(self.connection.execute(
            "SELECT COUNT(*) FROM change_events WHERE event_type='NEW_PRODUCT_PATH'"
        ).fetchone()[0])
        return summary

    def graph(self, limit: int = 500) -> dict:
        """Return the persisted page graph for the authenticated dashboard."""
        nodes = [dict(row) for row in self.connection.execute(
            "SELECT * FROM monitored_nodes ORDER BY last_seen_at DESC LIMIT ?", (limit,)
        ).fetchall()]
        edges = [dict(row) for row in self.connection.execute(
            "SELECT * FROM monitored_edges ORDER BY last_seen_at DESC LIMIT ?", (limit * 2,)
        ).fetchall()]
        elements = [dict(row) for row in self.connection.execute(
            "SELECT * FROM monitored_elements ORDER BY last_seen_at DESC LIMIT ?", (limit * 2,)
        ).fetchall()]
        return {"nodes": nodes, "edges": edges, "elements": elements}

    def set_paused(self, paused: bool) -> None:
        with self.transaction() as con:
            con.execute("UPDATE monitor_status SET paused=? WHERE id=1", (int(paused),))

    def pending_outbox(self) -> list[sqlite3.Row]:
        return self.connection.execute(
            """SELECT o.*,e.event_type,e.new_data_json
               FROM notification_outbox o JOIN change_events e ON e.id=o.event_id
               WHERE o.status='PENDING'
                 AND e.event_type NOT IN (
                   'NEW_BUTTON','BUTTON_REAPPEARED','BUTTON_DISAPPEARED',
                   'NEW_INTERNAL_LINK','LINK_REAPPEARED','LINK_DISAPPEARED','NEW_REVEALED_CONTENT'
                 )
               ORDER BY o.id"""
        ).fetchall()

    def outbox_sent(self, outbox_id: int) -> None:
        with self.transaction() as con:
            con.execute("UPDATE notification_outbox SET status='SENT',attempt_count=attempt_count+1,sent_at=?,last_error=NULL WHERE id=?", (utc_now(), outbox_id))
            con.execute("UPDATE change_events SET notification_status='SENT' WHERE id=(SELECT event_id FROM notification_outbox WHERE id=?)", (outbox_id,))

    def outbox_failed(self, outbox_id: int, error: str) -> None:
        safe_error = re.sub(
            r"(https://api\.telegram\.org/bot)[^/\s]+",
            r"\1[REDACTED]",
            error,
            flags=re.IGNORECASE,
        )[:2000]
        with self.transaction() as con:
            con.execute(
                """UPDATE notification_outbox
                   SET attempt_count=attempt_count+1,
                       status=CASE WHEN attempt_count+1>=? THEN 'FAILED' ELSE 'PENDING' END,
                       last_error=?
                   WHERE id=?""",
                (MAX_NOTIFICATION_ATTEMPTS, safe_error, outbox_id),
            )
            con.execute("UPDATE change_events SET notification_status='FAILED' WHERE id=(SELECT event_id FROM notification_outbox WHERE id=?)", (outbox_id,))

    def events(self, limit: int = 50) -> list[dict]:
        return [dict(row) for row in self.connection.execute(
            """SELECT * FROM change_events
               WHERE event_type NOT IN (
                 'NEW_BUTTON','BUTTON_REAPPEARED','BUTTON_DISAPPEARED',
                 'NEW_INTERNAL_LINK','LINK_REAPPEARED','LINK_DISAPPEARED','NEW_REVEALED_CONTENT'
               )
               ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()]

    def schedule_stock_probe(self, product_key: str, product_url: str,
                             product_name: str = "", interval_seconds: int = 180) -> int:
        """Create a durable job and a numbered appearance for the product."""
        now = utc_now()
        with self.transaction() as con:
            con.execute(
                """INSERT INTO stock_probe_jobs(
                   product_key,product_url,product_name,status,interval_seconds,next_run_at,
                   activation_episode,enabled_at,created_at,updated_at)
                   VALUES(?,?,?,'PENDING',?,?,1,?,?,?)
                   ON CONFLICT(product_key) DO UPDATE SET
                       product_url=excluded.product_url,
                       product_name=CASE WHEN excluded.product_name<>'' THEN excluded.product_name ELSE stock_probe_jobs.product_name END,
                       interval_seconds=excluded.interval_seconds,
                       status=CASE WHEN stock_probe_jobs.status IN ('DISABLED','PRESENCE_CHECK') THEN 'PENDING' ELSE stock_probe_jobs.status END,
                       next_run_at=CASE WHEN stock_probe_jobs.status IN ('DISABLED','PRESENCE_CHECK') THEN excluded.next_run_at ELSE stock_probe_jobs.next_run_at END,
                       activation_episode=CASE WHEN stock_probe_jobs.status IN ('DISABLED','PRESENCE_CHECK') THEN stock_probe_jobs.activation_episode+1 ELSE stock_probe_jobs.activation_episode END,
                       enabled_at=CASE WHEN stock_probe_jobs.status IN ('DISABLED','PRESENCE_CHECK') THEN excluded.enabled_at ELSE stock_probe_jobs.enabled_at END,
                       disabled_at=CASE WHEN stock_probe_jobs.status IN ('DISABLED','PRESENCE_CHECK') THEN NULL ELSE stock_probe_jobs.disabled_at END,
                       updated_at=excluded.updated_at""",
                (product_key, product_url, product_name, max(30, interval_seconds), now, now, now, now),
            )
            row = con.execute(
                "SELECT id,activation_episode,enabled_at,product_url,product_name FROM stock_probe_jobs WHERE product_key=?",
                (product_key,),
            ).fetchone()
            con.execute(
                """INSERT OR IGNORE INTO stock_product_appearances(
                     product_key,appearance_number,product_url,product_name,started_at)
                   VALUES(?,?,?,?,?)""",
                (product_key, row["activation_episode"], row["product_url"], row["product_name"], row["enabled_at"] or now),
            )
            return int(row["id"])

    def disable_stock_probe(self, product_key: str | None = None,
                            product_url: str | None = None) -> int:
        """End the current numbered appearance when its shop tab disappears."""
        if not product_key and not product_url:
            return 0
        now = utc_now()
        clauses = []
        values: list[str] = []
        if product_key:
            clauses.append("product_key=?")
            values.append(product_key)
        if product_url:
            clauses.append("product_url=?")
            values.append(product_url)
        where = " OR ".join(clauses)
        with self.transaction() as con:
            rows = con.execute(
                f"SELECT * FROM stock_probe_jobs WHERE ({where}) AND status NOT IN ('DISABLED','PRESENCE_CHECK','IGNORED')",
                values,
            ).fetchall()
            for row in rows:
                next_check = (
                    datetime.now(timezone.utc) + timedelta(seconds=max(30, int(row["interval_seconds"])))
                ).isoformat(timespec="seconds")
                con.execute(
                    """UPDATE stock_probe_jobs SET status='DISABLED',disabled_at=?,next_run_at=?,updated_at=?
                       WHERE id=?""",
                    (now, next_check, now, row["id"]),
                )
                con.execute(
                    """UPDATE stock_product_appearances SET ended_at=?,end_reason='PRODUCT_DISAPPEARED'
                       WHERE product_key=? AND appearance_number=? AND ended_at IS NULL""",
                    (now, row["product_key"], row["activation_episode"]),
                )
            return len(rows)

    def claim_due_stock_presence_job(self) -> dict | None:
        """Lease one disabled product for a single lightweight presence GET."""
        now = utc_now()
        with self.transaction() as con:
            row = con.execute(
                """SELECT * FROM stock_probe_jobs
                   WHERE status='DISABLED' AND next_run_at<=?
                   ORDER BY next_run_at,id LIMIT 1""",
                (now,),
            ).fetchone()
            if row is None:
                return None
            updated = con.execute(
                """UPDATE stock_probe_jobs SET status='PRESENCE_CHECK',last_started_at=?,updated_at=?
                   WHERE id=? AND status='DISABLED'""",
                (now, now, row["id"]),
            )
            return dict(row) if updated.rowcount else None

    def defer_stock_presence(self, job_id: int, error: str | None = None) -> None:
        now = utc_now()
        with self.transaction() as con:
            job = con.execute("SELECT * FROM stock_probe_jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                return
            next_check = (
                datetime.now(timezone.utc) + timedelta(seconds=max(30, int(job["interval_seconds"])))
            ).isoformat(timespec="seconds")
            con.execute(
                """UPDATE stock_probe_jobs SET status='DISABLED',next_run_at=?,last_finished_at=?,
                   last_error=?,updated_at=? WHERE id=? AND status='PRESENCE_CHECK'""",
                (next_check, now, (error or "")[:2000] or None, now, job_id),
            )

    def start_new_stock_appearance(self, job_id: int) -> bool:
        """Treat a reappearing name as a brand-new numbered shop appearance."""
        now = utc_now()
        with self.transaction() as con:
            job = con.execute("SELECT * FROM stock_probe_jobs WHERE id=?", (job_id,)).fetchone()
            if job is None or job["status"] not in {"DISABLED", "PRESENCE_CHECK"}:
                return False
            appearance_number = int(job["activation_episode"]) + 1
            con.execute(
                """UPDATE stock_probe_jobs SET status='PENDING',activation_episode=?,enabled_at=?,
                   disabled_at=NULL,next_run_at=?,last_error=NULL,updated_at=? WHERE id=?""",
                (appearance_number, now, now, now, job_id),
            )
            con.execute(
                """INSERT INTO stock_product_appearances(
                     product_key,appearance_number,product_url,product_name,started_at)
                   VALUES(?,?,?,?,?)""",
                (job["product_key"], appearance_number, job["product_url"], job["product_name"], now),
            )
            return True

    def claim_due_stock_job(self) -> dict | None:
        """Atomically claim the oldest due job for the single stock worker."""
        now = utc_now()
        with self.transaction() as con:
            row = con.execute(
                """SELECT * FROM stock_probe_jobs
                   WHERE status IN ('PENDING','SCHEDULED','FAILED') AND next_run_at<=?
                   ORDER BY CASE status WHEN 'SCHEDULED' THEN 0 WHEN 'PENDING' THEN 1 ELSE 2 END,
                            next_run_at,id LIMIT 1""",
                (now,),
            ).fetchone()
            if row is None:
                return None
            updated = con.execute(
                "UPDATE stock_probe_jobs SET status='RUNNING',last_started_at=?,updated_at=? WHERE id=? AND status<>'RUNNING'",
                (now, now, row["id"]),
            )
            return dict(row) if updated.rowcount else None

    def stock_variants(self, product_key: str) -> list[dict]:
        rows = self.connection.execute(
            "SELECT * FROM stock_variants WHERE product_key=? AND active=1 ORDER BY id", (product_key,)
        ).fetchall()
        return [dict(row) | {"options": json.loads(row["options_json"])} for row in rows]

    def complete_stock_probe(self, job_id: int, variants: list[dict], observations: list[dict],
                             source: str = "SFCC_PRODUCT_VARIATION") -> list[dict]:
        """Persist a successful run and emit only real quantity/status changes."""
        now = utc_now()
        events: list[dict] = []
        with self.transaction() as con:
            job = con.execute("SELECT * FROM stock_probe_jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                raise ValueError("stock probe job no longer exists")
            if job["status"] != "RUNNING":
                return []
            con.execute("UPDATE stock_variants SET active=0 WHERE product_key=?", (job["product_key"],))
            for variant in variants:
                options_json = json.dumps(variant.get("options") or {}, ensure_ascii=False, sort_keys=True)
                con.execute(
                    """INSERT INTO stock_variants(product_key,variant_id,probe_url,options_json,active,first_seen_at,last_seen_at)
                       VALUES(?,?,?,?,1,?,?)
                       ON CONFLICT(product_key,variant_id) DO UPDATE SET
                         probe_url=excluded.probe_url,options_json=excluded.options_json,active=1,last_seen_at=excluded.last_seen_at""",
                    (job["product_key"], variant["variant_id"], variant["probe_url"], options_json, now, now),
                )
            for observation in observations:
                previous = con.execute(
                    """SELECT * FROM stock_observations
                       WHERE product_key=? AND variant_id=? AND activation_episode=?
                       ORDER BY id DESC LIMIT 1""",
                    (job["product_key"], observation["variant_id"], job["activation_episode"]),
                ).fetchone()
                options_json = json.dumps(observation.get("options") or {}, ensure_ascii=False, sort_keys=True)
                checked_at = observation.get("checked_at") or now
                con.execute(
                    """INSERT INTO stock_observations(
                         job_id,product_key,variant_id,options_json,status,quantity,lower_bound,quantity_cap,
                         source,error,activation_episode,checked_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (job_id, job["product_key"], observation["variant_id"], options_json,
                     observation["status"], observation.get("quantity"), observation.get("lower_bound"),
                     observation["quantity_cap"], source, observation.get("error"),
                     job["activation_episode"], checked_at),
                )
                old_state = None
                if previous is not None:
                    old_state = {
                        "status": previous["status"], "quantity": previous["quantity"],
                        "lower_bound": previous["lower_bound"],
                    }
                new_state = {
                    "status": observation["status"], "quantity": observation.get("quantity"),
                    "lower_bound": observation.get("lower_bound"),
                }
                if old_state is not None and old_state != new_state:
                    data = {
                        "element_type": "STOCK_VARIANT",
                        "product_key": job["product_key"],
                        "product_name": job["product_name"],
                        "variant_id": observation["variant_id"],
                        "options": observation.get("options") or {},
                        "status": observation["status"],
                        "quantity": observation.get("quantity"),
                        "lower_bound": observation.get("lower_bound"),
                        "quantity_cap": observation["quantity_cap"],
                        "page_url": job["product_url"],
                        "href": job["product_url"],
                        "checked_at": checked_at,
                    }
                    event_type = "VARIANT_RESTOCKED" if old_state.get("quantity") == 0 and (new_state.get("quantity") or new_state.get("lower_bound") or 0) > 0 else "STOCK_CHANGED"
                    identity = f"stock:{job['product_key']}:{observation['variant_id']}"
                    self._record_event_locked(con, event_type, identity, old_state, data, source)
                    events.append({"event_type": event_type, "menu_identity": identity, "old": old_state, "new": data})
            interval = max(30, int(job["interval_seconds"]))
            current_time = datetime.now(timezone.utc)
            try:
                started_at = datetime.fromisoformat(job["last_started_at"])
            except (TypeError, ValueError):
                started_at = current_time
            # Keep the requested start-to-start cadence. A long probe does
            # not silently turn a 3-minute monitor into 3 minutes plus its
            # own runtime; overdue work becomes immediately eligible.
            next_time = max(current_time, started_at + timedelta(seconds=interval))
            next_run = next_time.isoformat(timespec="seconds")
            con.execute(
                """UPDATE stock_probe_jobs SET status='SCHEDULED',next_run_at=?,last_finished_at=?,
                   failure_count=0,last_error=NULL,updated_at=? WHERE id=?""",
                (next_run, now, now, job_id),
            )
        return events

    def fail_stock_probe(self, job_id: int, error: str, delay_seconds: int | None = None) -> None:
        now = utc_now()
        with self.transaction() as con:
            job = con.execute("SELECT interval_seconds FROM stock_probe_jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                return
            delay = max(30, int(delay_seconds or job["interval_seconds"]))
            next_run = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat(timespec="seconds")
            con.execute(
                """UPDATE stock_probe_jobs SET status='FAILED',next_run_at=?,last_finished_at=?,
                   failure_count=failure_count+1,last_error=?,updated_at=?
                   WHERE id=? AND status='RUNNING'""",
                (next_run, now, error[:2000], now, job_id),
            )

    def stock_summary(self) -> dict:
        job_rows = self.connection.execute(
            "SELECT status,COUNT(*) AS count FROM stock_probe_jobs GROUP BY status"
        ).fetchall()
        latest = self.connection.execute(
            """SELECT o.* FROM stock_observations o
               JOIN (SELECT product_key,variant_id,MAX(id) AS id FROM stock_observations GROUP BY product_key,variant_id) x
                 ON x.id=o.id ORDER BY o.product_key,o.variant_id"""
        ).fetchall()
        return {
            "jobs": {row["status"]: row["count"] for row in job_rows},
            "interval_seconds": self.get_setting("stock_check_interval_seconds") or "180",
            "variants": [dict(row) | {"options": json.loads(row["options_json"])} for row in latest],
        }

    def stock_history(self, hours: int = 168) -> dict:
        """Return one independent graph record for every numbered appearance."""
        hours = min(24 * 30, max(1, int(hours)))
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
        appearances = self.connection.execute(
            """SELECT a.*,j.status AS job_status,j.interval_seconds,j.next_run_at,
                      j.last_finished_at,j.activation_episode AS current_appearance
               FROM stock_product_appearances a
               JOIN stock_probe_jobs j ON j.product_key=a.product_key
               WHERE (a.ended_at IS NULL AND j.status<>'IGNORED')
                  OR EXISTS(
                       SELECT 1 FROM stock_observations o
                       WHERE o.product_key=a.product_key
                         AND o.activation_episode=a.appearance_number
                         AND o.checked_at>=?
                  )
               ORDER BY CASE WHEN a.ended_at IS NULL AND a.appearance_number=j.activation_episode THEN 0 ELSE 1 END,
                        a.started_at DESC""",
            (since,),
        ).fetchall()
        products = []
        for appearance in appearances:
            observations = self.connection.execute(
                """SELECT * FROM stock_observations
                   WHERE product_key=? AND activation_episode=? AND checked_at>=?
                   ORDER BY checked_at,id LIMIT 50000""",
                (appearance["product_key"], appearance["appearance_number"], since),
            ).fetchall()
            series: dict[str, dict] = {}
            for row in observations:
                options = json.loads(row["options_json"])
                option_labels = [
                    str(value.get("label") or value.get("value") or key)
                    for key, value in options.items() if isinstance(value, dict)
                ]
                item = series.setdefault(row["variant_id"], {
                    "variant_id": row["variant_id"],
                    "label": " / ".join(option_labels) or row["variant_id"],
                    "options": options,
                    "points": [],
                })
                value = row["quantity"] if row["status"] in {"EXACT", "OUT_OF_STOCK"} else row["lower_bound"]
                item["points"].append({
                    "time": row["checked_at"],
                    "status": row["status"],
                    "value": value,
                    "quantity": row["quantity"],
                    "lower_bound": row["lower_bound"],
                    "appearance_number": appearance["appearance_number"],
                })
            active = (
                appearance["ended_at"] is None
                and appearance["appearance_number"] == appearance["current_appearance"]
                and appearance["job_status"] not in {"DISABLED", "IGNORED", "PRESENCE_CHECK"}
            )
            last_observed_at = observations[-1]["checked_at"] if observations else None
            products.append({
                "appearance_id": appearance["id"],
                "tracking_key": f"{appearance['product_key']}#{appearance['appearance_number']}",
                "product_key": appearance["product_key"],
                "appearance_number": appearance["appearance_number"],
                "product_name": appearance["product_name"],
                "product_url": appearance["product_url"],
                "status": appearance["job_status"] if active else "ENDED",
                "active": active,
                "started_at": appearance["started_at"],
                "ended_at": appearance["ended_at"],
                "end_reason": appearance["end_reason"],
                "interval_seconds": appearance["interval_seconds"],
                "next_run_at": appearance["next_run_at"] if active else None,
                "last_finished_at": last_observed_at,
                "series": list(series.values()),
            })
        return {"hours": hours, "products": products}

    def close(self) -> None:
        self.connection.close()
