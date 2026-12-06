"""Capture one Chrome Hearts product page and its read-only API evidence.

This is an evidence collector, not a cart client.  It deliberately never calls
Cart-AddProduct or another state-changing endpoint.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

# Running a file under ``scripts/`` sets sys.path[0] to that directory. Add
# the repository root so the capture can import the project parser directly.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.fetchers.http_fetcher import HttpMenuFetcher
from app.parsers.page_parser import PageParser


TARGET_URL = "https://www.chromehearts.com/scarf/math-plus-scarf/222575AEGXXX059.html"
CAPTURE_DIR = ROOT / "docs" / "research" / "captures" / "222575AEGXXX059"
SCRIPT_BASE = "https://www.chromehearts.com/on/demandware.static/Sites-ChromeHearts-Site/-/en_US/v1793987409232/js/"
SCRIPT_NAMES = ("productDetail.js", "main.js")


def _unique_strings(text: str) -> list[str]:
    values: set[str] = set()
    for pattern in (
        # Keep only endpoint-shaped literals.  The site bundles minified
        # templates in JavaScript, so a broad quoted-string regex would save
        # large unrelated fragments as if they were API paths.
        r"['\"]((?:https?://[^'\"]+|/on/demandware\.store/[^'\"]+))['\"]",
        r"['\"]((?:Product-(?:Variation|FullScreenImage|Show)|Cart-(?:AddProduct|MiniCartShow)|EShopWorld-[A-Za-z]+|__Analytics-[A-Za-z]+))['\"]",
    ):
        values.update(re.findall(pattern, text, flags=re.IGNORECASE))
    return sorted(value for value in values if len(value) <= 260)


def main() -> None:
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    fetcher = HttpMenuFetcher()
    parser = PageParser()
    try:
        response = fetcher.client.get(TARGET_URL)
        response.raise_for_status()
        html = response.text
        soup = BeautifulSoup(html, "html.parser")
        details = parser.extract_product_details_many(html, str(response.url))
        root = soup.select_one(".product-detail[data-pid]")
        metadata = soup.select_one(".product-metadata[data-pid]")

        (CAPTURE_DIR / "page.html").write_text(html, encoding="utf-8")

        scripts: dict[str, dict[str, object]] = {}
        for script_name in SCRIPT_NAMES:
            script_url = urljoin(SCRIPT_BASE, script_name)
            script_response = fetcher.client.get(script_url)
            script_response.raise_for_status()
            script_text = script_response.text
            (CAPTURE_DIR / script_name).write_text(script_text, encoding="utf-8")
            scripts[script_name] = {
                "url": script_url,
                "status": script_response.status_code,
                "bytes": len(script_response.content),
                "relevant_literals": _unique_strings(script_text),
            }

        fullscreen_url = urljoin(
            str(response.url),
            "/on/demandware.store/Sites-ChromeHearts-Site/en_US/"
            "Product-FullScreenImage?pid=222575AEGXXX059",
        )
        fullscreen_response = fetcher.client.get(
            fullscreen_url,
            headers={"Accept": "application/json, text/html;q=0.9"},
        )
        fullscreen_json = None
        if "json" in fullscreen_response.headers.get("content-type", "").casefold():
            fullscreen_json = fullscreen_response.json()
            (CAPTURE_DIR / "product-fullscreen-image.json").write_text(
                json.dumps(fullscreen_json, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        variation_url = urljoin(
            str(response.url),
            "/on/demandware.store/Sites-ChromeHearts-Site/en_US/"
            "Product-Variation?pid=222575AEGXXX059&quantity=1",
        )
        variation_response = fetcher.client.get(
            variation_url,
            headers={"Accept": "application/json, text/html;q=0.9"},
        )
        variation_json = None
        if "json" in variation_response.headers.get("content-type", "").casefold():
            variation_json = variation_response.json()
            (CAPTURE_DIR / "product-variation-quantity-1.json").write_text(
                json.dumps(variation_json, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        image_urls = []
        if root:
            for image in root.select("img"):
                value = image.get("data-large-img") or image.get("src")
                if value and value not in image_urls:
                    image_urls.append(value)

        product_text = root.get_text(" ", strip=True) if root else ""
        metadata_attrs = dict(metadata.attrs) if metadata else {}
        json_ld_offer_availability = None
        for json_ld in soup.select('script[type="application/ld+json"]'):
            try:
                ld_value = json.loads(json_ld.get_text(strip=True))
            except (TypeError, ValueError):
                continue
            ld_values = ld_value if isinstance(ld_value, list) else [ld_value]
            for candidate in ld_values:
                if isinstance(candidate, dict) and candidate.get("offers"):
                    offers = candidate.get("offers")
                    offers = offers[0] if isinstance(offers, list) and offers else offers
                    if isinstance(offers, dict):
                        json_ld_offer_availability = offers.get("availability")
                    break
            if json_ld_offer_availability:
                break
        variation_product = (variation_json or {}).get("product", {})
        fullscreen_product = (fullscreen_json or {}).get("product", {})
        fullscreen_availability = fullscreen_product.get("availability") or {}
        variation_availability = variation_product.get("availability") or {}
        variation_messages = ", ".join(str(value) for value in variation_availability.get("messages", [])) or "(없음)"
        variation_available = variation_product.get("available")
        html_endpoint_strings = [
            value
            for value in _unique_strings(html)
            if "/on/demandware.store/" in value
            or value in {"Product-Show", "Cart-AddProduct"}
        ]
        analysis = {
            "captured_at_kst": datetime.now().astimezone().isoformat(),
            "request": {
                "url": TARGET_URL,
                "final_url": str(response.url),
                "status": response.status_code,
                "content_type": response.headers.get("content-type"),
                "bytes": len(response.content),
                "locale_cookies": HttpMenuFetcher.US_COOKIES,
            },
            "page": {
                "title": soup.title.get_text(" ", strip=True) if soup.title else "",
                "detail_root_count": len(soup.select(".product-detail[data-pid]")),
                "product_ids": [node.get("data-pid") for node in soup.select(".product-detail[data-pid]")],
                "metadata": metadata_attrs,
                "images": image_urls,
                "schema_org_offer_availability": json_ld_offer_availability,
                "visible_product_text": product_text,
                "parser_details": details,
            },
            "read_only_api": {
                "product_fullscreen_image": {
                    "method": "GET",
                    "url": fullscreen_url,
                    "status": fullscreen_response.status_code,
                    "content_type": fullscreen_response.headers.get("content-type"),
                    "bytes": len(fullscreen_response.content),
                    "product_keys": sorted((fullscreen_json or {}).get("product", {}).keys()) if fullscreen_json else [],
                    "availability": (fullscreen_json or {}).get("product", {}).get("availability") if fullscreen_json else None,
                    "variation_attributes": (fullscreen_json or {}).get("product", {}).get("variationAttributes") if fullscreen_json else None,
                    "options": (fullscreen_json or {}).get("product", {}).get("options") if fullscreen_json else None,
                    "ready_to_order": (fullscreen_json or {}).get("product", {}).get("readyToOrder") if fullscreen_json else None,
                    "available": (fullscreen_json or {}).get("product", {}).get("available") if fullscreen_json else None,
                    "online": (fullscreen_json or {}).get("product", {}).get("online") if fullscreen_json else None,
                    "min_order_quantity": (fullscreen_json or {}).get("product", {}).get("minOrderQuantity") if fullscreen_json else None,
                    "max_order_quantity": (fullscreen_json or {}).get("product", {}).get("maxOrderQuantity") if fullscreen_json else None,
                    "selected_quantity": (fullscreen_json or {}).get("product", {}).get("selectedQuantity") if fullscreen_json else None,
                },
                "product_variation_quantity_1": {
                    "method": "GET",
                    "url": variation_url,
                    "status": variation_response.status_code,
                    "content_type": variation_response.headers.get("content-type"),
                    "bytes": len(variation_response.content),
                    "availability": (variation_json or {}).get("product", {}).get("availability") if variation_json else None,
                    "available": (variation_json or {}).get("product", {}).get("available") if variation_json else None,
                    "ready_to_order": (variation_json or {}).get("product", {}).get("readyToOrder") if variation_json else None,
                    "online": (variation_json or {}).get("product", {}).get("online") if variation_json else None,
                    "min_order_quantity": (variation_json or {}).get("product", {}).get("minOrderQuantity") if variation_json else None,
                    "max_order_quantity": (variation_json or {}).get("product", {}).get("maxOrderQuantity") if variation_json else None,
                    "selected_quantity": (variation_json or {}).get("product", {}).get("selectedQuantity") if variation_json else None,
                },
                "static_html_references": html_endpoint_strings,
                "product_detail_js": scripts.get("productDetail.js", {}),
                "main_js": scripts.get("main.js", {}),
                "cart_add_product": {
                    "method": "POST (inferred from productDetail.js)",
                    "url": urljoin(str(response.url), "/on/demandware.store/Sites-ChromeHearts-Site/en_US/Cart-AddProduct"),
                    "called_during_capture": False,
                    "reason": "state-changing endpoint; intentionally not invoked",
                },
            },
        }
        (CAPTURE_DIR / "analysis.json").write_text(
            json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        markdown = f"""# Chrome Hearts 상품 페이지 캡처 — MATH PLUS SCARF

