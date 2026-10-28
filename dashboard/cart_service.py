from __future__ import annotations

import json
import logging
import re
import threading
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from django.db import close_old_connections, transaction
from django.utils import timezone

from app.parsers import PageParser
from app.services.notifier import TelegramNotifier

from .crypto import decrypt_token, encrypt_token
from .models import CartRequest, ChromeHeartsAccount, TelegramConnection
from .telegram_service import _api, _lock_for

logger = logging.getLogger(__name__)
_account_locks: dict[int, threading.Lock] = {}
_account_locks_guard = threading.Lock()


def _login_form(html: str, page_url: str) -> tuple[str, dict[str, str]] | None:
    """Return the current store login action and hidden form fields."""
    soup = BeautifulSoup(html or "", "html.parser")
    form = soup.find("form", action=lambda value: value and "Account-Login" in value)
    if not form:
        return None
    fields: dict[str, str] = {}
    for field in form.find_all("input"):
        name = field.get("name")
        if name and field.get("type", "text").casefold() != "submit":
            fields[name] = field.get("value", "")
    action = urljoin(page_url, form.get("action") or "/login")
    return action, fields


def _authentication_challenge(body: str) -> str | None:
    """Detect an explicit challenge, not generic captcha library text."""
    lowered = (body or "").casefold()
    if any(marker in lowered for marker in ("g-recaptcha", "hcaptcha", "cf-turnstile", "data-sitekey")):
        return "추가 인증이 필요한 Chrome Hearts 계정입니다."
    if any(marker in lowered for marker in (
        "verify you are human", "security check", "one-time password",
        "verification code", "additional authentication", "two-factor authentication",
        "two factor authentication",
    )):
        return "추가 인증이 필요한 Chrome Hearts 계정입니다."
    return None


