import atexit
import os
import sys
from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "dashboard"

    def ready(self):
        from . import signals  # noqa: F401

        if os.getenv("DJANGO_AUTOSTART_MONITOR", "1") != "1":
            return
        # Avoid starting a monitor while migrations/admin commands are running
        # and avoid the duplicate autoreloader process in Django runserver.
        if any(command in sys.argv for command in {"migrate", "makemigrations", "collectstatic", "createsuperuser", "shell", "check", "test", "dbshell", "showmigrations"}):
            return
        if len(sys.argv) > 1 and sys.argv[1] == "runserver" and os.environ.get("RUN_MAIN") != "true":
            return
        from .runtime import get_runtime
        runtime = get_runtime()
        runtime.scheduler.start()
        atexit.register(runtime.shutdown)