## 캡처 정보

- URL: `{TARGET_URL}`
- 최종 URL: `{response.url}`
- HTTP: `{response.status_code} {response.headers.get('content-type', '')}`
- HTML 크기: `{len(response.content):,}` bytes
- 국가 쿠키: `esw.location=US`, `esw.currency=USD`, `esw.InternationalUser=false`
- 원본 HTML: [`page.html`](./page.html)
- 구조화 분석: [`analysis.json`](./analysis.json)

## 확인된 상품 구조

- 페이지 유형: 상세 페이지
- `.product-detail[data-pid]`: `{len(soup.select('.product-detail[data-pid]'))}`개
- Master/Product ID: `222575AEGXXX059`
- 상품명: `MATH PLUS SCARF`
- 가격: `$375.00 USD`
- 색상 코드: `AEG` (표시 텍스트는 `BLACK / WHITE TWILL`)
- `available={json.dumps(fullscreen_product.get('available'))}`, `readyToOrder={json.dumps(fullscreen_product.get('readyToOrder'))}`
- JSON-LD `offers.availability`: `{json_ld_offer_availability}`
- 색상/사이즈 variation: 이 상품 응답에는 없음 (`variationAttributes=null`, `options=[]`)
- 대표 이미지: 실제 상품 이미지 3개가 HTML carousel에 존재

