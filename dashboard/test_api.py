from django.contrib.auth import get_user_model
import time
from unittest.mock import patch

from django.test import TestCase

from .crypto import decrypt_token, encrypt_token
from .models import TelegramConnection, UserProfile
from .telegram_service import check_connection, issue_verification


class AccountFlowTests(TestCase):
    def test_registration_is_approved_and_login_is_allowed(self):
        response = self.client.post("/api/auth/register/", data={"username": "member01", "email": "m@example.com", "password": "password123", "password_confirm": "password123"}, content_type="application/json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["approval_status"], UserProfile.ApprovalStatus.APPROVED)
        response = self.client.post("/api/auth/login/", data={"username": "member01", "password": "password123"}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["user"]["approval_status"], UserProfile.ApprovalStatus.APPROVED)

    def test_superuser_can_login_and_profile_is_approved(self):
        user = get_user_model().objects.create_superuser("root", "root@example.com", "password123")
        response = self.client.post("/api/auth/login/", data={"username": "root", "password": "password123"}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["user"]["approval_status"], UserProfile.ApprovalStatus.APPROVED)


class TelegramSecretTests(TestCase):
    def test_token_is_encrypted_at_rest(self):
        encrypted = encrypt_token("123456:example-token")
        self.assertNotIn("example-token", encrypted)
        self.assertEqual(decrypt_token(encrypted), "123456:example-token")

    @patch("dashboard.telegram_service.TelegramNotifier.send_connected")
    @patch("dashboard.telegram_service._api")
    def test_plain_start_message_is_accepted_during_confirmation(self, api_mock, send_connected_mock):
        user = get_user_model().objects.create_user("telegram_member", password="password123")
        UserProfile.objects.filter(user=user).update(approval_status=UserProfile.ApprovalStatus.APPROVED)
        connection = TelegramConnection.objects.create(
            user=user,
            encrypted_bot_token=encrypt_token("123456:example-token"),
            token_fingerprint="a" * 64,
            bot_username="example_bot",
            connection_status=TelegramConnection.Status.TOKEN_VERIFIED,
        )
        issue_verification(user)
        api_mock.return_value = [{"update_id": 10, "message": {"text": "/start", "date": int(time.time()), "chat": {"id": 12345, "type": "private"}, "from": {"id": 12345}}}]
        result = check_connection(user)
        self.assertTrue(result["connected"])
        connection.refresh_from_db()
        self.assertEqual(connection.connection_status, TelegramConnection.Status.CONNECTED)
        self.assertEqual(connection.chat_id, "12345")
        send_connected_mock.assert_called_once()
