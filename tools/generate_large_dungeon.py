"""Generate a large deterministic dungeon in the running Evennia game.

Run inside the Evennia container from /usr/src/game with:

    PYTHONPATH=/usr/src/game python /tmp/generate_large_dungeon.py --width 50 --height 50 --reset

The generator intentionally uses stock Evennia typeclasses so it works before
custom combat/loot systems exist. Creatures and treasure are tagged and stored
as normal objects for the future LLM API to interpret.
"""

from __future__ import annotations

import argparse
import os
import random
from collections import defaultdict

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB
DUNGEON_TAG = "llm_dungeon"
TAG_CATEGORY = "worldgen"
ROOM_TYPECLASS = "typeclasses.rooms.Room"
EXIT_TYPECLASS = "typeclasses.exits.Exit"
OBJECT_TYPECLASS = "typeclasses.objects.Object"

ROOM_PREFIXES = [
    "Ashen",
    "Broken",
    "Buried",
    "Candlelit",
    "Copper",
    "Crumbling",
    "Echoing",
    "Flooded",
    "Fungal",
    "Glass",
    "Granite",
    "Howling",
    "Iron",
    "Marble",
    "Mossy",
    "Obsidian",
    "Salted",
    "Shadowed",
    "Silent",
    "Verdigris",
]

ROOM_NOUNS = [
    "gallery",
    "cistern",
    "guardroom",
    "crypt",
    "armory",
    "library",
    "causeway",
    "grotto",
    "chapel",
    "archive",
    "barracks",
    "laboratory",
    "vault",
    "well room",
    "ossuary",
    "hall",
    "forge",
    "larder",
    "sanctum",
    "stairwell",
]

FEATURES = [
    "Old scratch marks score the stone near the floor.",
    "A cold draft moves through cracks in the masonry.",
    "Black water drips steadily from the ceiling.",
    "Tiny bones crunch underfoot.",
    "Faded murals show explorers carrying lanterns into darkness.",
    "Rust stains trace old battles across the flagstones.",
    "Fungus glows faintly in the corners.",
    "The air smells of wet dust and old iron.",
    "Someone has carved tally marks into one wall.",
    "Loose gravel shifts under every step.",
]

CREATURES = [
    "bone rat",
    "cave spider",
    "goblin scout",
    "rust beetle",
    "mold hound",
    "skeletal sentry",
    "blind eel",
    "ash imp",
    "crypt jackal",
    "lantern wisp",
]

TREASURES = [
    "chipped silver cup",
    "green glass idol",
    "bundle of old coins",
    "garnet ring",
    "bronze key",
    "sealed scroll tube",
    "ivory game piece",
    "polished moonstone",
    "small electrum mask",
    "jeweled dagger hilt",
]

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
    return ObjectDB.objects.filter(db_tags__db_key=DUNGEON_TAG, db_tags__db_category=TAG_CATEGORY)


def add_dungeon_tags(obj, *extra_tags):
    obj.tags.add(DUNGEON_TAG, category=TAG_CATEGORY)
    for tag in extra_tags:
        obj.tags.add(tag, category=TAG_CATEGORY)


def fast_object(key, typeclass_path, location=None, home=None, destination=None, attributes=()):
    """Create an Evennia object directly through the model.

    This is much faster than create_object for thousands of generated rooms and
    exits. We use stock typeclasses and add only the attributes needed for look,
    API state and later combat/loot interpretation.
    """

    obj = ObjectDB.objects.create(
        db_key=key,
        db_typeclass_path=typeclass_path,
        db_location=location,
        db_home=home,
        db_destination=destination,
    )
    for attr_key, value in attributes:
        obj.attributes.add(attr_key, value)
    return obj


def reset_existing():
    qs = tagged_queryset().distinct()
    count = qs.count()
    print(f"Bulk deleting {count} existing LLM dungeon objects...")
    qs.delete()


def room_name(rng, x, y, landmarks):
    if (x, y) in landmarks:
        return landmarks[(x, y)]
    return f"{rng.choice(ROOM_PREFIXES)} {rng.choice(ROOM_NOUNS)} [{x},{y}]"