상품 상세 텍스트에는 `100% SILK`, `20in X 20in`, `MADE IN FRANCE`, `No returns or exchanges`가 포함됩니다.

## 확인된 API 및 동작

### Product-FullScreenImage (읽기 전용)

`GET /on/demandware.store/Sites-ChromeHearts-Site/en_US/Product-FullScreenImage?pid=222575AEGXXX059`

- HTTP `{fullscreen_response.status_code}`, JSON 응답
- 상품명·가격·이미지·재고 플래그·수량 URL을 반환
- `readyToOrder={json.dumps(fullscreen_product.get('readyToOrder'))}`, `available={json.dumps(fullscreen_product.get('available'))}`
- `variationAttributes`는 `null`, `options`는 빈 배열
- 전체 응답은 [`product-fullscreen-image.json`](./product-fullscreen-image.json)에 저장

### Product-Variation

초기 상세 HTML에는 Product-Variation URL이 없었습니다. 브라우저의 호출 여부는 별도로 측정하지 않았습니다. 수량 선택용 JSON에는 다음 읽기 전용 URL 패턴이 노출됩니다.

`GET /on/demandware.store/Sites-ChromeHearts-Site/en_US/Product-Variation?pid=222575AEGXXX059&quantity=<n>`

### 재고·주문 가능 상태

Product-FullScreenImage 응답에서 다음 상태를 확인했습니다.

