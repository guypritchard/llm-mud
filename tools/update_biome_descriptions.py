"""Add connected biomes and richer descriptions to the existing LLM dungeon.

This is a non-destructive migration: it updates room names and attributes but
does not replace rooms, exits, agents, creatures, treasures, or API state.
"""

from __future__ import annotations

import os
import random

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")

import django

django.setup()

from evennia.objects.models import ObjectDB
from evennia.typeclasses.models import Attribute


WIDTH = 50
HEIGHT = 50

BIOMES = [
    {
        "id": "gatehouse_ruins",
        "name": "Gatehouse Ruins",
        "center": (2, 2),
        "prefixes": "Warden Broken Lantern Mossy Low Old".split(),
        "nouns": "gatehouse yard tollroom stair guardpost vestibule".split(),
        "walls": ["split limestone blocks", "arrow-slit walls", "old portcullis grooves", "mossy foundation stones"],
        "floor": ["cracked flagstones", "muddy boot ruts", "fallen slate", "dusty threshold tiles"],
        "air": ["cold rain and old torch smoke", "wet leaves", "rusted hinges", "settled dust"],
        "detail": ["A faded crest of a crowned moth is scratched above the door lintel.", "Half-buried boot prints point deeper into the complex.", "A broken bell rope hangs from a ceiling hook.", "Tiny rootlets probe between the stones."],
        "transition": "a draft like an open cellar",
    },
    {
        "id": "glowcap_warrens",
        "name": "Glowcap Warrens",
        "center": (12, 7),
        "prefixes": "Fungal Bluecap Sporelit Mycelial Soft Green".split(),
        "nouns": "warren nursery shelf den crawlspace bloom".split(),
        "walls": ["spongy fungal mats", "veins of pale mycelium", "damp clay crusted with lichen", "bulging mushroom shelves"],
        "floor": ["springy moss", "powdery spores", "slick black loam", "woven root-fibers"],
        "air": ["sweet rot and rainwater", "peppery spores", "cold mushroom breath", "earth after lightning"],
        "detail": ["Glowcaps pulse in patient blue-green waves.", "Something small has chewed a tunnel through the wall fungus.", "Old explorer chalk is almost swallowed by mold.", "A ring of mushrooms marks where someone once made camp."],
        "transition": "a peppery spore breeze",
    },
    {
        "id": "drowned_cisterns",
        "name": "Drowned Cisterns",
        "center": (7, 20),
        "prefixes": "Flooded Drowned Echoing Brackish Dripping Sunken".split(),
        "nouns": "cistern sluice quay reservoir lockpool channel".split(),
        "walls": ["water-stained brick", "green mineral scale", "arched drainage mouths", "slick basalt blocks"],
        "floor": ["ankle-deep water", "slimy steps", "submerged tiles", "black silt"],
        "air": ["brackish water", "cold algae", "wet copper", "stale rain"],
        "detail": ["Ripples move against the direction of the draft.", "Rusty watermarks climb higher than a person.", "A chain descends into water too dark to see through.", "A drowned market token glints below the surface."],
        "transition": "the slap of distant water",
    },
    {
        "id": "ironroot_mines",
        "name": "Ironroot Mines",
        "center": (20, 14),
        "prefixes": "Ironroot Pickscarred Orevein Timbered Rustdeep Black".split(),
        "nouns": "mine drift shaft tramway dig face foundry-cut".split(),
        "walls": ["timbered mine supports", "iron-red stone", "raw pick-cut walls", "glittering ore seams"],
        "floor": ["coal grit", "broken rail ties", "loose shale", "powdered hematite"],
        "air": ["iron dust", "old sweat", "lamp oil", "stone under pressure"],
        "detail": ["A mine cart wheel turns by itself, one notch at a time.", "Warning marks are gouged in three different alphabets.", "A support beam groans whenever the air shifts.", "Red water beads along the ceiling like blood."],
        "transition": "a metallic ringing through stone",
    },
    {
        "id": "sootfall_forges",
        "name": "Sootfall Forges",
        "center": (31, 8),
        "prefixes": "Sootfall Ember Ashen Bellows Charcoal Furnace".split(),
        "nouns": "forge kiln anvil-room clinker pit smelter".split(),
        "walls": ["blackened firebrick", "runnels of cooled slag", "soot-caked arches", "heat-cracked stone"],
        "floor": ["warm ash", "slag pebbles", "scorched grates", "charcoal dust"],
        "air": ["old smoke", "hot iron", "sulfur", "dry ash"],
        "detail": ["A dead furnace ticks as if cooling from a recent blaze.", "Hammer marks scar the floor in rhythmic arcs.", "Orange light leaks from cracks with no visible flame.", "A broken bellows exhales whenever nobody is looking."],
        "transition": "a dry breath of furnace heat",
    },
    {
        "id": "bone_orchard",
        "name": "Bone Orchard",
        "center": (17, 33),
        "prefixes": "Bone Pale Ivory Marrow Ossified Thorn".split(),
        "nouns": "orchard ossuary grove charnel walk reliquary".split(),
        "walls": ["rib-like buttresses", "polished bone mosaics", "white thorn roots", "skull-set niches"],
        "floor": ["bone chips", "grey petals", "powdered lime", "thin root tangles"],
        "air": ["dry chalk", "funeral flowers", "cold incense", "old linen"],
        "detail": ["Finger-bone branches tap softly against the ceiling.", "A pale fruit hangs just out of reach, shaped like a tiny skull.", "Names are carved into every larger bone.", "The floor crunches even when you stand still."],
        "transition": "a chalk-dry floral scent",
    },
    {
        "id": "mirror_archive",
        "name": "Mirror Archive",
        "center": (28, 27),
        "prefixes": "Mirror Glass Scriptorium Silvered Indexed Silent".split(),
        "nouns": "archive reading-room index hall stacks lectern".split(),
        "walls": ["mirror tiles", "dark bookcases", "silver-inlaid shelves", "polished black glass"],
        "floor": ["checkerboard marble", "paper scraps", "cracked glass", "ink-stained tile"],
        "air": ["dry paper", "silver polish", "old ink", "ozone after a spell"],
        "detail": ["Reflections show the room as it was before it fell to ruin.", "Pages turn somewhere beyond the shelves.", "A mirror briefly shows a different exit than the real one.", "Every label has been rewritten by a different hand."],
        "transition": "the whisper of turning pages",
    },
    {
        "id": "saltglass_wastes",
        "name": "Saltglass Wastes",
        "center": (42, 20),
        "prefixes": "Saltglass White Shattered Prism Briny Crystal".split(),
        "nouns": "waste flat lens cavern mirage cut".split(),
        "walls": ["translucent salt crystal", "knife-edged glass seams", "white mineral crust", "prismatic fracture planes"],
        "floor": ["crunching salt", "glass grit", "dry mineral plates", "mirror-bright shards"],
        "air": ["salt wind", "dry lightning", "bleached stone", "sharp mineral dust"],
        "detail": ["The room flashes with colors from no visible light source.", "Your shadow breaks into several jagged copies.", "Salt crystals have grown around an abandoned pack.", "A mirage of open sky ripples across the ceiling."],
        "transition": "a sting of salt on the tongue",
    },
    {
        "id": "storm_chasm",
        "name": "Storm Chasm",
        "center": (35, 39),
        "prefixes": "Stormlit Thunder Blackwind Split Skyless".split(),
        "nouns": "chasm bridge ledge vault rift overlook".split(),
        "walls": ["split basalt", "copper lightning rods", "wind-carved stone", "cliff faces lost in dark"],
        "floor": ["narrow ledges", "shaking bridge planks", "storm-slick rock", "loose black gravel"],
        "air": ["charged rain", "ozone", "cold wind", "wet stone"],
        "detail": ["Lightning flickers upward from the depths.", "A rope bridge hums like a plucked string.", "Thunder arrives before the flash.", "Coins and bones lie wedged in cracks where travelers slipped."],
        "transition": "distant thunder underfoot",
    },
    {
        "id": "dragon_vault_approach",
        "name": "Dragon Vault Approach",
        "center": (47, 47),
        "prefixes": "Dragon Crowned Gilded Hoard Embergold Final".split(),
        "nouns": "approach treasury stair vault antechamber throneway".split(),
        "walls": ["gold-veined obsidian", "scale-patterned masonry", "molten-looking black stone", "claw-scored pillars"],
        "floor": ["warm black marble", "scattered coin dust", "scale-shaped tiles", "old scorch marks"],
        "air": ["hot gold", "ancient smoke", "dry reptile musk", "sun-warmed stone"],
        "detail": ["A low vibration passes through every coin and tooth in the room.", "The walls are scarred by claws larger than swords.", "Gold dust gathers in footprints before vanishing.", "A carved dragon eye follows movement near the exits."],
        "transition": "the warm smell of a hoard",
    },
]

