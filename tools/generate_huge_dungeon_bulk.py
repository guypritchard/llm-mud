"""Bulk-generate a very large Evennia dungeon.

This uses Evennia's Django models directly and bulk-creates rooms, exits,
attributes and tags. It is intended for large test worlds where the normal
create_object hook path is too slow.
"""

from __future__ import annotations

import argparse
import os
import random

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB
from evennia.typeclasses.models import Attribute, Tag


DUNGEON_TAG = "llm_dungeon"
TAG_CATEGORY = "worldgen"
ROOM_TYPECLASS = "typeclasses.rooms.Room"
EXIT_TYPECLASS = "typeclasses.exits.Exit"
OBJECT_TYPECLASS = "typeclasses.objects.Object"

ROOM_PREFIXES = "Ashen Broken Buried Candlelit Copper Crumbling Echoing Flooded Fungal Glass Granite Howling Iron Marble Mossy Obsidian Salted Shadowed Silent Verdigris".split()
ROOM_NOUNS = "gallery cistern guardroom crypt armory library causeway grotto chapel archive barracks laboratory vault well-room ossuary hall forge larder sanctum stairwell".split()
FEATURES = [
    "Old scratch marks score the stone near the floor.",
    "A cold draft moves through cracks in the masonry.",
    "Black water drips steadily from the ceiling.",
    "Tiny bones crunch underfoot.",
    "Faded murals show explorers carrying lanterns into darkness.",
    "Rust stains trace old battles across the flagstones.",
    "Fungus glows faintly in the corners.",
    "The air smells of wet dust and old iron.",
]
CREATURES = "bone-rat cave-spider goblin-scout rust-beetle mold-hound skeletal-sentry blind-eel ash-imp crypt-jackal lantern-wisp".split()
TREASURES = "silver-cup glass-idol old-coins garnet-ring bronze-key scroll-tube ivory-game-piece moonstone electrum-mask jeweled-hilt".split()
LANDMARKS = [
    "The Cartographer's Rotunda",
    "Hall of a Thousand Chains",
    "The Drowned Market",
    "Cathedral of Worms",
    "The Black Reservoir",
    "The Inverted Tower",
    "The Saffron Gate",
    "The Mirror Labyrinth",
    "The Ogre King's Kitchen",
    "The Pale Forge",
    "The Whispering Archive",
    "The Crownless Throne",
]


def tagged_queryset():
    return ObjectDB.objects.filter(db_tags__db_key=DUNGEON_TAG, db_tags__db_category=TAG_CATEGORY).distinct()


def reset_existing():
    qs = tagged_queryset()
    count = qs.count()
    print(f"Bulk deleting {count} existing LLM dungeon objects...")
    qs.delete()


def get_tag(key):
    tag, _ = Tag.objects.get_or_create(
        db_key=key,
        db_category=TAG_CATEGORY,
        db_model="objectdb",
        db_tagtype=None,
        defaults={"db_data": None},
    )
    return tag


def bulk_link(field_name, pairs, batch_size=5000):
    field = ObjectDB._meta.get_field(field_name)
    through = field.remote_field.through
    source = field.m2m_field_name() + "_id"
    target = field.m2m_reverse_field_name() + "_id"
    rows = [through(**{source: obj_id, target: target_id}) for obj_id, target_id in pairs]
    through.objects.bulk_create(rows, batch_size=batch_size, ignore_conflicts=True)


def bulk_attrs(attr_specs, batch_size=5000):
    """attr_specs is [(object_id, key, value), ...]."""
    attrs = [Attribute(db_key=key, db_value=value, db_model="objectdb") for _, key, value in attr_specs]
    Attribute.objects.bulk_create(attrs, batch_size=batch_size)
    bulk_link("db_attributes", [(obj_id, attr.id) for (obj_id, _, _), attr in zip(attr_specs, attrs)], batch_size)


def bulk_tags(tag_specs, batch_size=5000):
    """tag_specs is [(object_id, tag_key), ...]."""
    tags = {key: get_tag(key) for _, key in tag_specs}
    bulk_link("db_tags", [(obj_id, tags[key].id) for obj_id, key in tag_specs], batch_size)


