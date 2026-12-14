# Chrome Hearts SHOP Monitor

Chrome Hearts 공식 홈페이지의 서버 렌더링 SHOP 내비게이션을 주기적으로 읽고, 신규 카테고리와 하위 메뉴를 SQLite에 기록한 뒤 Telegram으로 알리는 Python 서비스입니다. 기본 수집 방식은 가벼운 `httpx` 세션이며, 필요한 경우 `FETCH_MODE=browser`로 Playwright를 사용할 수 있습니다.

운영 화면은 Django 세션 인증 API와 Next.js 대시보드를 사용하는 구성을 권장합니다. 기존 FastAPI 화면도 호환성을 위해 유지되어 있습니다. 두 서버를 동시에 실행하면 Telegram polling이 중복될 수 있으므로 하나의 운영 구성을 선택하세요.

## 빠른 시작

1. 로컬에서 환경변수 override가 필요할 때만 `.env.example`을 `.env`로 복사합니다. 기본 운영 설정은 Django DB(`data/django.sqlite3`)에 저장되고, 비밀키는 `data/django_secret.key`에 자동 생성됩니다.
2. 중앙 감시 서버의 Telegram은 로그인 후 Telegram 설정 화면에서 연결합니다. 기존 `TELEGRAM_BOT_TOKEN`과 `TELEGRAM_CHAT_ID`가 있는 경우에만 legacy 호환용으로 읽습니다.
3. 기존 FastAPI 화면은 Windows에서 `./start.ps1`, Linux에서 `bash start.sh`로 실행할 수 있습니다.
4. 로그인 가능한 Django + Next.js 화면은 Windows에서 `./start-django.ps1`를 실행한 뒤 `cd frontend; npm install; npm run dev`를 실행합니다. 브라우저는 `http://localhost:3000`으로 접속합니다. 실행 전 `python manage.py migrate`를 한 번 수행합니다.
5. Django 첫 실행 전에 `python manage.py createsuperuser`로 관리자 계정을 만듭니다. `/admin/`의 User profiles에서 일반 회원을 승인/거절/정지할 수 있습니다.

첫 번째 정상 조회는 기준 스냅샷으로만 저장되며 알림을 보내지 않습니다. 이후 신규 메뉴가 생기면 `NEW_MENU` 이벤트와 outbox가 저장되고, 다음 전달 시도에서 Telegram으로 발송됩니다.

`ENABLE_PAGE_SCAN=1`을 켜면 동일한 HTTP/브라우저 세션으로 메뉴에서 발견한 카테고리와 상품 URL을 읽기 전용으로 추가 분석합니다. `PageParser`는 상품 카드, 내부 링크, `button`/`role=button`, onclick 이동을 안정적인 식별자로 저장하고, `monitored_nodes`, `monitored_edges`, `monitored_elements`에 페이지 그래프와 노출 상태를 기록합니다. 상태는 정상 관측이 두 번 연속 실패할 때 `MISSING`으로 확정되며, 다시 보이면 `*_REAPPEARED` 이벤트와 Telegram 알림을 생성합니다. HTTP/파싱 실패는 `UNKNOWN` 관측으로 기록하고 누락 판정에는 사용하지 않습니다.

주요 설정은 `MISSING_CONFIRMATION_COUNT=2`, `CATEGORY_CHECK_INTERVAL_SECONDS=900`, `DETAIL_CHECK_INTERVAL_SECONDS=3600`입니다. 삭제 이벤트도 Telegram으로 받고 싶을 때만 `NOTIFY_DISAPPEARANCES=1`을 켭니다(기본값은 DB 기록만). Django 화면의 간격 저장은 SHOP 주기와 페이지별 주기를 SQLite 설정에 보존합니다. 상태 변경 이벤트는 Telegram outbox와 분리되어 전송 실패 후에도 유실되지 않습니다.

## 복수 상품 페이지의 재고 감시

Silichrome처럼 한 상세 URL에 구매 영역이 여러 개 있는 경우, 바깥 상품 묶음은
제외하고 각 상품을 별도로 등록합니다. 같은 상품 영역이 중복 렌더링되어도 DB 저장과
발견 이벤트는 중복되지 않습니다. 재고 조회는 해당 구매 영역의 `Product-Variation`
URL에 한정하며, 응답의 `masterProductId`가 다른 상품이면 측정을 중단합니다.
다른 상품의 캐시된 조회 URL도 재사용하지 않습니다.

수량은 읽기 전용 API의 가능/불가능 경계를 확인한 값입니다. 상한 1,000까지 가능하면
`LOWER_BOUND`(1,000 이상)로 기록하며, 정확한 총재고 1,000개라고 단정하지 않습니다.
장바구니 추가·결제 요청은 재고 측정에 사용하지 않습니다.
실제 관측 구조와 회귀 검증은 `tests/test_multi_product_stock.py`에 있습니다.

## 회원별 Telegram 연결 절차

