from __future__ import annotations

from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.database import Repository
from app.services.stock_probe import StockProbeService


PRODUCT_URL = "https://www.chromehearts.com/category/item/MASTER.html"
VARIATION_URL = "https://www.chromehearts.com/on/demandware.store/Sites-ChromeHearts-US-Site/en_US/Product-Variation"


class Response:
    def __init__(self, status_code: int, text: str = "", payload: dict | None = None):
        self.status_code = status_code
        self.text = text
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class GenericOptionClient:
    def __init__(self):
        self.stock = {"SHORT": 3, "LONG": 8}
        self.urls: list[str] = []
        self.gone = False

    def get(self, url: str, headers: dict | None = None):
        self.urls.append(url)
        if url == PRODUCT_URL:
            if self.gone:
                return Response(404, "not found")
            default = f"{VARIATION_URL}?pid=MASTER&dwvar_MASTER_length=SHORT&quantity=1"
            return Response(200, f"<main><div data-defaultvariant-url='{default}'></div></main>")
        query = parse_qs(urlsplit(url).query)
        value = query.get("dwvar_MASTER_length", ["SHORT"])[0]
        quantity = int(query.get("quantity", ["1"])[0])
        values = []
        for option in ("SHORT", "LONG"):
            values.append({
                "value": option,
                "displayValue": option.title(),
                "selected": option == value,
                "selectable": True,
                "url": f"{VARIATION_URL}?pid=MASTER&dwvar_MASTER_length={option}",
            })
        product = {
            "id": f"VAR-{value}",
            "productType": "variant",
            "readyToOrder": True,
            "online": True,
            "selectedQuantity": quantity,
            "available": quantity <= self.stock[value],
            "variationAttributes": [{
                "id": "length", "attributeId": "length", "displayName": "Length", "values": values,
            }],
        }
        return Response(200, payload={"product": product})