def carve_maze(width, height, rng, loop_chance):
    start = (0, 0)
    visited = {start}
    stack = [start]
    edges = set()

    def neighbours(x, y):
        for nx, ny in ((x, y - 1), (x + 1, y), (x, y + 1), (x - 1, y)):
            if 0 <= nx < width and 0 <= ny < height:
                yield nx, ny

    while stack:
        x, y = stack[-1]
        options = [(nx, ny) for nx, ny in neighbours(x, y) if (nx, ny) not in visited]
        if not options:
            stack.pop()
            continue
        nx, ny = rng.choice(options)
        edges.add(tuple(sorted(((x, y), (nx, ny)))))
        visited.add((nx, ny))
        stack.append((nx, ny))

    for y in range(height):
        for x in range(width):
            for nx, ny in ((x + 1, y), (x, y + 1)):
                if nx < width and ny < height and rng.random() < loop_chance:
                    edges.add(tuple(sorted(((x, y), (nx, ny)))))
    return edges


def direction(a, b):
    ax, ay = a
    bx, by = b
    if bx == ax and by == ay - 1:
        return "north", "south"
    if bx == ax + 1 and by == ay:
        return "east", "west"
    if bx == ax and by == ay + 1:
        return "south", "north"
    if bx == ax - 1 and by == ay:
        return "west", "east"
    raise ValueError(f"Non-adjacent rooms: {a} -> {b}")


