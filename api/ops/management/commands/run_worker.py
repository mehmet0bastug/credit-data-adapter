import os
import signal
import threading
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from psycopg.conninfo import make_conninfo

from adapter.client import BankClient
from adapter.llm import mapper_from_env
from adapter.worker import Worker


class Command(BaseCommand):
    help = "Polls the banks and runs sync jobs. Runs as loader."

    def handle(self, *args, **options):
        stop = threading.Event()
        for name in (signal.SIGTERM, signal.SIGINT):
            signal.signal(name, lambda *_: stop.set())
        db = settings.DATABASES["default"]
        worker = Worker(
            conninfo=make_conninfo(
                host=db["HOST"], port=db["PORT"], dbname=db["NAME"], user=db["USER"], password=db["PASSWORD"]
            ),
            bank=BankClient(
                os.environ["BANK_URL"],
                dict(item.split(":", 1) for item in os.environ["BANK_KEYS"].split(",")),
            ),
            workdir=Path(os.environ["WORK_DIR"]),
            poll_seconds=float(os.environ.get("POLL_INTERVAL_SECONDS", "15")),
            mapper=mapper_from_env(),
        )
        worker.run_forever(stop)
