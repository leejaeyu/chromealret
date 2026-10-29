from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
from datetime import timedelta

import httpx
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.utils import timezone

from app.services.notifier import TelegramNotifier

from .crypto import decrypt_token, encrypt_token, fingerprint
from .models import CartRequest, NotificationDelivery, TelegramConnection, UserProfile

logger = logging.getLogger(__name__)
_token_locks: dict[str, threading.Lock] = {}
_token_locks_guard = threading.Lock()


def _lock_for(fp: str) -> threading.Lock:
    with _token_locks_guard:
        return _token_locks.setdefault(fp, threading.Lock())


def _api(token: str, method: str, payload: dict | None = None) -> dict:
    response = httpx.post(f"https://api.telegram.org/bot{token}/{method}", json=payload or {}, timeout=20)
    response.raise_for_status()
    data = response.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("description") or "Telegram API 요청에 실패했습니다.")
    return data.get("result") or {}


def _sync_legacy_admin_connection(user) -> TelegramConnection | None:
    """Migrate the existing global .env Telegram connection into the admin profile."""
    if not user.is_superuser:
        return None
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return None
    connection = TelegramConnection.objects.filter(user=user).first()
    if connection and connection.connection_status == TelegramConnection.Status.DISCONNECTED:
        return connection
    if connection and connection.encrypted_bot_token:
        return connection
    try:
        connection = connection or TelegramConnection(user=user)
        connection.encrypted_bot_token = encrypt_token(token)
        connection.token_fingerprint = fingerprint(token)
        connection.chat_id = chat_id
        connection.connection_status = TelegramConnection.Status.CONNECTED
        connection.bot_name = connection.bot_name or "환경설정 Bot"
        now = timezone.now()
        connection.connected_at = connection.connected_at or now
        connection.last_verified_at = now
        connection.last_error = ""
        connection.save()
    except IntegrityError:
        logger.warning("legacy Telegram token is already assigned to another user")
        return None
    return connection


def status_for(user) -> dict:
    connection = TelegramConnection.objects.filter(user=user).first()
    if not connection or (not connection.encrypted_bot_token and connection.connection_status != TelegramConnection.Status.DISCONNECTED):
        connection = _sync_legacy_admin_connection(user) or connection
    if not connection:
        return {"configured": False, "status": TelegramConnection.Status.NOT_CONFIGURED}
    return {
        "configured": bool(connection.encrypted_bot_token),
        "status": connection.connection_status,
        "bot_username": connection.bot_username,
        "bot_name": connection.bot_name,
        "chat_id": connection.chat_id if connection.connection_status == TelegramConnection.Status.CONNECTED else "",
        "connected_at": connection.connected_at.isoformat() if connection.connected_at else None,
        "last_verified_at": connection.last_verified_at.isoformat() if connection.last_verified_at else None,
        "last_error": connection.last_error,
    }


def verify_token(user, raw_token: str) -> dict:
    token = raw_token.strip()
    if not token or len(token) > 256:
        raise ValueError("Bot Token을 입력해주세요.")
    try:
        bot = _api(token, "getMe")
    except (httpx.HTTPError, ValueError, RuntimeError) as exc:
        raise ValueError(f"Bot Token 확인에 실패했습니다: {exc}") from exc
    fp = fingerprint(token)
    existing = TelegramConnection.objects.filter(token_fingerprint=fp).exclude(user=user).first()
    if existing:
        raise ValueError("이미 다른 회원이 사용 중인 Bot Token입니다.")
    connection, _ = TelegramConnection.objects.get_or_create(user=user)
    connection.encrypted_bot_token = encrypt_token(token)
    connection.token_fingerprint = fp
    connection.bot_id = bot.get("id")
    connection.bot_username = bot.get("username") or ""
    connection.bot_name = bot.get("first_name") or bot.get("name") or ""
    connection.connection_status = TelegramConnection.Status.TOKEN_VERIFIED
    connection.chat_id = ""
    connection.telegram_user_id = None
    connection.verification_code_hash = ""
    connection.verification_expires_at = None
    connection.verification_used_at = None
    connection.connected_at = None
    connection.last_error = ""
    connection.save()
    return status_for(user)


def issue_verification(user) -> dict:
    connection = TelegramConnection.objects.filter(user=user).first()
    if not connection or not connection.encrypted_bot_token:
        raise ValueError("먼저 Bot Token을 확인해주세요.")
    code = secrets.token_urlsafe(24)
    connection.verification_code_hash = hashlib.sha256(code.encode()).hexdigest()
    connection.verification_expires_at = timezone.now() + timedelta(minutes=10)
    connection.verification_used_at = None
    connection.connection_status = TelegramConnection.Status.WAITING_FOR_START
    connection.last_error = ""
    connection.save()
    deep_link = f"https://t.me/{connection.bot_username}?start={code}" if connection.bot_username else ""
    return {"code": code, "deep_link": deep_link, "command": f"/start {code}", "expires_in_seconds": 600}