- `availability.messages`: `{json.dumps(fullscreen_availability.get('messages'), ensure_ascii=False)}`
- `availability.inStockDate`: `{json.dumps(fullscreen_availability.get('inStockDate'))}`
- `available`: `{json.dumps(fullscreen_product.get('available'))}`
- `readyToOrder`: `{json.dumps(fullscreen_product.get('readyToOrder'))}`
- `online`: `{json.dumps(fullscreen_product.get('online'))}`
- `minOrderQuantity`: `{json.dumps(fullscreen_product.get('minOrderQuantity'))}`
- `maxOrderQuantity`: `{json.dumps(fullscreen_product.get('maxOrderQuantity'))}`
- `selectedQuantity`: `{json.dumps(fullscreen_product.get('selectedQuantity'))}`

이 응답에는 재고 상태와 주문 가능 플래그는 있지만, 실제 남은 재고 수량(예: 3개)을 나타내는 숫자 필드는 없습니다. 옵션이 없는 단일 상품이므로 색상·사이즈별 재고도 별도로 반환되지 않았습니다.

HTML의 표준 상품 데이터도 상태값만 제공합니다. 단, 숫자 필드가 없다고 수량 조회가 불가능한 것은 아닙니다. 2026-11-09 추가 조사에서 다른 판매 중 상품의 Product-Variation 수량 검증 경계로 사이즈별 구매 가능 수량을 산출했습니다. 방법과 실제 검증은 [추가 분석](../../stock-quantity-findings.md)을 참조하십시오.

추가로 동일 상품의 수량 검증 API도 읽기 전용으로 확인했습니다.

`GET /on/demandware.store/Sites-ChromeHearts-Site/en_US/Product-Variation?pid=222575AEGXXX059&quantity=1`

이번 캡처의 수량 검증 응답은 `availability.messages=["{variation_messages}"]`, `available={variation_available}`였습니다. 이 값은 상품·세션·시점에 따라 달라질 수 있으므로 `In Stock`만으로 전체 재고나 실제 담기 가능을 확정하면 안 됩니다. 장바구니 직전 Product-Variation 또는 실제 Cart-AddProduct 결과로 재검증해야 합니다. 원본 응답은 [`product-variation-quantity-1.json`](./product-variation-quantity-1.json)에 저장했습니다.

### Cart-AddProduct (상태 변경)

`POST /on/demandware.store/Sites-ChromeHearts-Site/en_US/Cart-AddProduct`

- HTML의 `input.add-to-cart-url`과 `button.add-to-cart[data-pid]`로 확인
- `productDetail.js`가 POST로 호출하는 구조
- 이번 캡처에서는 장바구니를 변경하지 않기 위해 호출하지 않음

### 기타 정적 참조

HTML에는 ESW 국가 처리(`EShopWorld-GetEswLandingPage`)와 분석용(`__Analytics-Start`) 참조가 있습니다. 이들은 상품 옵션 조회 API가 아니며 이번 캡처에서 상태 변경 요청을 수행하지 않았습니다.

## 구현 시 주의점

1. 이 상품은 사이즈/색상 선택 UI가 없습니다. Telegram 흐름에서는 `222575AEGXXX059`의 현재 구매 가능 상태를 재검증해야 하며, 옵션이 없다는 이유로 구매 가능하다고 판단하지 않습니다.
2. `selected`, `url`, `selectable` 같은 옵션 객체 속성을 버튼명으로 사용하면 안 됩니다. 이 페이지에는 variation 객체 자체가 없습니다.
3. 장바구니 요청은 실제 세션을 사용하는 상태 변경 요청이므로 테스트 시 별도 명시가 없으면 실행하지 않습니다.
4. 원본 JS 캡처는 [`productDetail.js`](./productDetail.js), [`main.js`](./main.js)에 저장했습니다.

## 재현 범위

이번 결과는 `{response.status_code}` 응답의 시점 캡처입니다. 서버 마크업과 상품 재고는 변경될 수 있으며, 캡처 시점의 미국 국가 쿠키를 사용한 읽기 전용 결과입니다.
"""
        (CAPTURE_DIR / "README.md").write_text(markdown, encoding="utf-8")
        print(f"saved: {CAPTURE_DIR}")
        print(f"html_bytes={len(response.content)} api_status={fullscreen_response.status_code} products={len(details)}")
    finally:
        fetcher.close()


if __name__ == "__main__":
    main()