일반 회원은 `/register`에서 가입 신청을 하고 관리자 승인 후 로그인합니다. `/settings/telegram`의 2단계 마법사는 다음 흐름으로 동작합니다.

1. BotFather 토큰을 서버에 보내 `getMe`로 확인합니다. DB에는 Fernet 암호문과 fingerprint만 저장됩니다.
2. `인증 링크 발급`을 누르면 10분 만료의 일회성 코드가 만들어집니다. 회원은 링크를 열어 Bot 채팅에서 Start를 누릅니다.
3. `연결 확인`을 누른 순간에만 해당 Bot의 `getUpdates`를 한 번 호출해 `/start CODE` 또는 인증 시간대의 private `/start`를 찾고 Chat ID를 자동 저장합니다. Chat ID를 직접 입력하지 않습니다.
4. 연결이 완료되면 확인 메시지와 이후 중앙 감시 이벤트를 회원별로 독립 발송합니다. `/notifications`에서 전달 성공/실패 이력을 확인할 수 있습니다.

`LEGACY_TELEGRAM_COMMANDS=0`이 기본값이므로 회원 연결 중에는 장시간 Telegram polling을 실행하지 않습니다. 구형 단일 운영자 명령 봇이 필요할 때만 `1`로 바꾸고 서버를 재시작하세요.

기존 `.env`에 `TELEGRAM_BOT_TOKEN`과 `TELEGRAM_CHAT_ID`가 이미 있으면 서버가 이를 슈퍼어드민의 연결 상태로 자동 마이그레이션합니다. 따라서 admin 계정은 설정 화면에서 다시 Token을 입력하지 않고도 `연결됨` 상태로 표시됩니다.

## Telegram 장바구니 2단계 흐름

상품 상세 페이지에서 실제 상품명·가격·이미지·구매 가능한 옵션을 확인한 경우에만 기존 신규 상품 알림 뒤에 별도의 장바구니 제안 메시지를 보냅니다. `✅ 확인`을 누르면 같은 Telegram 연결의 회원 계정을 조회하고, 여러 색상이 있으면 색상부터, 그 다음 최신 재조회 결과의 사이즈를 표시합니다. 사이즈 버튼을 누르는 순간 다시 옵션과 variation ID를 검증한 뒤 수량 1개로 `Cart-AddProduct`만 호출하며 결제·주문 제출은 수행하지 않습니다. 취소·완료·진행 중 상태를 DB에 기록해 중복 클릭으로 여러 개가 담기지 않도록 합니다.

회원별 Chrome Hearts 계정과 세션은 `/account`에서 등록할 수 있습니다. 이메일은 암호화해 보관하고 Telegram에는 일부만 마스킹해 표시합니다. 자동 장바구니를 사용하려면 유효한 로그인 세션 쿠키를 함께 등록해야 하며, 세션 만료나 추가 인증이 감지되면 작업을 중단하고 실패 사유를 알립니다. 새로 추가된 `ChromeHeartsAccount`, `CartRequest` 모델은 `python manage.py migrate`로 생성됩니다. 운영 서버에서 callback을 처리하는 Telegram cart poller가 연결된 회원 Bot별로 실행됩니다.

## 로컬 시뮬레이션

관리 화면의 테스트 패널은 운영 DB와 분리된 임시 SQLite DB에서 실제 파서, diff 엔진, 저장 로직을 그대로 실행합니다. `pytest -q`로 모든 시나리오를 실행할 수 있습니다. `/api/simulate/new_top` 또는 Telegram `/simulate`도 같은 흐름을 사용합니다. Telegram을 테스트하려면 `.env`에 실제 토큰과 Chat ID를 설정하고 관리 화면의 Telegram 테스트 버튼 또는 `/test`를 사용하세요.

## 운영 명령

`/status`, `/menus`, `/last`, `/check`, `/pause`, `/resume`, `/interval [초]`, `/test`, `/simulate`를 지원합니다. 명령은 `TELEGRAM_ALLOWED_CHAT_ID`와 일치하는 채팅에서만 실행됩니다.

## 배포와 로그

Ubuntu에서는 Docker Engine과 Compose plugin을 설치한 뒤 다음처럼 실행합니다.

```bash
touch .env  # 선택 사항: 환경변수 override가 필요할 때만 사용
# 운영 도메인이 있다면 DJANGO_ALLOWED_HOSTS / DJANGO_CSRF_TRUSTED_ORIGINS를 환경변수로 전달
docker compose build
docker compose up -d
docker compose ps
docker compose logs -f backend
```

기본 compose는 backend `127.0.0.1:8000`, Next.js `127.0.0.1:3000`에만 바인딩합니다. Nginx/Caddy를 앞에 두고 HTTPS로 서비스하는 구성이 안전합니다. 외부 포트를 직접 열 때만 `.env`의 `FRONTEND_BIND=0.0.0.0`을 사용하고, backend는 Docker 네트워크 내부에서만 접근하도록 유지하세요. 데이터베이스는 `data/monitor.db`와 `data/django.sqlite3`, 회전 로그는 `logs/monitor.log`에 유지됩니다.

