from pathlib import Path

from django.db import migrations


class Migration(migrations.Migration):
    # Plain SQL: partitioning, RLS and grants have no ORM equivalent.
    initial = True
    dependencies = []
    operations = [migrations.RunSQL(Path(__file__).with_suffix(".sql").read_text())]
