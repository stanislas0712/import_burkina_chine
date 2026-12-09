"""Extension PostgreSQL « unaccent » : recherche insensible aux accents (ecouteurs → Écouteurs)."""

from django.contrib.postgres.operations import UnaccentExtension
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("catalog", "0003_productimage_thumbnail")]

    operations = [UnaccentExtension()]
