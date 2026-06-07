import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB

qs = ObjectDB.objects.filter(db_tags__db_key="llm_dungeon", db_tags__db_category="worldgen")
print("total", qs.distinct().count())
for tag in ["room", "exit", "entrance", "creature", "treasure", "landmark"]:
    print(tag, qs.filter(db_tags__db_key=tag, db_tags__db_category="worldgen").distinct().count())