def room_desc(rng, x, y, width, height, depth, landmark):
    parts = [
        f"You are deep in the LLM test dungeon at grid coordinate ({x}, {y}).",
        rng.choice(FEATURES),
        f"A scratched survey mark reads: sector {x:02d}-{y:02d}, depth {depth}.",
    ]
    if landmark:
        parts.append("This chamber is a major landmark; it should be useful for navigation and agent memory.")
    if x == 0 or y == 0 or x == width - 1 or y == height - 1:
        parts.append("The outer foundation wall presses close here, ancient and almost perfectly smooth.")
    return " ".join(parts)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--width", type=int, default=50)
    parser.add_argument("--height", type=int, default=50)
    parser.add_argument("--seed", default="amber-fly-llm-dungeon-v1")
    parser.add_argument("--loop-chance", type=float, default=0.18)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    rng = random.Random(args.seed)

    if args.reset:
        reset_existing()
    elif tagged_queryset().exists():
        raise SystemExit("LLM dungeon already exists. Use --reset to replace it.")

    limbo = ObjectDB.objects.filter(db_key="Limbo").first()
    if not limbo:
        raise SystemExit("Could not find Limbo")

    landmark_positions = {(args.width - 1, args.height - 1): "The Dragon Vault"}
    while len(landmark_positions) < min(len(LANDMARKS) + 1, args.width * args.height):
        pos = (rng.randrange(args.width), rng.randrange(args.height))
        if pos != (0, 0) and pos not in landmark_positions:
            landmark_positions[pos] = LANDMARKS[len(landmark_positions) - 1]

    print(f"Bulk creating {args.width * args.height} rooms...")
    room_objs = []
    coords = []
    for y in range(args.height):
        for x in range(args.width):
            landmark = (x, y) in landmark_positions
            key = landmark_positions[(x, y)] if landmark else f"{rng.choice(ROOM_PREFIXES)} {rng.choice(ROOM_NOUNS)} [{x},{y}]"
            room_objs.append(ObjectDB(db_key=key, db_typeclass_path=ROOM_TYPECLASS, db_home=limbo))
            coords.append((x, y, landmark))
    ObjectDB.objects.bulk_create(room_objs, batch_size=1000)
    rooms = {(x, y): room for room, (x, y, _) in zip(room_objs, coords)}

    attr_specs = []
    tag_specs = []
    for room, (x, y, landmark) in zip(room_objs, coords):
        depth = x + y
        danger = min(10, 1 + depth // max(1, (args.width + args.height) // 10))
        attr_specs.extend(
            [
                (room.id, "desc", room_desc(rng, x, y, args.width, args.height, depth, landmark)),
                (room.id, "coord", (x, y)),
                (room.id, "depth", depth),
                (room.id, "danger", danger),
                (room.id, "zone", "llm_dungeon"),
            ]
        )
        tag_specs.extend([(room.id, DUNGEON_TAG), (room.id, "room")])
        if landmark:
            tag_specs.append((room.id, "landmark"))
    bulk_attrs(attr_specs)
    bulk_tags(tag_specs)

    edges = carve_maze(args.width, args.height, rng, args.loop_chance)
    exit_objs = []
    for a, b in edges:
        d1, d2 = direction(a, b)
        exit_objs.append(ObjectDB(db_key=d1, db_typeclass_path=EXIT_TYPECLASS, db_location=rooms[a], db_destination=rooms[b], db_home=rooms[a]))
        exit_objs.append(ObjectDB(db_key=d2, db_typeclass_path=EXIT_TYPECLASS, db_location=rooms[b], db_destination=rooms[a], db_home=rooms[b]))
    exit_objs.append(ObjectDB(db_key="vast dungeon", db_typeclass_path=EXIT_TYPECLASS, db_location=limbo, db_destination=rooms[(0, 0)], db_home=limbo))
    exit_objs.append(ObjectDB(db_key="out", db_typeclass_path=EXIT_TYPECLASS, db_location=rooms[(0, 0)], db_destination=limbo, db_home=rooms[(0, 0)]))
    print(f"Bulk creating {len(exit_objs)} exits...")
    ObjectDB.objects.bulk_create(exit_objs, batch_size=1000)
    tag_specs = []
    for ex in exit_objs[:-2]:
        tag_specs.extend([(ex.id, DUNGEON_TAG), (ex.id, "exit")])
    for ex in exit_objs[-2:]:
        tag_specs.extend([(ex.id, DUNGEON_TAG), (ex.id, "exit"), (ex.id, "entrance")])
    bulk_tags(tag_specs)

    content_objs = []
    content_specs = []
    creature_count = 0
    treasure_count = 0
    for (x, y), room in rooms.items():
        if (x, y) == (0, 0):
            continue
        danger = min(10, 1 + (x + y) // max(1, (args.width + args.height) // 10))
        if rng.random() < min(0.42, 0.10 + danger * 0.025):
            name = rng.choice(CREATURES)
            content_objs.append(ObjectDB(db_key=f"{name} [{x},{y}]", db_typeclass_path=OBJECT_TYPECLASS, db_location=room, db_home=room))
            content_specs.append(("creature", x, y, danger, name))
            creature_count += 1
        if rng.random() < min(0.35, 0.08 + danger * 0.02) or (x, y) == (args.width - 1, args.height - 1):
            name = "dragon-crown" if (x, y) == (args.width - 1, args.height - 1) else rng.choice(TREASURES)
            content_objs.append(ObjectDB(db_key=f"{name} [{x},{y}]", db_typeclass_path=OBJECT_TYPECLASS, db_location=room, db_home=room))
            content_specs.append(("treasure", x, y, danger, name))
            treasure_count += 1
    print(f"Bulk creating {len(content_objs)} creatures/treasures...")
    ObjectDB.objects.bulk_create(content_objs, batch_size=1000)

    attr_specs = []
    tag_specs = []
    for obj, (kind, x, y, danger, name) in zip(content_objs, content_specs):
        if kind == "creature":
            attr_specs.extend(
                [
                    (obj.id, "desc", f"A hostile {name.replace('-', ' ')} watches the room. It is tagged for the future combat API."),
                    (obj.id, "is_creature", True),
                    (obj.id, "hp", 6 + danger * 3),
                    (obj.id, "attack", 1 + danger),
                    (obj.id, "danger", danger),
                ]
            )
            tag_specs.extend([(obj.id, DUNGEON_TAG), (obj.id, "creature")])
        else:
            attr_specs.extend(
                [
                    (obj.id, "desc", f"Treasure from the generated LLM dungeon. Appraised value: {10 + danger * 7} gold."),
                    (obj.id, "is_treasure", True),
                    (obj.id, "gold_value", 10 + danger * 7),
                    (obj.id, "depth", x + y),
                ]
            )
            tag_specs.extend([(obj.id, DUNGEON_TAG), (obj.id, "treasure")])
    bulk_attrs(attr_specs)
    bulk_tags(tag_specs)

    print("Huge dungeon generated.")
    print(f"rooms={len(room_objs)}")
    print(f"directional_exits={len(exit_objs)}")
    print(f"creatures={creature_count}")
    print(f"treasures={treasure_count}")
    print(f"landmarks={len(landmark_positions)}")
    print("entry_exit=vast dungeon")
    print(f"deepest_room={rooms[(args.width - 1, args.height - 1)].db_key}")


if __name__ == "__main__":
    main()
