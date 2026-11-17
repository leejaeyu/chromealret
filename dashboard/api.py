from __future__ import annotations

import json
from functools import wraps

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .runtime import get_runtime
from .models import ChromeHeartsAccount, NotificationDelivery, TelegramConnection, UserProfile
from .crypto import encrypt_token, fingerprint, decrypt_token
from .cart_service import mask_email
from .signals import ensure_profile
from .settings_service import set_runtime_setting
from .telegram_service import check_connection, disconnect, issue_verification, send_user_test, status_for, verify_token


def body(request) -> dict:
    try:
        return json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return {}


def api_auth(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"detail": "로그인이 필요합니다."}, status=401)
        profile = ensure_profile(request.user)
        if not request.user.is_superuser and profile.approval_status != UserProfile.ApprovalStatus.APPROVED:
            return JsonResponse({"detail": "관리자 승인 후 사용할 수 있습니다.", "approval_status": profile.approval_status}, status=403)
        return view(request, *args, **kwargs)
    return wrapped


def api_approved(view):
    @wraps(view)
    @api_auth
    def wrapped(request, *args, **kwargs):
        profile = ensure_profile(request.user)
        if not request.user.is_superuser and profile.approval_status != UserProfile.ApprovalStatus.APPROVED:
            return JsonResponse({"detail": "관리자 승인 후 사용할 수 있습니다.", "approval_status": profile.approval_status}, status=403)
        return view(request, *args, **kwargs)
    return wrapped


def health(request):
    return JsonResponse({"ok": True, "service": "chromehearts-django"})


@csrf_exempt
@require_http_methods(["POST"])
def login_view(request):
    data = body(request)
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    user = authenticate(request, username=username, password=password)
    if user is None:
        return JsonResponse({"detail": "아이디 또는 비밀번호가 올바르지 않습니다."}, status=400)
    profile = ensure_profile(user)
    if not user.is_superuser and profile.approval_status != UserProfile.ApprovalStatus.APPROVED:
        return JsonResponse({"detail": "관리자 승인 후 로그인할 수 있습니다.", "approval_status": profile.approval_status}, status=403)
    login(request, user)
    return JsonResponse({"ok": True, "user": {"username": user.get_username(), "is_staff": user.is_staff, "approval_status": profile.approval_status}})


@csrf_exempt
@require_http_methods(["POST"])
def register_view(request):
    data = body(request)
    email = str(data.get("email", "")).strip().lower()
    username = str(data.get("username", email)).strip() or email
    password = str(data.get("password", ""))
    password_confirm = str(data.get("password_confirm", data.get("passwordConfirm", "")))
    if "@" not in email or len(email) > 254:
        return JsonResponse({"detail": "올바른 이메일을 입력해주세요."}, status=400)
    if len(password) < 8 or password != password_confirm:
        return JsonResponse({"detail": "비밀번호는 8자 이상이며 확인 값과 같아야 합니다."}, status=400)
    User = get_user_model()
    if User.objects.filter(username=username).exists():
        return JsonResponse({"detail": "이미 사용 중인 아이디입니다."}, status=400)
    try:
        user = User.objects.create_user(username=username, email=email, password=password)
    except IntegrityError:
        return JsonResponse({"detail": "회원가입 정보를 저장하지 못했습니다."}, status=400)
    profile = ensure_profile(user)
    return JsonResponse({"ok": True, "approval_status": profile.approval_status, "message": "회원가입이 완료되었습니다. 바로 로그인할 수 있습니다."}, status=201)


@csrf_exempt
@require_http_methods(["POST"])
def logout_view(request):
    logout(request)
    return JsonResponse({"ok": True})


@require_http_methods(["GET"])
def me_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({"authenticated": False}, status=401)
    profile = ensure_profile(request.user)
    return JsonResponse({"authenticated": True, "user": {"username": request.user.get_username(), "email": request.user.email, "is_staff": request.user.is_staff, "approval_status": profile.approval_status, "notifications_enabled": profile.notifications_enabled}})


