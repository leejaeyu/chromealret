from django.contrib import admin

from .models import CartRequest, ChromeHeartsAccount, MonitorSetting, NotificationDelivery, TelegramConnection, UserProfile


@admin.action(description="선택한 회원 승인")
def approve_users(modeladmin, request, queryset):
    queryset.update(approval_status=UserProfile.ApprovalStatus.APPROVED)


@admin.action(description="선택한 회원 거절")
def reject_users(modeladmin, request, queryset):
    queryset.update(approval_status=UserProfile.ApprovalStatus.REJECTED)


@admin.action(description="선택한 회원 정지")
def suspend_users(modeladmin, request, queryset):
    queryset.update(approval_status=UserProfile.ApprovalStatus.SUSPENDED)


@admin.action(description="선택한 회원 승인으로 변경")
def unsuspend_users(modeladmin, request, queryset):
    queryset.update(approval_status=UserProfile.ApprovalStatus.APPROVED)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "approval_status", "notifications_enabled", "created_at", "updated_at")
    list_filter = ("approval_status", "notifications_enabled")
    search_fields = ("user__username", "user__email")
    actions = (approve_users, reject_users, suspend_users, unsuspend_users)


@admin.register(TelegramConnection)
class TelegramConnectionAdmin(admin.ModelAdmin):
    list_display = ("user", "bot_username", "connection_status", "chat_id", "last_verified_at", "last_send_at")
    list_filter = ("connection_status",)
    search_fields = ("user__username", "bot_username", "chat_id")
    exclude = ("encrypted_bot_token", "verification_code_hash")


@admin.register(ChromeHeartsAccount)
class ChromeHeartsAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "account_status", "last_login_at", "last_checked_at", "updated_at")
    list_filter = ("account_status",)
    search_fields = ("user__username", "user__email", "email_fingerprint")
    exclude = ("encrypted_email", "encrypted_password", "encrypted_cookies")


@admin.register(CartRequest)
class CartRequestAdmin(admin.ModelAdmin):
    list_display = ("user", "product_name", "status", "selected_color", "selected_size", "created_at", "completed_at")
    list_filter = ("status",)
    search_fields = ("user__username", "product_name", "product_id", "error")
    readonly_fields = ("callback_nonce", "product_payload", "created_at", "updated_at", "completed_at")


@admin.register(NotificationDelivery)
class NotificationDeliveryAdmin(admin.ModelAdmin):
    list_display = ("user", "event_type", "status", "attempts", "sent_at", "created_at")
    list_filter = ("status", "event_type")
    search_fields = ("user__username", "event_key", "error")
    readonly_fields = ("payload", "event_key", "created_at", "updated_at")


@admin.register(MonitorSetting)
class MonitorSettingAdmin(admin.ModelAdmin):
    list_display = ("key", "value", "description", "updated_at")
    search_fields = ("key", "value")