def check_connection(user) -> dict:
    connection = TelegramConnection.objects.filter(user=user).first()
    if not connection or not connection.encrypted_bot_token:
        raise ValueError("먼저 Bot Token을 확인해주세요.")
    token = decrypt_token(connection.encrypted_bot_token)
    if not token:
        raise ValueError("저장된 Bot Token을 복호화할 수 없습니다. 다시 등록해주세요.")
    if not connection.verification_code_hash or not connection.verification_expires_at:
        raise ValueError("먼저 Start 인증 코드를 발급해주세요.")
    if connection.verification_used_at or connection.verification_expires_at < timezone.now():
        raise ValueError("인증 코드가 만료되었습니다. 새 코드를 발급해주세요.")
    fp = connection.token_fingerprint or fingerprint(token)
    with _lock_for(fp):
        try:
            updates = _api(token, "getUpdates", {"timeout": 0, "allowed_updates": ["message"]})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                raise ValueError("Bot의 다른 장치에서 getUpdates를 사용 중입니다. 잠시 후 다시 시도해주세요.") from exc
            raise ValueError(f"Telegram 업데이트를 확인하지 못했습니다: {exc}") from exc
        except (httpx.HTTPError, RuntimeError) as exc:
            raise ValueError(f"Telegram 업데이트를 확인하지 못했습니다: {exc}") from exc
        matched = None
        plain_start_candidates = []
        # Telegram can enqueue a manual `/start` just before the user opens the
        # confirmation screen. Keep the same short window as the verification
        # code so that this recent message is still usable.
        recent_start_cutoff = timezone.now() - timedelta(minutes=10)
        for update in updates:
            message = (update or {}).get("message") or {}
            text = str(message.get("text") or "").strip()
            if not text.startswith("/start"):
                continue
            parts = text.split(maxsplit=1)
            chat = message.get("chat") or {}
            if chat.get("type") != "private" or chat.get("id") is None:
                continue
            if len(parts) == 1 or parts[1].strip().lower().startswith("@"):
                # Telegram may deliver a manual Start as plain `/start` instead
                # of preserving the deep-link payload. Only accept recent private
                # messages created during this verification window.
                message_date = message.get("date")
                if message_date is not None and message_date >= int(recent_start_cutoff.timestamp()):
                    plain_start_candidates.append((update.get("update_id", 0), message, chat))
                continue
            if hashlib.sha256(parts[1].strip().encode()).hexdigest() != connection.verification_code_hash:
                continue
            matched = (message, chat)
            break
        if matched is None and plain_start_candidates:
            _, message, chat = max(plain_start_candidates, key=lambda item: item[0])
            matched = (message, chat)
            logger.info("telegram verification accepted recent plain /start update candidates=%d", len(plain_start_candidates))
        if matched is None:
            raise ValueError("최근 인증 메시지를 찾지 못했습니다. 인증 링크에서 Start를 누르거나 Bot 채팅에 /start를 보낸 뒤 다시 확인해주세요.")
        message, chat = matched
        now = timezone.now()
        connection.chat_id = str(chat["id"])
        connection.telegram_user_id = (message.get("from") or {}).get("id")
        connection.connection_status = TelegramConnection.Status.CONNECTED
        connection.verification_used_at = now
        connection.connected_at = connection.connected_at or now
        connection.last_verified_at = now
        connection.last_error = ""
        connection.save()
        test_sent = True
        try:
            TelegramNotifier(token, connection.chat_id).send_connected()
        except Exception as exc:  # connection is valid even if confirmation delivery fails
            test_sent = False
            connection.last_error = str(exc)
            connection.save(update_fields=["last_error", "updated_at"])
        return {"connected": True, "test_sent": test_sent, **status_for(user)}


def disconnect(user) -> dict:
    connection = TelegramConnection.objects.filter(user=user).first()
    if connection:
        connection.encrypted_bot_token = ""
        connection.token_fingerprint = None
        connection.chat_id = ""
        connection.telegram_user_id = None
        connection.connection_status = TelegramConnection.Status.DISCONNECTED
        connection.verification_code_hash = ""
        connection.verification_expires_at = None
        connection.verification_used_at = None
        connection.save()
    return status_for(user)


def send_user_test(user) -> dict:
    connection = TelegramConnection.objects.filter(user=user, connection_status=TelegramConnection.Status.CONNECTED).first()
    if not connection:
        raise ValueError("연결된 Telegram Bot이 없습니다.")
    token = decrypt_token(connection.encrypted_bot_token)
    if not token or not connection.chat_id:
        raise ValueError("Telegram 연결 정보가 올바르지 않습니다.")
    TelegramNotifier(token, connection.chat_id).send_test()
    connection.last_send_at = timezone.now()
    connection.last_error = ""
    connection.save(update_fields=["last_send_at", "last_error", "updated_at"])
    return {"ok": True, "message": "Telegram 테스트 메시지를 보냈습니다."}


