"""Regression: observed Silichrome product-set DOM (2026-12-15, US).

Only purchase-root structure and public product identifiers are reproduced;
no downloaded scripts, session cookies or account data are fixtures.
"""
from urllib.parse import parse_qs, urlsplit

import pytest

from app.database import Repository
from app.fetchers.base import FetchResult
from app.models import MenuItem, ObservedElement
from app.parsers import PageParser
from app.services.page_scan import PageScanService
from app.services.stock_probe import StockProbeService
from tests.test_stock_probe import Response

URL = 'https://www.chromehearts.com/silichrome/silichrome-cross-pendant-and-bs-fleur-pendant/175364_216257.html'
API = 'https://www.chromehearts.com/on/demandware.store/Sites-ChromeHearts-Site/en_US/Product-Variation'
PRODUCTS = [('175364RA7XXX445', '175364XXXXXX445', 'CH CROSS PENDANT'),
            ('216257RA7XXX445', '216257XXXXXX445', 'BS FLEUR PENDANT')]


def purchase_area(pid, master, name):
    return f'''<div class="product-detail set-item" data-pid="{pid}">
      <span class="product-metadata" data-pid="{pid}" data-name="{name}" data-price="140"></span>
      <button class="swatch-attribute color-attribute" data-swatchid="RA7"
        data-url="{API}?pid={master}&dwvar_{master}_color=">Purple</button>
      <select><option data-url="{API}?pid={pid}&dwvar_{master}_color=RA7&quantity=1">1</option></select>
      <input class="add-to-cart-url" value="/on/demandware.store/Sites-ChromeHearts-Site/en_US/Cart-AddProduct">
    </div>'''


HTML = '<main><div class="container product-detail product-set-detail" data-pid="175364_216257">' + ''.join(purchase_area(*p) for p in PRODUCTS) + '</div></main>'


class SetClient:
    wrong_family = False

    def __init__(self):
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        if url == URL:
            return Response(200, HTML)
        query = parse_qs(urlsplit(url).query)
        pid = query['pid'][0]
        index = next(i for i, p in enumerate(PRODUCTS) if pid in p[:2])
        if self.wrong_family:
            index = 1 - index
        variant, master, name = PRODUCTS[index]
        quantity = int(query['quantity'][0])
        return Response(200, payload={'product': {
            'id': variant, 'masterProductId': master, 'productName': name,
            'productType': 'variant', 'online': True, 'readyToOrder': True,
            'selectedQuantity': quantity, 'available': quantity <= (3, 5)[index],
            'variationAttributes': [{'id': 'color', 'values': [{
                'value': 'RA7', 'displayValue': 'Purple', 'selected': True, 'selectable': True,
                'url': f'{API}?pid={master}&dwvar_{master}_color=',
            }]}],
        }})


class SetFetcher:
    def fetch_url(self, url, **kwargs):
        return FetchResult(200, HTML, final_url=URL)


def test_set_container_is_not_a_third_product_and_duplicate_renderings_are_unique():
    parser = PageParser()
    details = parser.extract_product_details_many(HTML, URL)
    assert [p['product_id'] for p in details] == [p[0] for p in PRODUCTS]
    assert [len(p['colors']) for p in details] == [1, 1]
    repeated = HTML.replace('</main>', purchase_area(*PRODUCTS[0]) + '</main>')
    assert len(parser.extract_product_details_many(repeated, URL)) == 2


def test_nested_independent_product_does_not_hide_parent_with_own_metadata():
    parent = purchase_area(*PRODUCTS[0])
    nested = parent.rsplit('</div>', 1)[0] + purchase_area(*PRODUCTS[1]) + '</div>'
    details = PageParser().extract_product_details_many(nested, URL)
    assert [p['product_id'] for p in details] == [p[0] for p in PRODUCTS]
    assert [len(p['colors']) for p in details] == [1, 1]


def test_scanner_deduplicates_even_if_a_parser_returns_a_product_twice(tmp_path):
    class DuplicateParser(PageParser):
        def extract_product_details_many(self, html, url):
            products = super().extract_product_details_many(html, url)
            return [*products, products[0]]
    repo = Repository(tmp_path / 'monitor.db')
    scanner = PageScanService(SetFetcher(), DuplicateParser(), repo, 'test')
    elements, events = scanner._scan_one(URL, 'PRODUCT', True)
    assert len([e for e in elements if e.element_type == 'PRODUCT']) == 2
    assert len(events) == 2
    repo.close()


