from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler

from .monitor import MonitorService


class MonitorScheduler:
    def __init__(self, monitor: MonitorService, stock_probe=None) -> None:
        self.monitor = monitor
        self.stock_probe = stock_probe
        self.scheduler = BackgroundScheduler(timezone="UTC")

    def start(self) -> None:
        self.scheduler.add_job(self.monitor.check_once, "interval", seconds=self.monitor.interval_seconds,
                               id="shop-monitor", max_instances=1, coalesce=True)
        # Never block ASGI startup on the first network scan or on a large
        # notification outbox. The monitor's own lock prevents overlap with
        # the recurring interval job.
        self.scheduler.add_job(self.monitor.check_once, id="shop-monitor-initial",
                               max_instances=1)
        if self.stock_probe is not None:
            self.scheduler.add_job(self._run_stock_probe, "interval", seconds=10,
                                   id="stock-probe-worker", max_instances=1, coalesce=True)
        self.scheduler.start()

    def _run_stock_probe(self) -> dict:
        if self.stock_probe is None:
            return {"result": "DISABLED"}
        result = self.stock_probe.run_due_once()
        if result.get("events"):
            result["delivery"] = self.monitor.deliver_outbox()
        return result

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