@api_auth
def state_view(request):
    runtime = get_runtime()
    return JsonResponse({"status": runtime.repository.status(), "monitoring": runtime.repository.monitoring_summary(), "stock": runtime.repository.stock_summary(), "menus": [item.payload() for item in runtime.repository.latest_items()], "events": runtime.repository.events(30)})


@api_auth
def menus_view(request):
    return JsonResponse({"menus": [item.payload() for item in get_runtime().repository.latest_items()]})


@api_auth
def events_view(request):
    return JsonResponse({"events": get_runtime().repository.events(100)})


@api_auth
def graph_view(request):
    return JsonResponse(get_runtime().repository.graph())


@api_auth
def stock_view(request):
    try:
        hours = int(request.GET.get("hours", "168"))
    except ValueError:
        hours = 168
    repository = get_runtime().repository
    return JsonResponse(repository.stock_history(hours) | {"summary": repository.stock_summary()})


@csrf_exempt
@api_auth
@require_http_methods(["POST"])
def check_view(request):
    return JsonResponse(get_runtime().monitor.check_once(force=True))


@csrf_exempt
@api_auth
@require_http_methods(["POST"])
def pause_view(request):
    get_runtime().repository.set_paused(True)
    return JsonResponse({"ok": True, "paused": True})


@csrf_exempt
@api_auth
@require_http_methods(["POST"])
def resume_view(request):
    get_runtime().repository.set_paused(False)
    return JsonResponse({"ok": True, "paused": False})


@csrf_exempt
@api_auth
@require_http_methods(["POST"])
def interval_view(request):
    data = body(request)
    try:
        seconds = int(data.get("seconds"))
        get_runtime().scheduler.set_interval(seconds)
        get_runtime().repository.set_setting("check_interval_seconds", str(seconds))
        set_runtime_setting("check_interval_seconds", seconds, "SHOP 감시 주기(초)")
        return JsonResponse({"ok": True, "interval_seconds": seconds})
    except (TypeError, ValueError) as exc:
        return JsonResponse({"detail": "간격은 30~86400초 사이여야 합니다."}, status=400)


@csrf_exempt
@api_auth
@require_http_methods(["POST"])
def page_intervals_view(request):
    data = body(request)
    try:
        category = int(data.get("category_seconds"))
        detail = int(data.get("detail_seconds"))
        if not 30 <= category <= 86400 or not 30 <= detail <= 86400:
            raise ValueError
        repo = get_runtime().repository
        runtime = get_runtime()
        repo.set_setting("category_interval_seconds", str(category))
        repo.set_setting("detail_interval_seconds", str(detail))
        set_runtime_setting("category_interval_seconds", category, "카테고리 감시 주기(초)")
        set_runtime_setting("detail_interval_seconds", detail, "상품 상세 감시 주기(초)")
        if runtime.monitor.page_scanner is not None:
            runtime.monitor.page_scanner.category_interval_seconds = category
            runtime.monitor.page_scanner.detail_interval_seconds = detail
        return JsonResponse({"ok": True, "category_interval_seconds": category, "detail_interval_seconds": detail})
    except (TypeError, ValueError):
        return JsonResponse({"detail": "페이지 간격은 각각 30~86400초 사이여야 합니다."}, status=400)


@csrf_exempt
@api_auth
@require_http_methods(["POST"])
def telegram_test_view(request):
    try:
        if TelegramConnection.objects.filter(user=request.user, connection_status=TelegramConnection.Status.CONNECTED).exists():
            return JsonResponse(send_user_test(request.user))
        get_runtime().notifier.send_test()
        return JsonResponse({"ok": True, "message": "[TEST] Telegram 메시지를 보냈습니다."})
    except Exception as exc:
        return JsonResponse({"detail": str(exc)}, status=400)


@api_approved
def telegram_status_view(request):
    return JsonResponse(status_for(request.user))


