import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB

for key in ["tutorial", "vast dungeon"]:
    obj = ObjectDB.objects.filter(db_key=key).order_by("id").last()
    if not obj:
        print(key, "missing")
        continue
    print("KEY", key, "id", obj.id)
    print(" typeclass", obj.db_typeclass_path)
    print(" loc", obj.db_location_id, getattr(obj.db_location, "key", None))
    print(" dest", obj.db_destination_id, getattr(obj.db_destination, "key", None))
    print(" home", obj.db_home_id, getattr(obj.db_home, "key", None))
    print(" locks", repr(obj.db_lock_storage))
    print(" cmdset", repr(obj.db_cmdset_storage))

print("TYPECLASSES EXIT SAMPLE")
for obj in ObjectDB.objects.filter(db_typeclass_path="typeclasses.exits.Exit").order_by("id")[:10]:
    print(obj.id, obj.key, "loc", getattr(obj.db_location, "key", None), "dest", getattr(obj.db_destination, "key", None), "locks", repr(obj.db_lock_storage), "cmdset", repr(obj.db_cmdset_storage))
