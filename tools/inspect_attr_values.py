import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.typeclasses.models import Attribute

for attr in Attribute.objects.filter(db_key__in=["desc", "coord", "depth"]).order_by("id")[:10]:
    print(attr.id, attr.db_key, type(attr.db_value), repr(attr.db_value)[:120], attr.db_category, attr.db_model, attr.db_attrtype)
