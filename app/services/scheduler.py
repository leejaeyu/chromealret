from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler

from .monitor import MonitorService


class MonitorScheduler:
    def __init__(self, monitor: MonitorService) -> None:
        self.monitor = monitor
        self.scheduler = BackgroundScheduler(timezone="UTC")

    def start(self) -> None:
        self.scheduler.add_job(self.monitor.check_once, "interval", seconds=self.monitor.interval_seconds,
                               id="shop-monitor", max_instances=1, coalesce=True)
        self.scheduler.start()
        self.monitor.check_once()

    def set_interval(self, seconds: int) -> None:
        if not 30 <= seconds <= 86400:
            raise ValueError("interval must be between 30 and 86400 seconds")
        self.monitor.interval_seconds = seconds
        if self.scheduler.running:
            self.scheduler.reschedule_job("shop-monitor", trigger="interval", seconds=seconds)

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        self.monitor.fetcher.close()
        self.monitor.notifier.close()