def _variation_id(response: httpx.Response, fallback: str = "") -> str:
    """Extract the selected SKU from Demandware's JSON variation response."""
    try:
        payload = response.json()
    except (TypeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        product = payload.get("product")
        if isinstance(product, dict) and product.get("id"):
            return str(product["id"])
        if payload.get("id"):
            return str(payload["id"])
    return fallback


def _variation_state(response: httpx.Response) -> dict:
    """Return the real PID and purchase flags from Product-Variation JSON."""
    try:
        payload = response.json()
    except (TypeError, ValueError):
        return {}
    product = payload.get("product") if isinstance(payload, dict) else None
    if not isinstance(product, dict):
        return {}
    return {
        "id": str(product.get("id") or ""),
        "available": product.get("available"),
        "ready_to_order": product.get("readyToOrder"),
    }


def _cart_contains_product(html: str, variation_id: str, product_id: str, name: str) -> bool:
    """Confirm that the cart page contains the item just submitted."""
    soup = BeautifulSoup(html or "", "html.parser")
    if soup.select_one(".cart-empty"):
        return False
    body = soup.get_text(" ", strip=True).casefold()
    return any(value and value.casefold() in body for value in (variation_id, product_id, name))


def mask_email(email: str) -> str:
    local, sep, domain = (email or "").partition("@")
    if not sep:
        return "***"
    return f"{local[:2]}***@{domain}"


class ChromeHeartsCartService:
    """Read/revalidate product options and add exactly one item to the cart."""

    def _client(self, account: ChromeHeartsAccount) -> httpx.Client:
        cookies = {}
        if account.encrypted_cookies:
            try:
                cookies = json.loads(decrypt_token(account.encrypted_cookies)) or {}
            except (TypeError, ValueError):
                cookies = {}
        return httpx.Client(timeout=25, follow_redirects=True, cookies=cookies, headers={"User-Agent": "ChromeHeartsMonitor/1.0"})

    def _ensure_session(self, account: ChromeHeartsAccount, client: httpx.Client) -> tuple[bool, str]:
        if account.encrypted_cookies:
            return True, ""
        email = decrypt_token(account.encrypted_email)
        password = decrypt_token(account.encrypted_password)
        if not email or not password:
            return False, "Chrome Hearts 로그인 세션이 없습니다."
        try:
            login_page = client.get("https://www.chromehearts.com/login")
            login_page.raise_for_status()
            form = _login_form(login_page.text, str(login_page.url))
            if not form:
                return False, "Chrome Hearts 로그인 화면을 확인하지 못했습니다."
            action, data = form
            email_field = next((name for name in data if name.endswith("customer_email")), "loginEmail")
            password_field = next((name for name in data if "password" in name.casefold()), "loginPassword")
            data[email_field] = email
            data[password_field] = password
            response = client.post(action, data=data, headers={"Referer": str(login_page.url)})
            response.raise_for_status()
            body = response.text.casefold()
            challenge = _authentication_challenge(body)
            if challenge:
                account.account_status = ChromeHeartsAccount.Status.NEEDS_AUTH
                account.last_error = challenge
                account.save(update_fields=["account_status", "last_error", "updated_at"])
                return False, challenge
            if _login_form(body, str(response.url)):
                return False, "Chrome Hearts 로그인에 실패했습니다."
            if response.status_code >= 400 or any(token in body for token in ("invalid password", "login failed", "로그인 실패")):
                return False, "Chrome Hearts 로그인에 실패했습니다."
            cookies = {cookie.name: cookie.value for cookie in client.cookies.jar}
            if not cookies:
                return False, "Chrome Hearts 로그인 세션을 확인하지 못했습니다."
            account.encrypted_cookies = encrypt_token(json.dumps(cookies))
            account.account_status = ChromeHeartsAccount.Status.CONNECTED
            account.last_login_at = timezone.now()
            account.last_error = ""
            account.save(update_fields=["encrypted_cookies", "account_status", "last_login_at", "last_error", "updated_at"])
            return True, ""
        except httpx.HTTPError:
            return False, "Chrome Hearts 로그인 요청에 실패했습니다."

    def _variation_url(self, request: CartRequest, details: dict, *, color_value: str = "", size_value: str = "") -> str:
        base_id = str(details.get("product_id") or request.product_id or "").strip()
        if not base_id:
            return ""
        query = parse_qs(urlsplit(request.product_url).query)
        color = color_value or (query.get(f"dwvar_{base_id}_colorVal") or [""])[0]
        size = size_value or (query.get(f"dwvar_{base_id}_size") or [""])[0]
        params = {
            f"dwvar_{base_id}_colorVal": color,
            f"dwvar_{base_id}_size": size,
            "pid": base_id,
            "quantity": "1",
        }
        return "https://www.chromehearts.com/on/demandware.store/Sites-ChromeHearts-Site/en_US/Product-Variation?" + urlencode(params)

    def product_options(self, request: CartRequest, *, color_value: str = "", size_value: str = "") -> dict:
        """Refresh the product page; callers must use this at button time."""
        account = ChromeHeartsAccount.objects.filter(user=request.user).first()
        if not account:
            return request.product_payload or {}
        with self._client(account) as client:
            response = client.get(request.product_url)
            response.raise_for_status()
            parser = PageParser()
            details = parser.extract_product_details(response.text, request.product_url)
            variation_url = self._variation_url(request, details, color_value=color_value, size_value=size_value)
            if variation_url:
                variation_response = client.get(variation_url)
                if variation_response.status_code == 200:
                    try:
                        payload = variation_response.json()
                    except (TypeError, ValueError):
                        payload = None
                    if isinstance(payload, dict) and isinstance(payload.get("product"), dict):
                        variation = parser.extract_variation_details(payload, variation_url)
                        if variation:
                            details.update({key: value for key, value in variation.items() if value not in ("", [], {})})
            return details

    def add_to_cart(self, request: CartRequest) -> tuple[bool, str, str]:
        account = ChromeHeartsAccount.objects.filter(user=request.user).first()
        if not account:
            return False, "Chrome Hearts 계정이 연결되지 않았습니다.", ""
        if account.account_status == ChromeHeartsAccount.Status.NEEDS_AUTH:
            return False, "추가 인증이 필요한 계정입니다.", ""
        with _account_locks_guard:
            lock = _account_locks.setdefault(account.user_id, threading.Lock())
        if not lock.acquire(blocking=False):
            return False, "같은 계정에서 다른 장바구니 작업이 진행 중입니다.", ""
        try:
            with self._client(account) as client:
                authenticated, auth_reason = self._ensure_session(account, client)
                if not authenticated:
                    return False, auth_reason, ""
                product_response = client.get(request.product_url)
                if "login" in str(product_response.url).casefold():
                    account.encrypted_cookies = ""
                    account.save(update_fields=["encrypted_cookies", "updated_at"])
                    authenticated, auth_reason = self._ensure_session(account, client)
                    if not authenticated:
                        return False, auth_reason, ""
                    product_response = client.get(request.product_url)
                details = PageParser().extract_product_details(product_response.text, request.product_url)
                colors = details.get("colors") or []
                sizes = details.get("sizes") or []
                color = next((item for item in colors if item.get("value") == request.selected_color_value), None) if request.selected_color_value else (colors[0] if len(colors) == 1 else None)
                size = next((item for item in sizes if item.get("value") == request.selected_size_value), None)
                if colors and not color:
                    return False, "색상 선택을 다시 확인해주세요.", ""
                if sizes and (not size or not size.get("available")):
                    return False, "선택한 사이즈가 품절되었습니다.", ""
                variation_id = ""
                # Demandware exposes the real variation PID in the variation
                # response, not in the human-readable S/M/L value. Resolve it
                # again at click time and only then submit Cart-AddProduct.
                option_url = self._variation_url(
                    request,
                    details,
                    color_value=str(request.selected_color_value or (color or {}).get("value") or ""),
                    size_value=str(request.selected_size_value or (size or {}).get("value") or ""),
                )
                if option_url:
                    variation_response = client.get(option_url)
                    if variation_response.status_code == 200:
                        variation_id = _variation_id(variation_response)
                        variation_state = _variation_state(variation_response)
                        if variation_state.get("available") is False or variation_state.get("ready_to_order") is False:
                            return False, "선택한 옵션이 품절되었거나 구매할 수 없습니다.", str(variation_id or "")
                        if not variation_id:
                            variation = PageParser().extract_product_details(variation_response.text, option_url)
                            variation_id = variation.get("product_id") or ""
                variation_id = variation_id or details.get("product_id") or request.product_id
                if not variation_id:
                    return False, "상품 옵션을 확인하지 못했습니다.", ""
                endpoint = details.get("cart_add_url") or urljoin(request.product_url, "/on/demandware.store/Sites-ChromeHearts-Site/en_US/Cart-AddProduct")
                base_id = details.get("product_id") or request.product_id
                data = {"pid": variation_id, "quantity": "1"}
                if color:
                    data[f"dwvar_{base_id}_colorVal"] = color.get("value")
                if size:
                    data[f"dwvar_{base_id}_size"] = size.get("value")
                response = client.post(endpoint, data=data)
                if response.status_code >= 400 or not response.text:
                    return False, "장바구니 요청이 거부되었습니다.", str(variation_id)
                cart_response = client.get(details.get("cart_url") or "https://www.chromehearts.com/cart")
                cart_response.raise_for_status()
                if _cart_contains_product(cart_response.text, str(variation_id), str(base_id), str(details.get("name") or request.product_name)):
                    return True, "", str(variation_id)
                body = response.text.casefold()
                if any(token in body for token in ("sold out", "out of stock", "purchase limit")):
                    return False, "품절 또는 구매 제한이 확인되었습니다.", str(variation_id)
                return False, "장바구니에서 추가 결과를 확인하지 못했습니다.", str(variation_id)
        except httpx.HTTPError:
            account.account_status = ChromeHeartsAccount.Status.SESSION_EXPIRED
            account.last_error = "Chrome Hearts 세션 확인에 실패했습니다."
            account.last_checked_at = timezone.now()
            account.save(update_fields=["account_status", "last_error", "last_checked_at", "updated_at"])
            return False, "세션이 만료되었거나 Chrome Hearts에 연결할 수 없습니다.", ""
        finally:
            lock.release()


def _option_label(item: dict, kind: str) -> str:
    value = str(item.get("value") or "").strip()
    label = str(item.get("display_value") or item.get("label") or "").strip()
    label = re.sub(r"\bselected\b", "", label, flags=re.IGNORECASE).strip()
    if not label or re.match(r"https?://", label, flags=re.IGNORECASE):
        label = value
    if kind == "size":
        label = {"SML": "S", "MED": "M", "LRG": "L", "1XL": "XL", "2XL": "XXL"}.get(value.upper(), label)
    return label[:32]


def _keyboard(items: list[dict], kind: str, request: CartRequest) -> dict:
    rows = []
    seen = set()
    for item in items:
        if not item.get("available", True):
            continue
        value = str(item.get("value") or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        rows.append({"text": _option_label(item, kind), "callback_data": f"cart:{kind}:{request.callback_nonce}:{quote(value, safe='')}"})
    return {"inline_keyboard": [rows[i:i + 3] for i in range(0, len(rows), 3)] + [[{"text": "❌ 취소", "callback_data": f"cart:cancel:{request.callback_nonce}"}]]}


class TelegramCartInteractionService:
    """Handle callback buttons for every member's own Telegram bot."""

    def _send(self, connection: TelegramConnection, text: str, markup: dict | None = None):
        token = decrypt_token(connection.encrypted_bot_token)
        if token:
            TelegramNotifier(token, connection.chat_id).send_message(text, markup)

    def _answer(self, token: str, query_id: str, text: str = ""):
        try:
            _api(token, "answerCallbackQuery", {"callback_query_id": query_id, "text": text, "show_alert": False})
        except Exception:
            logger.debug("callback acknowledgement failed", exc_info=True)

    def _clear_keyboard(self, token: str, chat_id: str, message_id: str | int | None):
        if not message_id:
            return
        try:
            _api(token, "editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": {"inline_keyboard": []},
            })
        except Exception:
            logger.debug("callback keyboard cleanup failed", exc_info=True)

    def handle_update(self, connection: TelegramConnection, update: dict) -> None:
        query = update.get("callback_query") or {}
        data = str(query.get("data") or "")
        parts = data.split(":")
        if len(parts) < 3 or parts[0] != "cart":
            return
        token = decrypt_token(connection.encrypted_bot_token)
        self._answer(token, str(query.get("id") or ""))
        message = query.get("message") or {}
        from_user = query.get("from") or {}
        chat = message.get("chat") or {}
        if str(chat.get("id")) != str(connection.chat_id) or connection.telegram_user_id != from_user.get("id"):
            return
        request = CartRequest.objects.select_related("user").filter(callback_nonce=parts[2], connection=connection, user=connection.user).first()
        if not request:
            return
        self._clear_keyboard(token, str(chat.get("id")), message.get("message_id"))
        action = parts[1]
        if action == "cancel":
            with transaction.atomic():
                request = CartRequest.objects.select_for_update().get(pk=request.pk)
                if request.status not in {CartRequest.Status.SUCCEEDED, CartRequest.Status.ADDING}:
                    request.status = CartRequest.Status.CANCELLED
                    request.completed_at = timezone.now()
                    request.save(update_fields=["status", "completed_at", "updated_at"])
                    self._send(connection, "❌ 장바구니 추가를 취소했습니다.")
            return
        if action == "confirm":
            self._confirm(connection, request)
            return
        if len(parts) != 4 or action not in {"color", "size"}:
            return
        self._choose(connection, request, action, unquote(parts[3]))

    def _confirm(self, connection, request):
        with transaction.atomic():
            request = CartRequest.objects.select_for_update().get(pk=request.pk)
            if request.status != CartRequest.Status.OFFERED:
                return
            account = ChromeHeartsAccount.objects.filter(user=request.user).first()
            if not account:
                request.status = CartRequest.Status.WAITING_ACCOUNT
                request.save(update_fields=["status", "updated_at"])
                self._send(connection, "Chrome Hearts 계정이 연결되어 있지 않습니다.\n웹 설정에서 계정을 먼저 연결해주세요: /account")
                return
            try:
                details = ChromeHeartsCartService().product_options(request) or request.product_payload or {}
            except Exception:
                details = request.product_payload or {}
            request.product_payload = details
            self._send(connection, f"연결된 Chrome Hearts 계정: {mask_email(decrypt_token(account.encrypted_email))}\n\n이 계정의 장바구니에 상품을 담습니다.")
            colors = details.get("colors") or []
            sizes = details.get("sizes") or []
            if len(colors) > 1:
                request.status = CartRequest.Status.WAITING_COLOR
                request.save(update_fields=["status", "updated_at"])
                self._send(connection, "어떤 색상을 선택하시겠습니까?", _keyboard(colors, "color", request))
            elif sizes:
                request.status = CartRequest.Status.WAITING_SIZE
                request.save(update_fields=["status", "updated_at"])
                self._send(connection, "어떤 사이즈를 선택하시겠습니까?", _keyboard(sizes, "size", request))
            else:
                request.status = CartRequest.Status.FAILED
                request.error = "선택 가능한 옵션이 없습니다."
                request.save(update_fields=["status", "error", "updated_at"])
                self._send(connection, "❌ 선택 가능한 사이즈를 확인하지 못했습니다.")

    def _choose(self, connection, request, action, value):
        with transaction.atomic():
            request = CartRequest.objects.select_for_update().get(pk=request.pk)
            expected = CartRequest.Status.WAITING_COLOR if action == "color" else CartRequest.Status.WAITING_SIZE
            if request.status != expected:
                return
            try:
                refreshed = ChromeHeartsCartService().product_options(
                    request,
                    color_value=str(request.selected_color_value or "") if action == "size" else "",
                )
            except Exception:
                refreshed = request.product_payload
            if refreshed:
                request.product_payload = refreshed
            options = (request.product_payload or {}).get("colors" if action == "color" else "sizes") or []
            available = [item for item in options if item.get("available", True)]
            selected = next((item for item in available if str(item.get("value") or "") == value), None)
            if not selected:
                self._send(connection, "해당 옵션을 확인하지 못했습니다. 다시 시도해주세요.")
                return
            if action == "color":
                request.selected_color = _option_label(selected, "color")
                request.selected_color_value = selected.get("value", "")
                refreshed = ChromeHeartsCartService().product_options(request, color_value=request.selected_color_value) or request.product_payload
                request.product_payload = refreshed
                request.status = CartRequest.Status.WAITING_SIZE
                request.save(update_fields=["selected_color", "selected_color_value", "product_payload", "status", "updated_at"])
                sizes = (request.product_payload or {}).get("sizes") or []
                self._send(connection, "어떤 사이즈를 선택하시겠습니까?", _keyboard(sizes, "size", request))
                return
            request.selected_size = _option_label(selected, "size")
            request.selected_size_value = selected.get("value", "")
            request.status = CartRequest.Status.ADDING
            request.save(update_fields=["selected_size", "selected_size_value", "status", "updated_at"])
        ok, reason, variation_id = ChromeHeartsCartService().add_to_cart(request)
        with transaction.atomic():
            request = CartRequest.objects.select_for_update().get(pk=request.pk)
            request.variation_id = variation_id
            request.status = CartRequest.Status.SUCCEEDED if ok else CartRequest.Status.FAILED
            request.error = reason
            request.completed_at = timezone.now()
            request.save(update_fields=["variation_id", "status", "error", "completed_at", "updated_at"])
        if ok:
            self._send(connection, f"✅ 장바구니 추가 완료\n\n계정: {mask_email(decrypt_token(ChromeHeartsAccount.objects.get(user=request.user).encrypted_email))}\n상품: {request.product_name}\n색상: {request.selected_color or '기본'}\n사이즈: {request.selected_size}\n수량: 1\n\nChrome Hearts 장바구니에서 확인할 수 있습니다.", {"inline_keyboard": [[{"text": "🛒 장바구니 확인하기", "url": "https://www.chromehearts.com/cart"}]]})
        else:
            self._send(connection, f"❌ 장바구니 추가 실패\n\n상품: {request.product_name}\n사이즈: {request.selected_size}\n\n사유: {reason}")


class TelegramCartPoller:
    def __init__(self, interval: float = 2.0):
        self.interval = interval
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.handler = TelegramCartInteractionService()

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._run, name="telegram-cart-poller", daemon=True)
        self.thread.start()

    def shutdown(self):
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=3)

    def _run(self):
        while not self.stop_event.is_set():
            close_old_connections()
            try:
                for connection in TelegramConnection.objects.filter(connection_status=TelegramConnection.Status.CONNECTED).iterator():
                    token = decrypt_token(connection.encrypted_bot_token)
                    if not token:
                        continue
                    try:
                        with _lock_for(connection.token_fingerprint or token):
                            updates = _api(token, "getUpdates", {"offset": connection.update_offset + 1, "timeout": 0, "allowed_updates": ["callback_query"]})
                        for update in updates:
                            connection.update_offset = max(connection.update_offset, int(update.get("update_id", 0)))
                            self.handler.handle_update(connection, update)
                        if updates:
                            connection.save(update_fields=["update_offset", "updated_at"])
                    except Exception:
                        logger.debug("telegram cart polling failed", exc_info=True)
            finally:
                close_old_connections()
            self.stop_event.wait(self.interval)
