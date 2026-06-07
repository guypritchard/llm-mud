import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB
from evennia.typeclasses.models import Attribute, Tag

print("Object fields", [f.name for f in ObjectDB._meta.fields])
print("Object m2m", [(f.name, f.remote_field.through._meta.db_table) for f in ObjectDB._meta.many_to_many])
print("Attribute fields", [f.name for f in Attribute._meta.fields])
print("Tag fields", [f.name for f in Tag._meta.fields])