DIRECTIONS = {
    (0, -1): "north",
    (1, 0): "east",
    (0, 1): "south",
    (-1, 0): "west",
}


def attr(obj, key, default=None):
    try:
        value = obj.attributes.get(key, default=default)
        return value if value is not None else default
    except Exception:
        return default


def room_queryset():
    entrance = ObjectDB.objects.get(db_key="vast dungeon", db_location__db_key="Limbo")
    first_id = entrance.db_destination_id
    last_id = first_id + WIDTH * HEIGHT - 1
    return ObjectDB.objects.filter(id__gte=first_id, id__lte=last_id, db_typeclass_path="typeclasses.rooms.Room").order_by("id")


def bulk_link(field_name, pairs, batch_size=5000):
    field = ObjectDB._meta.get_field(field_name)
    through = field.remote_field.through
    source = field.m2m_field_name() + "_id"
    target = field.m2m_reverse_field_name() + "_id"
    rows = [through(**{source: obj_id, target: target_id}) for obj_id, target_id in pairs]
    through.objects.bulk_create(rows, batch_size=batch_size, ignore_conflicts=True)


def replace_room_attrs(room_ids, attr_specs, batch_size=5000):
    """Replace biome/description attrs for rooms in bulk.

    attr_specs is [(object_id, key, value), ...].
    """
    field = ObjectDB._meta.get_field("db_attributes")
    through = field.remote_field.through
    source = field.m2m_field_name() + "_id"
    target = field.m2m_reverse_field_name() + "_id"
    existing_attr_ids = list(
        through.objects.filter(
            **{f"{source}__in": room_ids},
            **{f"{target}__db_key__in": ["desc", "biome", "biome_id"]},
        ).values_list(target, flat=True)
    )
    if existing_attr_ids:
        through.objects.filter(**{f"{target}__in": existing_attr_ids}).delete()
        Attribute.objects.filter(id__in=existing_attr_ids).delete()
    attrs = [Attribute(db_key=key, db_value=value, db_model="objectdb") for _, key, value in attr_specs]
    Attribute.objects.bulk_create(attrs, batch_size=batch_size)
    bulk_link("db_attributes", [(obj_id, attr.id) for (obj_id, _, _), attr in zip(attr_specs, attrs)], batch_size)


