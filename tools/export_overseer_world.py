import json
import os
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB


OUT = Path(os.environ.get("OVERSEER_WORLD_OUT", "/tmp/world.json"))


def attr(obj, key, default=None):
    try:
        value = obj.attributes.get(key, default=default)
        return value if value is not None else default
    except Exception:
        return default


entrance = ObjectDB.objects.get(db_key="vast dungeon", db_location__db_key="Limbo")
first_id = entrance.db_destination_id
last_id = first_id + 2500 - 1
rooms_qs = ObjectDB.objects.filter(id__gte=first_id, id__lte=last_id, db_typeclass_path="typeclasses.rooms.Room").order_by("id")
room_ids = set(rooms_qs.values_list("id", flat=True))

creatures_by_room = {}
treasures_by_room = {}
for obj in ObjectDB.objects.filter(db_location_id__in=room_ids).order_by("id"):
    if obj.db_destination_id:
        continue
    loc = str(obj.db_location_id)
    if obj.tags.has("creature", category="worldgen"):
        creatures_by_room.setdefault(loc, []).append(obj.key)
    if obj.tags.has("treasure", category="worldgen"):
        treasures_by_room.setdefault(loc, []).append(obj.key)

exits_by_room = {}
for ex in ObjectDB.objects.filter(db_location_id__in=room_ids, db_destination_id__in=room_ids).order_by("id"):
    exits_by_room.setdefault(str(ex.db_location_id), []).append({
        "direction": ex.key,
        "to": ex.db_destination_id,
    })

rooms = []
for room in rooms_qs:
    coord = attr(room, "coord", None)
    if not coord or len(coord) != 2:
        continue
    rid = str(room.id)
    exits = exits_by_room.get(rid, [])
    rooms.append({
        "id": room.id,
        "key": room.key,
        "x": int(coord[0]),
        "y": int(coord[1]),
        "danger": attr(room, "danger", 0),
        "depth": attr(room, "depth", 0),
        "biome": attr(room, "biome", "Unknown"),
        "biome_id": attr(room, "biome_id", "unknown"),
        "desc": attr(room, "desc", ""),
        "landmark": bool(room.tags.has("landmark", category="worldgen")),
        "exits": [ex["direction"] for ex in exits],
        "edges": exits,
        "creatures": creatures_by_room.get(rid, []),
        "treasures": treasures_by_room.get(rid, []),
    })

world = {
    "ok": True,
    "summary": {
        "width": 50,
        "height": 50,
        "rooms": len(rooms),
        "directional_exits": sum(len(room["edges"]) for room in rooms) + 2,
        "creatures": sum(len(room["creatures"]) for room in rooms),
        "treasures": sum(len(room["treasures"]) for room in rooms),
        "landmarks": sum(1 for room in rooms if room["landmark"]),
        "entrance_room_id": first_id,
        "entrance_command": "vast dungeon",
    },
    "rooms": rooms,
}

OUT.parent.mkdir(parents=True, exist_ok=True)
tmp = OUT.with_suffix(".tmp")
tmp.write_text(json.dumps(world, separators=(",", ":")), encoding="utf-8")
tmp.replace(OUT)
print(json.dumps(world["summary"], indent=2))
