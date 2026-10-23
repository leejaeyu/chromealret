from __future__ import annotations

import threading
from app.services.monitor import MonitorService
from app.testsimulator import Simulator


class TelegramCommandBot:
    """Optional long-polling control plane; only the configured chat can invoke commands."""
    def __init__(self, token: str | None, allowed_chat: str | None, monitor: MonitorService, simulator: Simulator, scheduler=None) -> None:
        self.token, self.allowed_chat, self.monitor, self.simulator = token, str(allowed_chat) if allowed_chat else None, monitor, simulator
        self.scheduler = scheduler
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.token or not self.allowed_chat:
            return
        self.thread = threading.Thread(target=self._run, daemon=True, name="telegram-bot")
        self.thread.start()

    def _run(self) -> None:
        from telegram import Update
        from telegram.ext import Application, CommandHandler, ContextTypes
        app = Application.builder().token(self.token).build()
        async def command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            if str(update.effective_chat.id) != self.allowed_chat:
                return
            parts = update.message.text.split()
            name = parts[0].split("@")[0]
            args = parts[1:]
            if name == "/start": response = "Chrome Hearts SHOP 감시 봇입니다. /status /menus /last /check /pause /resume /interval /test /simulate"
            elif name == "/status": response = str(self.monitor.repo.status())
            elif name == "/menus": response = "\n".join(f"{'  ' * item.depth}- {item.name}" for item in self.monitor.repo.latest_items()) or "No snapshot yet."
            elif name == "/last": response = "\n".join(f"{e['event_type']}: {e['menu_identity']}" for e in self.monitor.repo.events(10)) or "No events."
            elif name == "/check": response = str(self.monitor.check_once(force=True))
            elif name == "/pause": self.monitor.repo.set_paused(True); response = "Monitoring paused."
            elif name == "/resume": self.monitor.repo.set_paused(False); response = "Monitoring resumed."
            elif name == "/test": self.monitor.notifier.send_test(); response = "[TEST] message sent."
            elif name == "/simulate": response = str(self.simulator.run("new_top", send_telegram=True))
            elif name == "/interval":
                if args:
                    try:
                        seconds = int(args[0])
                        if not 30 <= seconds <= 86400:
                            raise ValueError
                        if self.scheduler:
                            self.scheduler.set_interval(seconds)
                        else:
                            self.monitor.interval_seconds = seconds
                        self.monitor.repo.set_setting("check_interval_seconds", str(seconds))
                        response = f"Interval updated: {seconds} seconds."
                    except ValueError:
                        response = "Interval must be an integer between 30 and 86400 seconds."
                else:
                    response = f"Interval: {self.monitor.interval_seconds} seconds. Use /interval 180 to change it."
            else: response = "Commands: /status /menus /last /check /pause /resume /interval /test /simulate"
            await update.message.reply_text(response[:4000])
        for name in ["start", "status", "menus", "last", "check", "pause", "resume", "interval", "test", "simulate"]:
            app.add_handler(CommandHandler(name, command))
        app.run_polling()
