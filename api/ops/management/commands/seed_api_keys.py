import os

from django.core.management.base import BaseCommand
from django.db import connection

from api.ops.auth import hash_key


class Command(BaseCommand):
    help = "Stores the keys from API_KEYS (TENANT:key,TENANT:key) as hashes. Runs as loader."

    def handle(self, *args, **options):
        pairs = [item.split(":", 1) for item in os.environ["API_KEYS"].split(",") if item]
        with connection.cursor() as cursor:
            for tenant, key in pairs:
                cursor.execute(
                    """INSERT INTO ops.api_keys (key_hash, tenant_id, label) VALUES (%s, %s, 'from API_KEYS')
                       ON CONFLICT (key_hash) DO NOTHING""",
                    [hash_key(key), tenant],
                )
        self.stdout.write(f"{len(pairs)} API keys present")