def test_generic_options_are_discovered_and_exact_stock_is_scheduled(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    client = GenericOptionClient()
    job_id = repo.schedule_stock_probe("MASTER", PRODUCT_URL, "Generic Item", 180)
    service = StockProbeService(
        repo, client, interval_seconds=180, quantity_cap=8,
        request_interval_seconds=0, max_requests_per_run=100,
    )

    result = service.run_due_once()

    assert result["result"] == "SUCCESS"
    assert result["variants"] == 2
    rows = {row["variant_id"]: row for row in repo.stock_summary()["variants"]}
    assert rows["VAR-SHORT"]["status"] == "EXACT"
    assert rows["VAR-SHORT"]["quantity"] == 3
    assert rows["VAR-LONG"]["status"] == "LOWER_BOUND"
    assert rows["VAR-LONG"]["lower_bound"] == 8
    assert rows["VAR-SHORT"]["options"]["length"] == {
        "name": "Length", "value": "SHORT", "label": "Short",
    }
    job = repo.connection.execute("SELECT * FROM stock_probe_jobs WHERE id=?", (job_id,)).fetchone()
    assert job["status"] == "SCHEDULED"
    started = datetime.fromisoformat(job["last_started_at"])
    next_run = datetime.fromisoformat(job["next_run_at"])
    assert 179 <= (next_run - started).total_seconds() <= 181
    assert service.run_due_once()["result"] == "IDLE"
    repo.close()


def test_changed_quantity_emits_one_stock_event(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    client = GenericOptionClient()
    job_id = repo.schedule_stock_probe("MASTER", PRODUCT_URL, "Generic Item", 180)
    service = StockProbeService(repo, client, quantity_cap=8, request_interval_seconds=0)
    assert service.run_due_once()["result"] == "SUCCESS"

    client.stock["SHORT"] = 4
    with repo.transaction() as con:
        con.execute("UPDATE stock_probe_jobs SET status='PENDING',next_run_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job_id,))
    result = service.run_due_once()

    assert result["result"] == "SUCCESS"
    assert len(result["events"]) == 1
    assert result["events"][0]["event_type"] == "STOCK_CHANGED"
    assert result["events"][0]["new"]["quantity"] == 4
    assert result["events"][0]["new"]["options"]["length"]["label"] == "Short"
    assert repo.pending_outbox() == []
    repo.close()


def test_variant_restock_is_recorded_without_telegram_notification(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    client = GenericOptionClient()
    client.stock["SHORT"] = 0
    job_id = repo.schedule_stock_probe("MASTER", PRODUCT_URL, "Generic Item", 180)
    service = StockProbeService(repo, client, quantity_cap=8, request_interval_seconds=0)
    assert service.run_due_once()["result"] == "SUCCESS"

    client.stock["SHORT"] = 1
    with repo.transaction() as con:
        con.execute(
            "UPDATE stock_probe_jobs SET status='PENDING',next_run_at='2000-01-01T00:00:00+00:00' WHERE id=?",
            (job_id,),
        )
    result = service.run_due_once()

    assert result["events"][0]["event_type"] == "VARIANT_RESTOCKED"
    assert repo.pending_outbox() == []
    assert repo.connection.execute(
        "SELECT COUNT(*) FROM change_events WHERE event_type='VARIANT_RESTOCKED'"
    ).fetchone()[0] == 1
    repo.close()


def test_startup_archives_legacy_pending_stock_notifications(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    now = "2026-01-01T00:00:00+00:00"
    with repo.transaction() as con:
        event_id = con.execute(
            """INSERT INTO change_events(
                 event_type,menu_identity,detected_at,source,notification_status)
               VALUES('STOCK_CHANGED','stock:legacy',?,'legacy','PENDING')""",
            (now,),
        ).lastrowid
        con.execute(
            """INSERT INTO notification_outbox(event_id,destination,payload,created_at)
               VALUES(?,'telegram','{}',?)""",
            (event_id, now),
        )

    assert repo.archive_pending_stock_notifications() == 1
    assert repo.pending_outbox() == []
    row = repo.connection.execute("SELECT status,last_error FROM notification_outbox").fetchone()
    assert row["status"] == "SKIPPED"
    assert "stock Telegram notifications disabled" in row["last_error"]
    assert repo.archive_pending_stock_notifications() == 0
    repo.close()


def test_new_product_event_queues_only_valid_chromehearts_product(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    service = StockProbeService(repo, GenericOptionClient(), request_interval_seconds=0)
    events = [{
        "event_type": "NEW_PRODUCT",
        "new": {"product": {"master_product_id": "MASTER", "name": "Item", "url": PRODUCT_URL}},
    }, {
        "event_type": "NEW_PRODUCT",
        "new": {"product": {"master_product_id": "OTHER", "url": "https://example.test/item.html"}},
    }]

    assert service.enqueue_events(events) == 1
    row = repo.connection.execute("SELECT * FROM stock_probe_jobs").fetchone()
    assert row["product_key"] == "MASTER"
    assert row["interval_seconds"] == 180
    repo.close()


def test_due_recurring_job_is_prioritized_over_initial_backlog(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    recurring_id = repo.schedule_stock_probe("RECURRING", PRODUCT_URL, "Recurring", 180)
    repo.schedule_stock_probe("NEW", PRODUCT_URL.replace("MASTER", "NEW"), "New", 180)
    claimed = repo.claim_due_stock_job()
    assert claimed["id"] == recurring_id
    repo.complete_stock_probe(recurring_id, [], [])
    with repo.transaction() as con:
        con.execute(
            "UPDATE stock_probe_jobs SET next_run_at='2000-01-01T00:00:00+00:00' WHERE id=?",
            (recurring_id,),
        )

    assert repo.claim_due_stock_job()["id"] == recurring_id
    repo.close()


def test_disappearance_ends_numbered_product_and_reappearance_is_new_graph(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    client = GenericOptionClient()
    service = StockProbeService(repo, client, quantity_cap=8, request_interval_seconds=0)
    new_event = {
        "event_type": "NEW_PRODUCT",
        "new": {"product": {"master_product_id": "MASTER", "name": "Item", "url": PRODUCT_URL}},
    }
    service.enqueue_events([new_event])
    assert service.run_due_once()["result"] == "SUCCESS"

    disappeared = {
        "event_type": "PRODUCT_DISAPPEARED",
        "menu_identity": f"product-detail:{PRODUCT_URL}|product:MASTER",
        "old": {"identity_key": f"product-detail:{PRODUCT_URL}|product:MASTER", "href": PRODUCT_URL},
    }
    assert service.enqueue_events([disappeared]) == 1
    job = repo.connection.execute("SELECT * FROM stock_probe_jobs WHERE product_key='MASTER'").fetchone()
    assert job["status"] == "DISABLED"
    assert job["disabled_at"]

    reappeared = {
        "event_type": "PRODUCT_REAPPEARED",
        "new": {"product": {"master_product_id": "MASTER", "name": "Item", "url": PRODUCT_URL}},
    }
    assert service.enqueue_events([reappeared]) == 1
    job = repo.connection.execute("SELECT * FROM stock_probe_jobs WHERE product_key='MASTER'").fetchone()
    assert job["status"] == "PENDING"
    assert job["activation_episode"] == 2
    assert service.run_due_once()["result"] == "SUCCESS"

    history = repo.stock_history(24)
    assert [product["tracking_key"] for product in history["products"]] == ["MASTER#2", "MASTER#1"]
    current, ended = history["products"]
    assert current["appearance_number"] == 2
    assert current["active"] is True
    assert current["ended_at"] is None
    assert ended["appearance_number"] == 1
    assert ended["active"] is False
    assert ended["ended_at"] is not None
    assert ended["end_reason"] == "PRODUCT_DISAPPEARED"
    assert {
        point["appearance_number"]
        for product in history["products"]
        for series in product["series"]
        for point in series["points"]
    } == {1, 2}
    assert all(
        point["appearance_number"] == product["appearance_number"]
        for product in history["products"]
        for series in product["series"]
        for point in series["points"]
    )
    repo.close()


def test_manually_ignored_product_stays_inactive_on_disappearance(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    repo.schedule_stock_probe("MASTER", PRODUCT_URL, "Item", 180)
    with repo.transaction() as con:
        con.execute("UPDATE stock_probe_jobs SET status='IGNORED' WHERE product_key='MASTER'")

    assert repo.disable_stock_probe(product_key="MASTER") == 0
    job = repo.connection.execute(
        "SELECT * FROM stock_probe_jobs WHERE product_key='MASTER'"
    ).fetchone()
    assert job["status"] == "IGNORED"
    assert repo.claim_due_stock_presence_job() is None
    repo.close()


def test_stock_404_waits_for_confirmed_presence_loss_then_reactivates(tmp_path: Path):
    repo = Repository(tmp_path / "monitor.db")
    client = GenericOptionClient()
    job_id = repo.schedule_stock_probe("MASTER", PRODUCT_URL, "Item", 180)
    service = StockProbeService(repo, client, quantity_cap=8, request_interval_seconds=0)
    assert service.run_due_once()["result"] == "SUCCESS"

    client.gone = True
    with repo.transaction() as con:
        con.execute(
            "UPDATE stock_probe_jobs SET status='SCHEDULED',next_run_at='2000-01-01T00:00:00+00:00' WHERE id=?",
            (job_id,),
        )
    assert service.run_due_once()["result"] == "FAILED"
    job = repo.connection.execute("SELECT * FROM stock_probe_jobs WHERE id=?", (job_id,)).fetchone()
    assert job["status"] == "FAILED"
    # The presence scanner, rather than a quantity request, confirms loss.
    repo.disable_stock_probe(product_key="MASTER")
    job = repo.connection.execute("SELECT * FROM stock_probe_jobs WHERE id=?", (job_id,)).fetchone()
    assert job["status"] == "DISABLED"

    with repo.transaction() as con:
        con.execute("UPDATE stock_probe_jobs SET next_run_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job_id,))
    assert service.run_due_once()["result"] == "STILL_DISABLED"
    client.gone = False
    with repo.transaction() as con:
        con.execute("UPDATE stock_probe_jobs SET next_run_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job_id,))
    assert service.run_due_once()["result"] == "NEW_APPEARANCE"
    job = repo.connection.execute("SELECT * FROM stock_probe_jobs WHERE id=?", (job_id,)).fetchone()
    assert job["status"] == "PENDING"
    assert job["activation_episode"] == 2
    appearances = repo.connection.execute(
        "SELECT appearance_number,ended_at FROM stock_product_appearances WHERE product_key='MASTER' ORDER BY appearance_number"
    ).fetchall()
    assert [row["appearance_number"] for row in appearances] == [1, 2]
    assert appearances[0]["ended_at"] is not None
    assert appearances[1]["ended_at"] is None
    repo.close()