@csrf_exempt
@api_approved
@require_http_methods(["POST"])
def telegram_verify_token_view(request):
    try:
        result = verify_token(request.user, str(body(request).get("token", "")))
        return JsonResponse({"ok": True, **result})
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)


@csrf_exempt
@api_approved
@require_http_methods(["POST"])
def telegram_issue_code_view(request):
    try:
        return JsonResponse({"ok": True, **issue_verification(request.user)})
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)


@csrf_exempt
@api_approved
@require_http_methods(["POST"])
def telegram_check_connection_view(request):
    try:
        return JsonResponse({"ok": True, **check_connection(request.user)})
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)


@csrf_exempt
@api_approved
@require_http_methods(["POST"])
def telegram_disconnect_view(request):
    return JsonResponse({"ok": True, **disconnect(request.user)})


@csrf_exempt
@api_approved
@require_http_methods(["POST"])
def telegram_user_test_view(request):
    try:
        return JsonResponse(send_user_test(request.user))
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)


@api_approved
def notifications_view(request):
    deliveries = NotificationDelivery.objects.filter(user=request.user).values("event_key", "event_type", "status", "attempts", "error", "sent_at", "created_at")[:100]
    return JsonResponse({"notifications": list(deliveries)})


@api_auth
def account_view(request):
    profile = ensure_profile(request.user)
    account = ChromeHeartsAccount.objects.filter(user=request.user).first()
    chrome = None
    if account:
        chrome = {"connected": account.account_status == ChromeHeartsAccount.Status.CONNECTED, "status": account.account_status, "email": mask_email(decrypt_token(account.encrypted_email))}
    return JsonResponse({"username": request.user.get_username(), "email": request.user.email, "approval_status": profile.approval_status, "notifications_enabled": profile.notifications_enabled, "chrome_hearts": chrome})


@csrf_exempt
@api_approved
@require_http_methods(["GET", "POST", "DELETE"])
def chrome_hearts_account_view(request):
    account = ChromeHeartsAccount.objects.filter(user=request.user).first()
    if request.method == "GET":
        return JsonResponse({"connected": bool(account and account.account_status == ChromeHeartsAccount.Status.CONNECTED), "status": account.account_status if account else "NOT_CONFIGURED", "email": mask_email(decrypt_token(account.encrypted_email)) if account else ""})
    if request.method == "DELETE":
        if account:
            account.delete()
        return JsonResponse({"ok": True})
    data = body(request)
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    cookies = data.get("cookies") or {}
    if "@" not in email or not password:
        return JsonResponse({"detail": "Chrome Hearts 이메일과 비밀번호를 입력해주세요."}, status=400)
    if not isinstance(cookies, dict):
        return JsonResponse({"detail": "세션 쿠키 형식이 올바르지 않습니다."}, status=400)
    account, _ = ChromeHeartsAccount.objects.get_or_create(user=request.user)
    account.encrypted_email = encrypt_token(email)
    account.encrypted_password = encrypt_token(password)
    account.encrypted_cookies = encrypt_token(json.dumps(cookies)) if cookies else ""
    account.email_fingerprint = fingerprint(email)
    account.account_status = ChromeHeartsAccount.Status.CONNECTED if cookies else ChromeHeartsAccount.Status.SESSION_EXPIRED
    account.last_error = "" if cookies else "로그인 세션 쿠키를 등록해야 자동 장바구니를 사용할 수 있습니다."
    account.save()
    return JsonResponse({"ok": True, "connected": bool(cookies), "status": account.account_status, "email": mask_email(email)})


@csrf_exempt
@api_auth
@require_http_methods(["POST"])
def simulate_view(request, scenario: str):
    try:
        return JsonResponse(get_runtime().simulator.run(scenario))
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=404)


@csrf_exempt
@api_auth
@require_http_methods(["POST"])
def simulate_all_view(request):
    results = get_runtime().simulator.run_all()
    return JsonResponse({"success": all(result["success"] for result in results), "results": results})