def test_response_option_link_cannot_escape_product_family(tmp_path):
    class LinkedClient(SetClient):
        def get(self, url, **kwargs):
            response = super().get(url, **kwargs)
            if response._payload:
                response._payload['product']['variationAttributes'][0]['values'].append({
                    'value': 'OTHER', 'selected': False, 'selectable': True,
                    'url': f'{API}?pid={PRODUCTS[1][1]}',
                })
            return response
    repo = Repository(tmp_path / 'monitor.db')
    repo.schedule_stock_probe(PRODUCTS[0][0], URL, PRODUCTS[0][2])
    client = LinkedClient()
    assert StockProbeService(repo, client, quantity_cap=8, request_interval_seconds=0).run_due_once()['result'] == 'SUCCESS'
    assert all(PRODUCTS[1][1] not in url for url in client.urls)
    repo.close()


def test_repository_duplicate_identity_does_not_rollback_other_products(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    elements = [ObservedElement(URL, 'PRODUCT', f'product-detail:{URL}|product:{p[0]}',
        p[2], URL, 'PRODUCT_DETAIL', 'PAGE_NAVIGATION', 'PRODUCT',
        payload_extra={'master_product_id': p[0]}) for p in PRODUCTS]
    events = repo.observe_page_elements(URL, [elements[0], *elements], 'test')
    assert [e['event_type'] for e in events] == ['NEW_PRODUCT', 'NEW_PRODUCT']
    assert repo.observe_page_elements(URL, [*elements, elements[1]], 'test') == []
    assert repo.connection.execute('SELECT COUNT(*) FROM monitored_elements').fetchone()[0] == 2
    repo.close()


@pytest.mark.parametrize('index', [0, 1])
def test_each_product_measures_only_its_own_variant_even_with_stale_cached_url(tmp_path, index):
    repo = Repository(tmp_path / 'monitor.db')
    pid, master, name = PRODUCTS[index]
    other = PRODUCTS[1 - index]
    job_id = repo.schedule_stock_probe(pid, URL, name)
    repo.complete_stock_probe(job_id, [{'variant_id': other[0], 'probe_url': f'{API}?pid={other[1]}', 'options': {}}], [])
    with repo.transaction() as con:
        con.execute("UPDATE stock_probe_jobs SET status='PENDING',next_run_at='2000-01-01T00:00:00+00:00'")
    client = SetClient()
    service = StockProbeService(repo, client, quantity_cap=8, request_interval_seconds=0)
    assert service.run_due_once()['result'] == 'SUCCESS'
    rows = repo.stock_summary()['variants']
    assert [(r['product_key'], r['variant_id'], r['quantity']) for r in rows] == [(pid, pid, (3, 5)[index])]
    requested_pids = {parse_qs(urlsplit(u).query)['pid'][0] for u in client.urls if 'Product-Variation' in u}
    assert requested_pids <= {pid, master}
    repo.close()


def test_wrong_response_family_is_rejected_without_stock_rows(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    repo.schedule_stock_probe(PRODUCTS[0][0], URL, PRODUCTS[0][2])
    client = SetClient()
    client.wrong_family = True
    result = StockProbeService(repo, client, quantity_cap=8, request_interval_seconds=0).run_due_once()
    assert result['result'] == 'FAILED'
    assert 'PRODUCT_MISMATCH' in result['error']
    assert repo.stock_summary()['variants'] == []
    repo.close()


def test_missing_target_does_not_fall_back_to_another_purchase_area(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    repo.schedule_stock_probe('MISSING', URL, 'Missing')
    client = SetClient()
    result = StockProbeService(repo, client, quantity_cap=8, request_interval_seconds=0).run_due_once()
    assert result['result'] == 'FAILED'
    assert client.urls == [URL]
    assert repo.stock_summary()['variants'] == []
    repo.close()


def test_new_tab_to_two_stock_jobs_and_presence_check_preserves_sibling(tmp_path):
    repo = Repository(tmp_path / 'monitor.db')
    scanner = PageScanService(SetFetcher(), PageParser(), repo, 'test', category_interval_seconds=0, detail_interval_seconds=0)
    tab = MenuItem.make('Silichrome', 'https://www.chromehearts.com/silichrome', None, None, 0, 0)
    events = scanner.scan([tab])
    assert [e['event_type'] for e in events] == ['NEW_PRODUCT', 'NEW_PRODUCT']
    stock = StockProbeService(repo, SetClient(), quantity_cap=8, request_interval_seconds=0)
    assert stock.enqueue_events(events) == 2
    assert stock.run_due_once()['result'] == 'SUCCESS'
    assert stock.run_due_once()['result'] == 'SUCCESS'
    assert scanner.scan([tab]) == []
    for _ in range(2):
        repo.disable_stock_probe(product_key=PRODUCTS[0][0])
        job = dict(repo.connection.execute('SELECT * FROM stock_probe_jobs WHERE product_key=?', (PRODUCTS[0][0],)).fetchone())
        assert stock._check_presence(job)['result'] == 'NEW_APPEARANCE'
    states = repo.connection.execute("SELECT presence_state FROM monitored_nodes WHERE identity_key LIKE 'product:%'").fetchall()
    assert [r[0] for r in states] == ['VISIBLE', 'VISIBLE']
    repo.close()
