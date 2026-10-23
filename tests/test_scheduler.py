from datetime import datetime, timezone

from app.services.scheduler import MonitorScheduler


class FakeFetcher:
    def close(self):
        pass


class FakeNotifier:
    def close(self):
        pass


class FakeMonitor:
    interval_seconds = 180
    fetcher = FakeFetcher()
    notifier = FakeNotifier()

    def __init__(self):
        self.checks = 0

    def check_once(self):
        self.checks += 1


def test_scheduler_runs_immediately_and_keeps_interval_job_active():
    monitor = FakeMonitor()
    scheduler = MonitorScheduler(monitor)

    scheduler.start()
    try:
        job = scheduler.scheduler.get_job("shop-monitor")
        assert monitor.checks == 1
        assert job is not None
        assert job.next_run_time is not None
        assert job.next_run_time > datetime.now(timezone.utc)
    finally:
        scheduler.shutdown()
