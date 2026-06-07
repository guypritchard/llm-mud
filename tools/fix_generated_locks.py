import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB

base = ObjectDB.objects.filter(db_tags__db_key="llm_dungeon", db_tags__db_category="worldgen").distinct()
rooms = base.filter(db_tags__db_key="room", db_tags__db_category="worldgen")
exits = base.filter(db_tags__db_key="exit", db_tags__db_category="worldgen")
creatures = base.filter(db_tags__db_key="creature", db_tags__db_category="worldgen")
treasures = base.filter(db_tags__db_key="treasure", db_tags__db_category="worldgen")

rooms.update(db_lock_storage="view:all();get:false();teleport_here:true();puppet:false()")
exits.update(db_lock_storage="view:all();traverse:all();call:true();get:false();drop:false();teleport:false();teleport_here:false()")
creatures.update(db_lock_storage="view:all();get:false();puppet:false();teleport:false();teleport_here:true()")
treasures.update(db_lock_storage="view:all();get:all();drop:holds();teleport:false();teleport_here:true()")

print("rooms", rooms.count())
print("exits", exits.count())
print("creatures", creatures.count())
print("treasures", treasures.count())
