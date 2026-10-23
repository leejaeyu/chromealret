from __future__ import annotations

from django.conf import settings
from django.db import models


class UserProfile(models.Model):
    class ApprovalStatus(models.TextChoices):
        PENDING = "PENDING", "승인 대기"
        APPROVED = "APPROVED", "승인"
        REJECTED = "REJECTED", "거절"
        SUSPENDED = "SUSPENDED", "정지"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    approval_status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.APPROVED)
    notifications_enabled = models.BooleanField(default=True)
    rejection_reason = models.TextField(blank=True, default="")
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.user.username} ({self.approval_status})"


class TelegramConnection(models.Model):
    class Status(models.TextChoices):
        NOT_CONFIGURED = "NOT_CONFIGURED", "미설정"
        TOKEN_VERIFIED = "TOKEN_VERIFIED", "토큰 확인"
        WAITING_FOR_START = "WAITING_FOR_START", "Start 대기"
        CONNECTED = "CONNECTED", "연결됨"
        ERROR = "ERROR", "오류"
        DISCONNECTED = "DISCONNECTED", "연결 해제"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="telegram_connection")
    encrypted_bot_token = models.TextField(blank=True, default="")
    token_fingerprint = models.CharField(max_length=64, unique=True, null=True, blank=True)
    bot_id = models.BigIntegerField(null=True, blank=True)
    bot_username = models.CharField(max_length=255, blank=True, default="")
    bot_name = models.CharField(max_length=255, blank=True, default="")
    telegram_user_id = models.BigIntegerField(null=True, blank=True)
    chat_id = models.CharField(max_length=128, blank=True, default="")
    connection_status = models.CharField(max_length=24, choices=Status.choices, default=Status.NOT_CONFIGURED)
    verification_code_hash = models.CharField(max_length=64, blank=True, default="")
    verification_expires_at = models.DateTimeField(null=True, blank=True)
    verification_used_at = models.DateTimeField(null=True, blank=True)
    connected_at = models.DateTimeField(null=True, blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    last_send_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.user.username} / @{self.bot_username or '未확인'}"


class NotificationDelivery(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "대기"
        SENT = "SENT", "성공"
        FAILED = "FAILED", "실패"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notification_deliveries")
    connection = models.ForeignKey(TelegramConnection, on_delete=models.SET_NULL, null=True, blank=True, related_name="deliveries")
    event_key = models.CharField(max_length=128)
    event_type = models.CharField(max_length=64)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "event_key"], name="unique_user_event_delivery"),
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.user.username} / {self.event_type} / {self.status}"


class MonitorSetting(models.Model):
    key = models.CharField(max_length=128, unique=True)
    value = models.TextField(blank=True, default="")
    description = models.CharField(max_length=255, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.key
