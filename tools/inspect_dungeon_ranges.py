import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB

rooms = ObjectDB.objects.filter(db_tags__db_key="room", db_tags__db_category="worldgen", db_tags__db_key__isnull=False).filter(db_tags__db_key="llm_dungeon", db_tags__db_category="worldgen").distinct().order_by("id")
print("count", rooms.count())
print("first", [(o.id, o.key) for o in rooms[:20]])
print("last", [(o.id, o.key) for o in rooms.reverse()[:20]])
