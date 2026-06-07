import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB

entrance = ObjectDB.objects.get(db_key="vast dungeon", db_location__db_key="Limbo")
first_live_id = entrance.db_destination_id
last_live_room_id = first_live_id + 2500 - 1

stale_before = ObjectDB.objects.filter(
    id__lt=first_live_id,
    db_tags__db_key="llm_dungeon",
    db_tags__db_category="worldgen",
).distinct()

stale_extra_rooms = ObjectDB.objects.filter(
    id__gt=last_live_room_id,
    db_tags__db_key="llm_dungeon",
    db_tags__db_category="worldgen",
).filter(
    db_tags__db_key="room",
    db_tags__db_category="worldgen",
).distinct()

print("first_live_id", first_live_id)
print("last_live_room_id", last_live_room_id)
print("stale_before", stale_before.count())
print("stale_extra_rooms", stale_extra_rooms.count())
stale_before.delete()
stale_extra_rooms.delete()
