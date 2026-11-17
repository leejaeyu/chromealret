from __future__ import annotations

from datetime import datetime
import logging
import json
import os
from zoneinfo import ZoneInfo
import httpx

logger = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, token: str | None, chat_id: str | None, client: httpx.Client | None = None,
                 stock_dashboard_url: str | None = None) -> None:
        self.token, self.chat_id = token, chat_id
        self.client = client or (httpx.Client(timeout=20) if self.configured else None)
        self.stock_dashboard_url = (
            stock_dashboard_url
            if stock_dashboard_url is not None
            else os.getenv("STOCK_DASHBOARD_URL", "")
        ).strip()

    @property
    def configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def send_event(self, payload: dict, test: bool = False) -> None:
        if not self.configured:
            raise RuntimeError("Telegram is not configured (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID required)")
        event_type = payload.get("event_type", "NEW_MENU")
        data = payload.get("new") or payload.get("old") or {}
        parent = data.get("parent") or data.get("parent_section")
        location = "SHOP > " + (f"{parent} > " if parent else "") + data.get("name", data.get("text", "Unknown"))
        now = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M:%S KST")
        prefix = "[TEST] " if test else ""
        if event_type == "NEW_PRODUCT_BATCH":
            products = [product for product in data.get("products", []) if isinstance(product, dict)]
            lines = []
            for index, product in enumerate(products, 1):
                name = " ".join(str(product.get("name") or "Chrome Hearts 상품").split())
                price = product.get("price") or "확인 중"
                lines.append(f"{index:>2}. {name}  |  ${price}")
            list_name = data.get("name") or data.get("text") or "상품 목록"
            message = (f"{prefix}📋 Chrome Hearts 상품 목록 발견\n\n"
                       f"목록: {list_name}\n"
                       f"상품 수: {len(products)}개\n\n"
                       + "\n".join(lines)
                       + "\n\n상품별 장바구니 버튼은 아래에서 선택해주세요.")
        elif event_type in {"STOCK_CHANGED", "VARIANT_RESTOCKED"}:
            options = data.get("options") or {}
            option_text = " / ".join(
                str(value.get("label") or value.get("value") or key)
                for key, value in options.items() if isinstance(value, dict)
            ) or data.get("variant_id", "옵션 미상")
            if data.get("status") == "EXACT":
                quantity_text = f"{data.get('quantity')}개"
            elif data.get("status") == "LOWER_BOUND":
                quantity_text = f"{data.get('lower_bound')}개 이상"
            elif data.get("status") == "OUT_OF_STOCK":
                quantity_text = "0개 (품절)"
            elif data.get("status") == "UNSTABLE":
                quantity_text = "변동 중 — 확정 보류"
            else:
                quantity_text = "확인 실패"
            heading = "🟢 옵션 재입고" if event_type == "VARIANT_RESTOCKED" else "📦 옵션 재고 변경"
            message = (f"{prefix}{heading}\n\n"
                       f"상품명: {data.get('product_name') or data.get('product_key', 'Unknown')}\n"
                       f"옵션: {option_text}\n수량: {quantity_text}\n"
                       f"상태: {data.get('status')}\n🕒 확인 시간: {now}")
        elif event_type in {"NEW_PRODUCT", "NEW_PRODUCT_PATH"}:
            title = "🔥" if event_type == "NEW_PRODUCT_PATH" else "🆕"
            page_kind = data.get("page_kind") or ((data.get("product") or {}).get("page_kind") if isinstance(data.get("product"), dict) else "")
            if page_kind == "LIST":
                position = data.get("list_index")
                total = data.get("list_count")
                page_label = f"상품 목록 ({position}/{total})" if position and total else "상품 목록"
                alert_heading = "📋 Chrome Hearts 상품 목록에서 새 상품 발견!"
                alert_hint = "목록에서 확인된 상품입니다. 상품별로 장바구니 추가 여부를 선택할 수 있습니다."
            elif page_kind == "DETAIL":
                page_label = "상품 상세페이지"
                alert_heading = "🛍️ Chrome Hearts 상품 상세페이지 발견!"
                alert_hint = "바로 확인된 상품입니다. 아래 상품 메시지에서 장바구니 추가 여부를 선택해주세요."
            else:
                page_label = "상품 페이지"
                alert_heading = f"{title} CHROME HEARTS 새로운 상품 발견!"
                alert_hint = "상품 상세 정보와 장바구니 추가 버튼을 이어서 보내드립니다."
            message = (f"{prefix}{alert_heading}\n\n"
                       f"상품명: {data.get('text') or data.get('name', 'Unknown')}\n"
                       f"발견 유형: {page_label}\n발견 경로: {location}\n이벤트: {event_type}\n🕒 발견 시간: {now}\n\n"
                       f"{alert_hint}")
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
                       "상품 상세 정보와 장바구니 추가 버튼을 이어서 보내드립니다.")
        elif event_type in {"PRODUCT_REAPPEARED", "MENU_REAPPEARED", "LINK_REAPPEARED"}:
            message = (f"🔄 {prefix}CHROME HEARTS 재등장!\n\n"
                       f"대상: {data.get('text') or data.get('name', 'Unknown')}\n"
                       f"이벤트: {event_type}\n🕒 확인 시간: {now}\n\n"
                       "상세 페이지는 아래 버튼에서 열 수 있습니다.")
        elif event_type in {"PRODUCT_DISAPPEARED", "MENU_DISAPPEARED"}:
            message = (f"⏹️ {prefix}CHROME HEARTS 상품/탭 종료\n\n"
                       f"대상: {data.get('text') or data.get('name', 'Unknown')}\n"
                       f"이벤트: {event_type}\n🕒 확인 시간: {now}\n\n"
                       "현재 SHOP에서 더 이상 확인되지 않습니다.")
        else:
            message = (f"🚨 {prefix}CHROME HEARTS 신규 SHOP 탭 발견!\n\n"
                       f"📂 신규 카테고리: {data.get('name', 'Unknown')}\n"
                       f"📁 위치: {location}\n🕒 발견 시간: {now}\n\n"
                       f"🔗 해당 카테고리 바로가기\n{data.get('url') or '링크 없음'}")
        if event_type in {
            "NEW_PRODUCT", "NEW_PRODUCT_PATH", "NEW_PRODUCT_BATCH", "PRODUCT_REAPPEARED",
        } and self.stock_dashboard_url:
            message += f"\n\n📈 현재 재고 확인\n{self.stock_dashboard_url}"
        assert self.client is not None
        markup = None
        if event_type in {"NEW_PRODUCT", "NEW_PRODUCT_PATH", "RESTOCKED", "PRODUCT_REAPPEARED", "STOCK_CHANGED", "VARIANT_RESTOCKED"} and (data.get("href") or data.get("url")):
            markup = {"inline_keyboard": [[{"text": "🔎 상품 보기", "url": data.get("href") or data.get("url")}]]}
        self.send_message(message, reply_markup=markup)
        logger.info("telegram notification sent chat_id=%s test=%s", self.chat_id, test)

    def send_message(self, text: str, reply_markup: dict | None = None) -> dict:
        if not self.configured:
            raise RuntimeError("Telegram is not configured")
        payload = {"chat_id": self.chat_id, "text": text, "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        assert self.client is not None
        response = self.client.post(f"https://api.telegram.org/bot{self.token}/sendMessage", json=payload)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(f"Telegram API HTTP {exc.response.status_code}") from None
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram rejected message: {response.text}")
        return data.get("result") or {}

    def send_photo(self, image_url: str, caption: str, reply_markup: dict | None = None) -> dict:
        """Try Telegram's remote URL path, then upload bytes, then text."""
        if not self.configured:
            raise RuntimeError("Telegram is not configured")
        markup = json.dumps(reply_markup, ensure_ascii=False) if reply_markup else None
        assert self.client is not None
        if image_url:
            try:
                response = self.client.post(f"https://api.telegram.org/bot{self.token}/sendPhoto", data={"chat_id": self.chat_id, "photo": image_url, "caption": caption, "reply_markup": markup} if markup else {"chat_id": self.chat_id, "photo": image_url, "caption": caption})
                response.raise_for_status()
                data = response.json()
                if data.get("ok"):
                    return data.get("result") or {}
            except (httpx.HTTPError, RuntimeError, ValueError):
                pass
            try:
                image = self.client.get(image_url).content
                response = self.client.post(f"https://api.telegram.org/bot{self.token}/sendPhoto", data={"chat_id": self.chat_id, "caption": caption, **({"reply_markup": markup} if markup else {})}, files={"photo": ("product.jpg", image, "image/jpeg")})
                response.raise_for_status()
                data = response.json()
                if data.get("ok"):
                    return data.get("result") or {}
            except (httpx.HTTPError, RuntimeError, ValueError):
                pass
        return self.send_message(caption, reply_markup=reply_markup)

    def send_product_offer(self, product: dict, request_id: str) -> dict:
        name = product.get("name") or "Chrome Hearts 상품"
        price = product.get("price") or "확인 중"
        url = product.get("url") or ""
        page_kind = product.get("page_kind")
        if page_kind == "LIST":
            position = product.get("list_index")
            total = product.get("list_count")
            list_label = f"상품 목록 {position}/{total}" if position and total else "상품 목록"
            intro = f"📋 Chrome Hearts 상품 목록에서 확인된 상품\n\n위치: {list_label}"
        elif page_kind == "DETAIL":
            intro = "🛍️ Chrome Hearts 상품 상세페이지에서 확인된 상품"
        else:
            intro = "🛍️ Chrome Hearts 신규 상품"
        caption = (f"{intro}\n\n상품명: {name}\n가격: {price}\n\n"
                   "이 상품을 Chrome Hearts 장바구니에 담으시겠습니까?")
        rows = []
        if url:
            rows.append([{"text": "🔎 상품 보기", "url": url}])
        rows.append([
            {"text": "✅ 확인", "callback_data": f"cart:confirm:{request_id}"},
            {"text": "❌ 취소", "callback_data": f"cart:cancel:{request_id}"},
        ])
        keyboard = {"inline_keyboard": rows}
        return self.send_photo(product.get("image_url") or "", caption, keyboard)

    def send_product_list_offer(self, products: list[dict], request_ids: list[str],
                                list_url: str = "", test: bool = False) -> dict:
        """Send one compact list message with one cart action per product."""
        if not self.configured:
            raise RuntimeError("Telegram is not configured")
        if len(products) != len(request_ids):
            raise ValueError("products and request_ids must have the same length")
        lines = []
        keyboard = []
        for index, (product, request_id) in enumerate(zip(products, request_ids), 1):
            name = " ".join(str(product.get("name") or "Chrome Hearts 상품").split())
            price = product.get("price") or "확인 중"
            lines.append(f"{index:>2}. {name}  |  ${price}")
            row = [{"text": f"✅ {index}번 담기", "callback_data": f"cart:confirm:{request_id}"}]
            if product.get("url"):
                row.append({"text": "🔎 상품 보기", "url": product["url"]})
            keyboard.append(row)
        title = "📋 Chrome Hearts 상품 목록"
        if test:
            title = "[TEST] " + title
        text = (f"{title}\n\n상품 수: {len(products)}개\n\n"
                + "\n".join(lines)
                + "\n\n원하는 상품의 ‘담기’ 버튼을 눌러주세요.")
        if list_url:
            keyboard.insert(0, [{"text": "🔗 목록 열기", "url": list_url}])
        return self.send_message(text, reply_markup={"inline_keyboard": keyboard})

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
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(f"Telegram API HTTP {exc.response.status_code}") from None
        if not response.json().get("ok"):
            raise RuntimeError(f"Telegram rejected message: {response.text}")

    def close(self) -> None:
        if self.client:
            self.client.close()
