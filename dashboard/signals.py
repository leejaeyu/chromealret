from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import UserProfile


@receiver(post_save, sender=get_user_model())
def create_user_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.get_or_create(
            user=instance,
            defaults={"approval_status": UserProfile.ApprovalStatus.APPROVED if instance.is_superuser else UserProfile.ApprovalStatus.PENDING},
        )


def ensure_profile(user):
    profile, _ = UserProfile.objects.get_or_create(
        user=user,
        defaults={"approval_status": UserProfile.ApprovalStatus.APPROVED if user.is_superuser else UserProfile.ApprovalStatus.PENDING},
    )
    if user.is_superuser and profile.approval_status != UserProfile.ApprovalStatus.APPROVED:
        profile.approval_status = UserProfile.ApprovalStatus.APPROVED
        profile.save(update_fields=["approval_status", "updated_at"])
    return profile