기본 `FETCH_MODE=http`는 Ubuntu에서 추가 브라우저 패키지 없이 동작합니다. Playwright 브라우저 수집이 필요하면 `FETCH_MODE=browser`와 함께 `INSTALL_PLAYWRIGHT=1 docker compose build backend`를 먼저 실행해야 합니다. 이 옵션은 Chromium과 Linux 시스템 의존성을 이미지에 포함하므로 이미지가 훨씬 커집니다. `ENABLE_PAGE_SCAN=1`만 켜고 `FETCH_MODE=http`를 유지하면 별도 브라우저 설치가 필요하지 않습니다.

Ubuntu 배포 전 확인 사항은 다음과 같습니다.

- `.env`를 이미지에 복사하지 않도록 Docker ignore가 설정되어 있으며, 기본 운영 설정은 DB와 영속 data 볼륨에 보관됩니다.
- frontend의 Windows `node_modules`를 사용하지 않고 Linux 컨테이너 안에서 `npm ci`로 다시 설치합니다.
- backend 마이그레이션은 컨테이너 시작 때 자동 실행되고 healthcheck가 통과한 뒤 frontend가 시작됩니다.
- 운영에서는 `DJANGO_DEBUG=0`, 공개 도메인을 `DJANGO_ALLOWED_HOSTS`와 `DJANGO_CSRF_TRUSTED_ORIGINS`에 설정합니다. Secret Key는 `data/django_secret.key`에 자동 생성되므로 `data` 볼륨을 반드시 백업해야 합니다. HTTPS reverse proxy 뒤에서는 `DJANGO_SESSION_COOKIE_SECURE=1`, `DJANGO_CSRF_COOKIE_SECURE=1`, `DJANGO_SECURE_PROXY=1`을 사용합니다.

로컬에서 확인한 뒤 Git 커밋을 만들고 현재 Ubuntu 서버로 배포하는 표준 절차는 [docs/deployment.md](docs/deployment.md)의 `Standard local-to-server workflow`를 따릅니다. 다음에 “서버에 배포해”라고 요청하면 이 절차로 `/opt/chromeheart`를 갱신하고, 서버의 `.env`, `data/`, `logs/`는 보존합니다.

Next.js 대시보드는 로그인, 현재 SHOP 트리, 상품/버튼 그래프 수, 재등장 횟수, 마지막 성공/다음 확인 시각, 일시정지/재개, 수동 확인, Telegram 테스트, 테스트 시나리오, 변경 이력을 제공합니다. Django API 인증은 세션 기반이며 로그인하지 않은 요청은 401을 반환합니다.
인증된 그래프 원본은 Django `GET /api/graph/`에서 노드·엣지·페이지 요소를 JSON으로 확인할 수 있습니다.

Playwright 브라우저 모드에서는 `aria-expanded=false`, `data-toggle`, `data-tab`으로 식별되는 읽기 전용 공개 컨트롤만 제한적으로 눌러 동적 콘텐츠를 확인합니다. 장바구니·구매·로그인·삭제·제출 등 상태 변경 버튼은 자동으로 누르지 않습니다.

실제 사이트의 DOM 조사 결과는 [docs/site_analysis.md](docs/site_analysis.md), 배포 상세는 [docs/deployment.md](docs/deployment.md)에 기록되어 있습니다.

## 상품 등장 회차와 재고 추적

상품은 최초 발견 후에도 매 검사에서 다시 관측합니다. 같은 회차의 추가 발견 경로는 기록만 하며 신규 알림을 중복 발송하지 않습니다. 모든 발견 경로에서 정상 응답으로 두 번 연속 누락된 뒤에만 상품 소실을 확정합니다. 차단·파싱 실패는 UNKNOWN으로 남기고, 품절은 소실과 구분합니다.

사라진 상품의 상세 주소는 DB에서 복원하여 순환 점검하므로 서버 재시작이나 장기간 경과 후에도 재등장을 감지합니다. 동일 상품 ID가 복귀하면 PRODUCT_REAPPEARED 알림을 한 번 발송하고 다음 등장 번호로 재고 측정을 재개합니다. 이전 회차의 그래프와 이벤트는 유지됩니다.

옵션 없는 상품은 페이지에 명시된 SFCC 경로와 상품 ID를 사용해 읽기 전용 조회를 시도합니다. 서버가 ID·선택 수량·구매 가능 여부를 검증할 수 있는 응답을 제공할 때만 수량을 기록합니다. 미지원·조회 실패는 품절로 처리하지 않으며, 재고 화면에 실패 사유를 표시합니다. 실제 모자 상품이 비공개 상태인 동안에는 해당 상품의 실측 검증이 불가능합니다.