def room_desc(rng, x, y, width, height, depth, landmark=False):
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
        edge = tuple(sorted(((x, y), (nx, ny))))
        edges.add(edge)
        visited.add((nx, ny))
        stack.append((nx, ny))

    # Add loops so this is not a single perfect maze. LLMs get alternate routes.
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--width", type=int, default=50)
    parser.add_argument("--height", type=int, default=50)
    parser.add_argument("--seed", default="amber-fly-llm-dungeon-v1")
    parser.add_argument("--loop-chance", type=float, default=0.18)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    if args.width < 2 or args.height < 2:
        raise SystemExit("width and height must both be >= 2")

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
        if pos in ((0, 0),) or pos in landmark_positions:
            continue
        landmark_positions[pos] = LANDMARKS[len(landmark_positions) - 1]

    print(f"Creating {args.width * args.height} rooms...")
    rooms = {}
    for y in range(args.height):
        for x in range(args.width):
            depth = x + y
            landmark = (x, y) in landmark_positions
            room = fast_object(
                key=room_name(rng, x, y, landmark_positions),
                typeclass_path=ROOM_TYPECLASS,
                location=None,
                home=limbo,
                attributes=(
                    ("desc", room_desc(rng, x, y, args.width, args.height, depth, landmark)),
                    ("coord", (x, y)),
                    ("depth", depth),
                    ("zone", "llm_dungeon"),
                ),
            )
            add_dungeon_tags(room, "room")
            if landmark:
                add_dungeon_tags(room, "landmark")
            rooms[(x, y)] = room
        if (y + 1) % 10 == 0:
            print(f"  rooms: {(y + 1) * args.width}")

    edges = carve_maze(args.width, args.height, rng, args.loop_chance)
    print(f"Creating {len(edges) * 2} directional exits...")
    for idx, (a, b) in enumerate(edges, start=1):
        d1, d2 = direction(a, b)
        exit1 = fast_object(d1, EXIT_TYPECLASS, location=rooms[a], destination=rooms[b], home=rooms[a])
        exit2 = fast_object(d2, EXIT_TYPECLASS, location=rooms[b], destination=rooms[a], home=rooms[b])
        add_dungeon_tags(exit1, "exit")
        add_dungeon_tags(exit2, "exit")
        if idx % 500 == 0:
            print(f"  undirected edges: {idx}")

    entrance_room = rooms[(0, 0)]
    deep_room = rooms[(args.width - 1, args.height - 1)]
    for key, loc, dest in (
        ("vast dungeon", limbo, entrance_room),
        ("out", entrance_room, limbo),
    ):
        ex = fast_object(key, EXIT_TYPECLASS, location=loc, destination=dest, home=loc)
        add_dungeon_tags(ex, "entrance")

    creature_count = 0
    treasure_count = 0
    landmark_count = 0
    for (x, y), room in rooms.items():
        depth = x + y
        danger = min(10, 1 + depth // max(1, (args.width + args.height) // 10))
        room.db.danger = danger
        if (x, y) in landmark_positions:
            landmark_count += 1

        if (x, y) != (0, 0) and rng.random() < min(0.42, 0.10 + danger * 0.025):
            creature_name = rng.choice(CREATURES)
            creature = fast_object(
                key=f"{creature_name} [{x},{y}]",
                typeclass_path=OBJECT_TYPECLASS,
                location=room,
                home=room,
                attributes=(
                    ("desc", f"A hostile {creature_name} watches the room. It is tagged for the future combat API."),
                    ("is_creature", True),
                    ("hp", 6 + danger * 3),
                    ("attack", 1 + danger),
                    ("danger", danger),
                ),
            )
            add_dungeon_tags(creature, "creature")
            creature_count += 1

        if rng.random() < min(0.35, 0.08 + danger * 0.02) or (x, y) == (args.width - 1, args.height - 1):
            treasure_name = "dragon crown" if (x, y) == (args.width - 1, args.height - 1) else rng.choice(TREASURES)
            treasure = fast_object(
                key=f"{treasure_name} [{x},{y}]",
                typeclass_path=OBJECT_TYPECLASS,
                location=room,
                home=room,
                attributes=(
                    ("desc", f"Treasure from the generated LLM dungeon. Appraised value: {10 + danger * 7} gold."),
                    ("is_treasure", True),
                    ("gold_value", 10 + danger * 7),
                    ("depth", depth),
                ),
            )
            add_dungeon_tags(treasure, "treasure")
            treasure_count += 1

    print("Dungeon generated.")
    print(f"rooms={len(rooms)}")
    print(f"directional_exits={len(edges) * 2 + 2}")
    print(f"creatures={creature_count}")
    print(f"treasures={treasure_count}")
    print(f"landmarks={landmark_count}")
    print(f"entry_exit=vast dungeon")
    print(f"deepest_room={deep_room.key}")


if __name__ == "__main__":
    main()
