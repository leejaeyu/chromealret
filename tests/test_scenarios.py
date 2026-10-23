from pathlib import Path
from app.services.notifier import TelegramNotifier
from app.testsimulator import Simulator

def test_all_local_scenarios():
    result = Simulator(Path("fixtures"), TelegramNotifier(None, None)).run_all()
    assert all(row["success"] for row in result)
