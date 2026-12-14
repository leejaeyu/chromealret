from dataclasses import replace
from pathlib import Path

from app.database import Repository
from app.fetchers.base import FetchResult
from app.fetchers.http_fetcher import FetchError
from app.models import MenuItem, ObservedElement
from app.parsers import PageParser
from app.services.page_scan import PageScanService
from app.services.stock_probe import StockProbeService

URL = 'https://www.chromehearts.com/hat/trucker-hat/HAT.html'
TAB = MenuItem.make('Hat', 'https://www.chromehearts.com/hat', None, None, 0, 0)
HTML = """<main><div class='product-detail' data-pid='HAT'>
<span class='product-metadata' data-pid='HAT' data-name='TRUCKER HAT' data-price='375'></span>
<input class='add-to-cart-url' value='/on/demandware.store/Sites-ChromeHearts-Site/en_US/Cart-AddProduct'>
</div></main>"""
SOLD_OUT = HTML.replace("<input class='add-to-cart-url' value='/on/demandware.store/Sites-ChromeHearts-Site/en_US/Cart-AddProduct'>", '')


class Fetcher:
    html = HTML
    error = None
    missing = False

    def fetch_url(self, url, **kwargs):
        if self.error:
            raise FetchError(self.error)
        return FetchResult(200, '<main>Home</main>' if self.missing else self.html,
                           final_url='https://www.chromehearts.com/' if self.missing else URL)


def test_hat_stays_visible_then_reappears_after_restart_as_second_stock_episode(tmp_path):
    db = tmp_path / 'monitor.db'
    repo = Repository(db)
    fetcher = Fetcher()
    scanner = PageScanService(fetcher, PageParser(), repo, 'test')
    stock = StockProbeService(repo, None)
    events = scanner.scan([TAB])
    assert [e['event_type'] for e in events] == ['NEW_PRODUCT']
    stock.enqueue_events(events)
    for _ in range(4):
        assert scanner.scan([TAB]) == []
    assert repo.connection.execute("SELECT presence_state FROM monitored_elements").fetchone()[0] == 'VISIBLE'
    fetcher.html = SOLD_OUT
    scanner.scan([TAB])
    assert repo.connection.execute("SELECT stock_status FROM monitored_elements").fetchone()[0] == 'SOLD_OUT'
    assert repo.connection.execute("SELECT status FROM stock_probe_jobs").fetchone()[0] == 'PENDING'
    fetcher.missing = True
    assert scanner.scan([TAB]) == []
    events = scanner.scan([TAB])
    assert [e['event_type'] for e in events] == ['PRODUCT_DISAPPEARED']
    stock.enqueue_events(events)
    assert repo.connection.execute("SELECT status FROM stock_probe_jobs").fetchone()[0] == 'DISABLED'
    with repo.transaction() as con:
        con.execute("UPDATE monitored_nodes SET last_seen_at='2026-01-01T00:00:00+00:00'")
        con.execute("UPDATE stock_product_appearances SET started_at='2026-01-01T00:00:00+00:00', ended_at='2026-01-02T00:00:00+00:00'")
    repo.close()
    repo = Repository(db)
    fetcher.missing = False
    fetcher.html = HTML
    scanner = PageScanService(fetcher, PageParser(), repo, 'test')
    stock = StockProbeService(repo, None)
    # No menu entry: persisted detail targets must still detect the return.
    events = scanner.scan([])
    assert [e['event_type'] for e in events] == ['PRODUCT_REAPPEARED']
    stock.enqueue_events(events)
    stock.enqueue_events(events)
    job = repo.connection.execute('SELECT * FROM stock_probe_jobs').fetchone()
    assert job['activation_episode'] == 2
    assert job['status'] == 'PENDING'
    assert scanner.scan([TAB]) == []
    assert repo.connection.execute("SELECT COUNT(*) FROM change_events WHERE event_type='PRODUCT_REAPPEARED'").fetchone()[0] == 1
    assert repo.connection.execute('SELECT COUNT(*) FROM stock_product_appearances').fetchone()[0] == 2
    repo.close()


