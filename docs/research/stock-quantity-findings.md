# Chrome Hearts 사이즈별 재고 수량 조사 — 2026-11-09

## 결론 및 이전 설명 정정

**Chrome Hearts의 실제 판매 중 상품에서 사이즈별 수량 경계를 조회하는 데 성공했다.**
`stock: 119`처럼 숫자가 직접 들어 있는 필드는 발견하지 못했지만,
정확한 색상·사이즈 Variant를 선택한 `Product-Variation` GET 요청에
`quantity=N`을 주면 그 수량의 가용 여부가 달라진다. 참에서 거짓으로
바뀌는 경계를 찾으면 해당 시점의 온라인 구매 가능 수량을 추정할 수 있다.

이전의 “숫자 필드가 없으므로 수량 조회는 불가능”이라는 결론은 철회한다.
기존 조사는 옵션 없는 SCARF의 `quantity=1` 응답에 한정되어 있었으며,
다른 수량이나 사이즈별 Variant의 경계를 검증하지 않았다.

## 직접 검증한 결과

- 상품: [BOXER BRIEF - SHORTS](https://www.chromehearts.com/boxers-leggings/boxer-brief---shorts/158552BLKXXXXXX.html)
- Master ID: `158552BLKXXXXXX`
- 색상: `Black / White`, 코드 `WNB` (다른 색상은 이번 수량 탐색에서 제외)
- 확인 시간: **2026-11-09 15:08:13–15:09:34 KST**
- 국가: US, 통화: USD. 기록된 모든 요청에서 세 가지 US 쿠키를 검증했다.
- 아래 숫자는 실사 창고 수량이나 전 세계 재고가 아니라, 공개 스토어 응답으로 산출한 구매 가능 수량의 경계다.

| 사이즈 | 응답에서 확인한 Variant ID | 산출 수량 | 가능 응답 | 불가 응답 |
| --- | --- | ---: | --- | --- |
| S | `158552BLKSML152` | 119 | `quantity=119`, `available=true` | `quantity=120`, `available=false` |
| M | `158552BLKMED152` | 195 | `quantity=195`, `available=true` | `quantity=196`, `available=false` |
| L | `158552BLKLRG152` | 158 | `quantity=158`, `available=true` | `quantity=159`, `available=false` |
| XL | `158552BLK1XL152` | 113 | `quantity=113`, `available=true` | `quantity=114`, `available=false` |
| XXL | `158552BLK2XL152` | 9 | `quantity=9`, `available=true` | `quantity=10`, `available=false` |

WNB 색상 5개 사이즈의 순차 관측 합계는 **594개**다. 모든 색상을 합친 수량이 아니며,
각 사이즈를 동일한 순간에 조회한 것도 아니다.

각 경계는 `N → N+1 → N+1 → N` 순서로 다시 조회했고 모두
`true → false → false → true`였다. 선택된 색상·사이즈, 반환 Variant ID,
`selectedQuantity`, `readyToOrder`, `online`도 함께 확인했다.
양수 응답은 모두 `availability.messages=["In Stock"]`였고,
경계를 넘으면 수량 부족 안내가 추가됐다.

## 구매 제한과 별개라는 근거

S 사이즈는 `maxOrderQuantity=10`이어도 `quantity=119`에서 `available=true`였다.
같은 Variant의 `quantity=120`에서만 false로 바뀌었다.
M/L/XL은 서로 다른 195/158/113에서 경계가 확인됐다.
따라서 이 실험의 경계를 일률적인 구매 제한 10으로 해석할 근거는 없다.

XXL의 경우 `maxOrderQuantity` 자체가 요청에 따라 9와 10으로 변했다.
이 값이나 `quantities` 배열 끝값을 그대로 재고라고 사용해서는 안 된다.

## 재현 방법

실제 HTML의 `.product-metadata[data-defaultvariant-url]`에서 기본 선택 URL을 얻었다.
그 응답의 `variationAttributes[].values`에서 사이즈 코드와 표시값을 읽고,
관측된 `dwvar_*_size` 파라미터에 해당 코드를 적용했다.
Variant ID를 문자열 조합으로 추측하지 않았다.

S 사이즈 경계 조회 예:

```text
GET https://www.chromehearts.com/on/demandware.store/Sites-ChromeHearts-Site/en_US/Product-Variation?dwvar_158552BLKXXXXXX_colorVal=WNB&dwvar_158552BLKXXXXXX_size=SML&pid=158552BLKXXXXXX&quantity=119
```

`quantity`만 120으로 바꿨을 때 동일한 Variant가 수량 부족으로 응답했다.
캡처 도구는 1과 1000 사이를 이진 탐색하고, 양쪽 경계를 두 번씩 재검증한다.
이번 캡처는 총 82번의 GET 요청, 요청 시작 간격 최소 1초로 수행했다.
로그인, 장바구니 추가, 주문, Telegram 발송, DB 변경은 실행하지 않았다.

```powershell
cd D:\chromeheart
python -m scripts.probe_chromehearts_stock
```

이 도구는 현재 해당 BOXER 상품의 기본 색상(WNB) 연구용이다.
재실행할 때 새로운 시각의 캡처 디렉터리를 만들므로 이전 응답을 덮어쓰지 않는다.
403/429, 비정상 응답, 잘못된 옵션, 수량 보정, 요청 상한 초과는 오류로 중단하며
재고 0으로 변환하지 않는다. 1000개까지 가능하면 `1000 이상`으로 기록한다.

## 외부 공개 자료

1. [CH Monitor 홈페이지](https://thechmonitor.com/)는 상품 링크로 사이즈별 잔여 수량을 조회하는 기능을 안내한다. 내부 수집 방식은 공개되지 않았으므로 이번 방식과 같다고 단정하지 않는다.
2. [같은 MATH PLUS SCARF 기록](https://thechmonitor.com/drops/chrome-hearts-math-plus-scarf/)에는 상품 ID `222575AEGXXX059`, 초기 관측 수량 **400**, 마지막 관측 수량 **0**이 게시되어 있다. 이는 그 서비스가 공개한 과거 관측치이며 우리가 직접 측정한 출시 수량은 아니다.
3. [HOTEL SLIPPERS 기록](https://thechmonitor.com/drops/chrome-hearts-hotel-slippers/)에는 초기 수량 XS 38 / S 91 / M 629 / L 539 / XL 205가 공개되어 있다. 사이트 제거가 반드시 전량 품절을 뜻하지 않는다고 해당 서비스도 설명한다.
4. [Salesforce ProductAvailabilityModel 공식 문서](https://salesforcecommercecloud.github.io/b2c-dev-doc/docs/current/scriptapi/html/api/class_dw_catalog_ProductAvailabilityModel.html)는 수량을 인자로 받는 `isInStock(quantity)`와 `isOrderable(quantity)`를 설명한다. 이번 현상은 수량별 가용 여부를 판단하는 플랫폼 구조와 부합하지만, Chrome Hearts 서버 내부의 호출 구현을 직접 확인한 것은 아니다.
5. [Salesforce Inventory 스키마](https://salesforcecommercecloud.github.io/pwa-kit/types/_internal_.Inventory.html)에는 `ats`, `stockLevel`이 있다. 이것은 플랫폼의 기능을 입증할 뿐 Chrome Hearts가 해당 API를 공개한다는 증거는 아니다. 다른 사이트의 API 키나 비공개 관리 권한을 사용할 필요 없이 이번 storefront GET 경로에서 검증했다.

## 알림 기능에 적용할 때

1. 상품별 색상·사이즈를 모두 실제 응답에서 열거하고, 각 Variant를 별도 키로 추적한다.
2. 기본 알림에서는 `S 119 · M 195 · L 158 · XL 113 · XXL 9`처럼 **조회 시각이 있는 관측 수량**을 표시할 수 있다.
3. 신규 상품 발견 시 초기 값을 측정하고, 후속 조회는 이전 경계 근처부터 탐색해 요청 수를 줄인다. 매 모니터링 주기에 모든 옵션을 처음부터 탐색하는 것은 피한다.
4. 경계 재검증이 흔들리면 값은 미확정으로 처리한다. 인증/차단/삭제/서버 오류/옵션 불일치는 품절과 구별한다.
5. `available`은 주문 가능성이라 예약 판매, 입고 예정, 구매 제한 등에도 영향을 받을 수 있다. 이번 상품에서는 In Stock과 수량 부족 경계를 확인했지만 다른 상품에도 같은 해석이 유효한지는 별도 검증한다.
6. 품절 후 최초 재고량을 역산할 수는 없다. **초기 총량은 출시 시점부터 기록해야 한다.** 모든 색상/사이즈의 고유 Variant를 중복 없이 수집해야 전체 온라인 관측 합계를 낼 수 있다.

이번 작업은 가능 여부 검증과 자료 저장까지 수행했다. 운영 모니터·Telegram 알림 코드는 변경하거나 배포하지 않았다.

## 저장된 증거

원본 캡처는 HTML에 포함될 수 있는 키·세션 값의 공개를 방지하기 위해 Git에서
제외하고 로컬 `docs/research/captures/`에 보관한다. 아래 캡처 링크는 해당
로컬 자료가 있을 때만 열리며, 공개 저장소에는 분석 문서와 재현 스크립트만 포함한다.

- [전체 요청과 결과 요약](captures/stock-boundary/20261109T150812658582+0900/summary.json)
- [S 119개 가능 응답](captures/stock-boundary/20261109T150812658582+0900/015-SML-q119.json)
- [S 120개 불가 응답](captures/stock-boundary/20261109T150812658582+0900/016-SML-q120.json)
- 같은 디렉터리에 HTML 및 모든 사이즈의 원본 JSON 응답을 보관했다.
- [재현 스크립트](../../scripts/probe_chromehearts_stock.py)
- 기존 SCARF 문서에 남아 있던 하드코딩된 `InStock` 설명을 저장된 `OutOfStock` 응답과 맞췄고, 생성 스크립트도 응답값을 사용하도록 수정했다.