def _event_key(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cart_product(payload: dict) -> dict | None:
    event_type = payload.get("event_type")
    # NEW_PRODUCT_PATH is a navigation-path event for an already observed
    # product. It still gets the existing first alert, but must not create a
    # second cart-offer message for the same Master Product ID.
    if event_type not in {"NEW_PRODUCT", "RESTOCKED"}:
        return None
    data = payload.get("new") or {}
    product = data.get("product")
    if not isinstance(product, dict):
        return None
    if not product.get("url") or not product.get("name") or not product.get("available"):
        return None
    # Page-scan context (direct detail vs product list) lives on the event
    # payload, while the validated product fields live under ``product``.
    # Carry the context into CartRequest so the second Telegram message can
    # describe the same discovery path as the first alert.
    product = dict(product)
    for key in ("page_kind", "list_index", "list_count"):
        if data.get(key) is not None:
            product.setdefault(key, data[key])
    return product


def _cart_products(payload: dict) -> list[dict]:
    if payload.get("event_type") != "NEW_PRODUCT_BATCH":
        return []
    data = payload.get("new") or {}
    products = []
    for raw_product in data.get("products") or []:
        if not isinstance(raw_product, dict):
            continue
        if not raw_product.get("url") or not raw_product.get("name") or not raw_product.get("available"):
            continue
        product = dict(raw_product)
        for key in ("page_kind", "list_index", "list_count"):
            if data.get(key) is not None:
                product.setdefault(key, data[key])
        products.append(product)
    return products


def fanout_event(payload: dict, test: bool = False) -> int:
    for admin_user in get_user_model().objects.filter(is_superuser=True):
        _sync_legacy_admin_connection(admin_user)
    recipients = 0
    key = _event_key(payload)
    profiles = UserProfile.objects.filter(approval_status=UserProfile.ApprovalStatus.APPROVED, notifications_enabled=True).select_related("user")
    for profile in profiles:
        connection = TelegramConnection.objects.filter(user=profile.user, connection_status=TelegramConnection.Status.CONNECTED).first()
        if not connection:
            continue
        recipients += 1
        delivery, _ = NotificationDelivery.objects.get_or_create(
            user=profile.user, event_key=key,
            defaults={"connection": connection, "event_type": payload.get("event_type", "NEW_MENU"), "payload": payload},
        )
        if delivery.status == NotificationDelivery.Status.SENT:
            continue
        delivery.connection = connection
        delivery.attempts += 1
        try:
            token = decrypt_token(connection.encrypted_bot_token)
            notifier = TelegramNotifier(token, connection.chat_id)
            product = _cart_product(payload)
            products = _cart_products(payload)
            if products and not test:
                requests = []
                list_url = (payload.get("new") or {}).get("page_url") or data_url(payload)
                for index, product in enumerate(products, 1):
                    product_id = product.get("master_product_id") or product.get("product_id", "")
                    product_key = hashlib.sha256(f"{key}|{product_id or index}".encode()).hexdigest()
                    request, created = CartRequest.objects.get_or_create(
                        user=profile.user,
                        event_key=product_key,
                        defaults={
                            "connection": connection,
                            "product_url": product.get("url") or list_url,
                            "product_id": product_id,
                            "product_name": product.get("name", ""),
                            "price": str(product.get("price", "")),
                            "image_url": product.get("image_url", ""),
                            "product_payload": product,
                        },
                    )
                    if created:
                        requests.append((product, str(request.callback_nonce)))
                if requests:
                    notifier.send_product_list_offer(
                        [product for product, _ in requests],
                        [request_id for _, request_id in requests],
                        list_url=list_url,
                        test=test,
                    )
            else:
                # A list is delivered as one table message below.  Direct
                # detail pages and non-product events keep the original first
                # alert, followed by the single-product offer when applicable.
                notifier.send_event(payload, test=test)
            if product and not products and not test:
                request, created = CartRequest.objects.get_or_create(
                    user=profile.user,
                    event_key=key,
                    defaults={
                        "connection": connection,
                        "product_url": product.get("url") or data_url(payload),
                        "product_id": product.get("product_id", ""),
                        "product_name": product.get("name", ""),
                        "price": str(product.get("price", "")),
                        "image_url": product.get("image_url", ""),
                        "product_payload": product,
                    },
                )
                if created:
                    notifier.send_product_offer(product, str(request.callback_nonce))
            delivery.status = NotificationDelivery.Status.SENT
            delivery.sent_at = timezone.now()
            delivery.error = ""
            connection.last_send_at = timezone.now()
            connection.last_error = ""
            connection.save(update_fields=["last_send_at", "last_error", "updated_at"])
        except Exception as exc:
            delivery.status = NotificationDelivery.Status.FAILED
            delivery.error = str(exc)
            connection.last_error = str(exc)
            connection.save(update_fields=["last_error", "updated_at"])
        delivery.save()
    return recipients


def data_url(payload: dict) -> str:
    data = payload.get("new") or {}
    return data.get("href") or data.get("url") or "https://www.chromehearts.com/"
