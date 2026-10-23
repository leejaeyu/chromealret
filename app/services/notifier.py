from __future__ import annotations

from datetime import datetime
import logging
from zoneinfo import ZoneInfo
import httpx

logger = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, token: str | None, chat_id: str | None, client: httpx.Client | None = None) -> None:
        self.token, self.chat_id = token, chat_id
        self.client = client or (httpx.Client(timeout=20) if self.configured else None)

    @property
    def configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def send_event(self, payload: dict, test: bool = False) -> None:
        if not self.configured:
            raise RuntimeError("Telegram is not configured (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID required)")
        event_type = payload.get("event_type", "NEW_MENU")
        data = payload.get("new") or {}
        parent = data.get("parent") or data.get("parent_section")
        location = "SHOP > " + (f"{parent} > " if parent else "") + data.get("name", data.get("text", "Unknown"))
        now = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M:%S KST")
        prefix = "[TEST] " if test else ""
        if event_type in {"NEW_PRODUCT", "NEW_PRODUCT_PATH"}:
            title = "🔥" if event_type == "NEW_PRODUCT_PATH" else "🆕"
            message = (f"{title} {prefix}CHROME HEARTS 새로운 상품 발견!\n\n"
                       f"상품명: {data.get('text') or data.get('name', 'Unknown')}\n"
                       f"발견 경로: {location}\n이벤트: {event_type}\n🕒 발견 시간: {now}\n\n"
                       f"상품 URL:\n{data.get('href') or data.get('url') or '링크 없음'}")
        elif event_type in {"NEW_BUTTON", "BUTTON_REAPPEARED"}:
            verb = "재등장" if event_type == "BUTTON_REAPPEARED" else "신규"
            message = (f"🚨 {prefix}CHROME HEARTS 버튼 {verb}!\n\n"
                       f"위치: {location}\n버튼: {data.get('text', 'Unknown')}\n"
                       f"이벤트: {event_type}\n🕒 발견 시간: {now}\n\n"
                       f"원본 페이지:\n{data.get('page_url') or data.get('href') or '링크 없음'}")
        elif event_type == "RESTOCKED":
            message = (f"🟢 {prefix}CHROME HEARTS 상품 재입고!\n\n"
                       f"상품명: {data.get('text') or data.get('name', 'Unknown')}\n"
                       f"상태: 다시 구매 가능\n이벤트: RESTOCKED\n🕒 확인 시간: {now}\n\n"
                       f"상품 URL:\n{data.get('href') or data.get('url') or '링크 없음'}")
        elif event_type in {"PRODUCT_REAPPEARED", "MENU_REAPPEARED", "LINK_REAPPEARED"}:
            message = (f"🔄 {prefix}CHROME HEARTS 재등장!\n\n"
                       f"대상: {data.get('text') or data.get('name', 'Unknown')}\n"
                       f"이벤트: {event_type}\n🕒 확인 시간: {now}\n\n"
                       f"URL:\n{data.get('href') or data.get('url') or '링크 없음'}")
        else:
            message = (f"🚨 {prefix}CHROME HEARTS 신규 SHOP 탭 발견!\n\n"
                       f"📂 신규 카테고리: {data.get('name', 'Unknown')}\n"
                       f"📁 위치: {location}\n🕒 발견 시간: {now}\n\n"
                       f"🔗 해당 카테고리 바로가기\n{data.get('url') or '링크 없음'}")
        assert self.client is not None
        response = self.client.post(f"https://api.telegram.org/bot{self.token}/sendMessage", json={"chat_id": self.chat_id, "text": message, "disable_web_page_preview": True})
        response.raise_for_status()
        if not response.json().get("ok"):
            raise RuntimeError(f"Telegram rejected message: {response.text}")
        logger.info("telegram notification sent chat_id=%s test=%s", self.chat_id, test)

    def send_test(self) -> None:
        self.send_event({"new": {"name": "TEST MESSAGE", "parent": None, "url": "https://www.chromehearts.com/"}}, test=True)

    def send_connected(self) -> None:
        if not self.configured:
            raise RuntimeError("Telegram is not configured")
        message = ("🖤 Chrome Hearts SHOP Monitor에 연결되었습니다.\n\n"
                   "이제 공식 SHOP의 메뉴와 상품 변화를 지켜보다가\n"
                   "새로운 소식이 발견되면 이 채팅으로 알려드릴게요.\n\n"
                   "✅ 연결 완료\n🔔 실시간 알림 준비 완료\n\n"
                   "편안하게 기다려주세요. 좋은 소식을 가장 먼저 전해드리겠습니다.")
        assert self.client is not None
        response = self.client.post(f"https://api.telegram.org/bot{self.token}/sendMessage", json={"chat_id": self.chat_id, "text": message, "disable_web_page_preview": True})
        response.raise_for_status()
        if not response.json().get("ok"):
            raise RuntimeError(f"Telegram rejected message: {response.text}")

    def close(self) -> None:
        if self.client:
            self.client.close()