def biome_for(x, y):
    # Mild deterministic distortion keeps borders organic while preserving connected regions.
    best = None
    for biome in BIOMES:
        cx, cy = biome["center"]
        wobble = ((x * 17 + y * 31 + len(biome["id"]) * 13) % 11) - 5
        score = (x - cx) ** 2 + (y - cy) ** 2 + wobble * 4
        if best is None or score < best[0]:
            best = (score, biome)
    return best[1]


def room_name(x, y, landmark):
    if landmark:
        return None
    biome = biome_for(x, y)
    rng = random.Random(f"room-name:{x}:{y}:{biome['id']}")
    return f"{rng.choice(biome['prefixes'])} {rng.choice(biome['nouns'])} [{x},{y}]"


def transition_lines(x, y, biome):
    lines = []
    for (dx, dy), direction in DIRECTIONS.items():
        nx, ny = x + dx, y + dy
        if not (0 <= nx < WIDTH and 0 <= ny < HEIGHT):
            continue
        other = biome_for(nx, ny)
        if other["id"] != biome["id"]:
            lines.append(f"To the {direction}, {other['transition']} hints at the {other['name']}.")
    return lines[:2]


def room_desc(x, y, landmark=False, landmark_name=None):
    biome = biome_for(x, y)
    rng = random.Random(f"room-desc:{x}:{y}:{biome['id']}")
    depth = x + y
    danger = min(10, 1 + depth // max(1, (WIDTH + HEIGHT) // 10))
    parts = [
        f"This chamber belongs to the {biome['name']}, a connected biome of the LLM dungeon.",
        f"{rng.choice(biome['walls']).capitalize()} enclose {rng.choice(biome['floor'])}, and the air carries {rng.choice(biome['air'])}.",
        rng.choice(biome["detail"]),
    ]
    if landmark:
        parts.append(f"This is {landmark_name or 'a major landmark'}, a navigation anchor where the character of the biome is unmistakable.")
    parts.extend(transition_lines(x, y, biome))
    if x == 0 or y == 0 or x == WIDTH - 1 or y == HEIGHT - 1:
        parts.append("At the dungeon's edge, the outer foundation wall interrupts the biome like a hard border on an old game map.")
    parts.append(f"A scratched survey mark still reads sector {x:02d}-{y:02d}, depth {depth}, danger {danger}.")
    return " ".join(parts)


def main():
    rooms = list(room_queryset())
    room_ids = [room.id for room in rooms]
    attr_specs = []
    rename_rooms = []
    updated = 0
    for room in rooms:
        coord = attr(room, "coord")
        if not coord or len(coord) != 2:
            continue
        x, y = int(coord[0]), int(coord[1])
        landmark = bool(room.tags.has("landmark", category="worldgen"))
        biome = biome_for(x, y)
        new_name = room_name(x, y, landmark)
        if new_name and room.db_key != new_name:
            room.db_key = new_name
            rename_rooms.append(room)
        attr_specs.extend(
            [
                (room.id, "biome", biome["name"]),
                (room.id, "biome_id", biome["id"]),
                (room.id, "desc", room_desc(x, y, landmark, room.key if landmark else None)),
            ]
        )
        updated += 1
    if rename_rooms:
        ObjectDB.objects.bulk_update(rename_rooms, ["db_key"], batch_size=1000)
    replace_room_attrs(room_ids, attr_specs)
    print(f"updated_rooms={updated}")
    print("biomes=" + ", ".join(b["name"] for b in BIOMES))


if __name__ == "__main__":
    main()