def test_partial_and_blocked_detail_responses_do_not_remove_product(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    fetcher = Fetcher()
    scanner = PageScanService(fetcher, PageParser(), repo, 'test')
    scanner.scan([TAB])
    fetcher.error = 'HTTP 403'
    for _ in range(3):
        assert scanner.scan([]) == []
    fetcher.error = None
    fetcher.html = '<main>Temporary incomplete page</main>'
    for _ in range(3):
        assert scanner.scan([]) == []
    row = repo.connection.execute('SELECT * FROM monitored_elements').fetchone()
    assert row['presence_state'] == 'VISIBLE'
    assert row['missing_count'] == 0
    repo.close()


def test_same_product_on_another_path_prevents_end_and_duplicate_return_alert(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    a = ObservedElement('https://example.test/a', 'PRODUCT', 'a:HAT', 'Hat', URL,
                        None, 'PAGE_NAVIGATION', 'PRODUCT', payload_extra={'master_product_id': 'HAT'})
    b = replace(a, page_url='https://example.test/b', identity_key='b:HAT')
    repo.observe_page_elements(a.page_url, [a], 'test')
    repo.observe_page_elements(b.page_url, [b], 'test')
    repo.observe_page_elements(a.page_url, [], 'test')
    assert repo.observe_page_elements(a.page_url, [], 'test') == []
    assert repo.observe_page_elements(a.page_url, [a], 'test') == []
    for element in (a, b):
        repo.observe_page_elements(element.page_url, [], 'test', defer_missing=True)
        repo.observe_page_elements(element.page_url, [], 'test', defer_missing=True)
    assert len(repo.finalize_product_absence('test')) == 1
    assert repo.observe_page_elements(b.page_url, [b], 'test')[0]['event_type'] == 'PRODUCT_REAPPEARED'
    assert repo.observe_page_elements(a.page_url, [a], 'test') == []
    repo.close()


class SimpleClient:
    def get(self, url, **kwargs):
        from urllib.parse import parse_qs, urlsplit
        class Response:
            status_code = 200
            text = HTML
            def json(self):
                q = int(parse_qs(urlsplit(url).query)['quantity'][0])
                return {'product': {'id': 'HAT', 'productType': 'simple', 'online': True,
                    'readyToOrder': True, 'selectedQuantity': q, 'available': q <= 3,
                    'variationAttributes': []}}
        return Response()


def test_one_size_product_with_no_swatches_can_measure_stock(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    repo.schedule_stock_probe('HAT', URL, 'TRUCKER HAT')
    service = StockProbeService(repo, SimpleClient(), quantity_cap=8, request_interval_seconds=0)
    result = service.run_due_once()
    assert result['result'] == 'SUCCESS'
    observation = repo.connection.execute('SELECT * FROM stock_observations').fetchone()
    assert observation['status'] == 'EXACT'
    assert observation['quantity'] == 3
    repo.disable_stock_probe(product_key='HAT')
    job = repo.claim_due_stock_presence_job()
    with repo.transaction() as con:
        con.execute("UPDATE stock_probe_jobs SET next_run_at='2000-01-01T00:00:00+00:00'")
    assert service.run_due_once()['result'] == 'NEW_APPEARANCE'
    assert repo.connection.execute('SELECT activation_episode FROM stock_probe_jobs').fetchone()[0] == 2
    repo.close()


def test_ended_product_with_failed_measurement_remains_in_history(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    job = repo.schedule_stock_probe('HAT', URL, 'Hat')
    repo.claim_due_stock_job()
    repo.fail_stock_probe(job, 'NO_VARIATION_URL')
    repo.disable_stock_probe(product_key='HAT')
    history = repo.stock_history(24)['products']
    assert len(history) == 1
    assert history[0]['series'] == []
    assert history[0]['last_error'] == 'NO_VARIATION_URL'
    assert history[0]['status'] == 'ENDED'
    repo.close()

def test_new_tab_is_scanned_without_waiting_for_category_interval(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    fetcher = Fetcher()
    scanner = PageScanService(fetcher, PageParser(), repo, 'test', category_interval_seconds=900, detail_interval_seconds=3600)
    scanner.scan([])
    events = scanner.scan([TAB])
    assert [e['event_type'] for e in events] == ['NEW_PRODUCT']
    repo.close()


def test_one_size_response_with_wrong_product_id_never_records_quantity(tmp_path):
    class WrongClient(SimpleClient):
        def get(self, url, **kwargs):
            response = super().get(url, **kwargs)
            original = response.json
            def wrong_json():
                result = original()
                result['product']['id'] = 'OTHER'
                return result
            response.json = wrong_json
            return response
    repo = Repository(tmp_path / 'monitor.db')
    repo.schedule_stock_probe('HAT', URL, 'Hat')
    service = StockProbeService(repo, WrongClient(), quantity_cap=8, request_interval_seconds=0)
    assert service.run_due_once()['result'] == 'FAILED'
    assert repo.connection.execute('SELECT COUNT(*) FROM stock_observations').fetchone()[0] == 0
    assert repo.connection.execute('SELECT status FROM stock_probe_jobs').fetchone()[0] == 'FAILED'
    repo.close()


def test_stock_is_queued_even_if_notification_delivery_crashes(tmp_path):
    from app.fetchers.fixture_fetcher import FixtureMenuFetcher
    from app.parsers import ShopParser
    from app.services.monitor import MonitorService
    from app.services.notifier import TelegramNotifier
    repo = Repository(tmp_path / 'monitor.db')
    class Scanner:
        def scan(self, *args, **kwargs):
            return [{'event_type': 'NEW_PRODUCT', 'new': {'product': {
                'master_product_id': 'HAT', 'name': 'Hat', 'url': URL}}}]
    service = MonitorService(repo, FixtureMenuFetcher(Path('fixtures/baseline.html')),
        ShopParser(), TelegramNotifier(None, None), 180, 'test',
        page_scanner=Scanner(), stock_probe=StockProbeService(repo, None))
    def failed_delivery():
        raise RuntimeError('notification delivery failed')
    service.deliver_outbox = failed_delivery
    assert service.check_once()['result'] == 'ERROR'
    assert repo.connection.execute('SELECT product_key,status FROM stock_probe_jobs').fetchone()[:] == ('HAT','PENDING')
    repo.close()

def test_presence_worker_alerts_once_and_scanner_does_not_create_third_episode(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    fetcher = Fetcher()
    scanner = PageScanService(fetcher, PageParser(), repo, 'test')
    stock = StockProbeService(repo, SimpleClient(), quantity_cap=8, request_interval_seconds=0)
    stock.enqueue_events(scanner.scan([TAB]))
    fetcher.missing = True
    scanner.scan([TAB])
    stock.enqueue_events(scanner.scan([TAB]))
    with repo.transaction() as con:
        con.execute("UPDATE stock_probe_jobs SET next_run_at='2000-01-01T00:00:00+00:00'")
    result = stock.run_due_once()
    assert result['result'] == 'NEW_APPEARANCE'
    assert [e['event_type'] for e in result['events']] == ['PRODUCT_REAPPEARED']
    fetcher.missing = False
    stock.enqueue_events(scanner.scan([TAB]))
    assert repo.connection.execute('SELECT activation_episode FROM stock_probe_jobs').fetchone()[0] == 2
    assert repo.connection.execute("SELECT COUNT(*) FROM change_events WHERE event_type='PRODUCT_REAPPEARED'").fetchone()[0] == 1
    repo.close()
