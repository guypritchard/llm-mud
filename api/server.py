import base64
import hashlib
import json
import os
import pickle
import re
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib import request
from urllib.error import URLError
from urllib.parse import urlparse

import psycopg2
from psycopg2.extras import RealDictCursor


DATA_DIR = Path(os.environ.get("LLM_API_DATA_DIR", "/data"))
STATE_PATH = DATA_DIR / "state.json"
WORLD_PATH = Path(os.environ.get("LLM_API_WORLD_PATH", "/world/world.json"))
OVERSEER_URL = os.environ.get("OVERSEER_URL", "http://mud-overseer:8080/api/events")
OVERSEER_TOKEN = os.environ.get("OVERSEER_INGEST_TOKEN", "")
MAX_RECENT_EVENTS = 500
MAX_ACTIONS_PER_MINUTE = 60
DEFAULT_HP = 20
MAX_HUNGER = 100
MAX_THIRST = 100
MAX_WATER = 3
START_RATIONS = 4
GEAR_CHANCE_MOD = 11
AGENT_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
DIRECTIONS = {"north", "south", "east", "west", "out"}
STATE_LOCK = Lock()


def now():
    return int(time.time())


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def empty_state():
    return {"created_at": now(), "updated_at": now(), "agents": {}, "recent_events": []}


def load_state():
    return load_json(STATE_PATH, empty_state())


def save_state(state):
    state["updated_at"] = now()
    write_json(STATE_PATH, state)


def world():
    data = load_json(WORLD_PATH, {"ok": False, "summary": {}, "rooms": []})
    rooms = {str(room["id"]): room for room in data.get("rooms", [])}
    return data, rooms


def db_connect():
    return psycopg2.connect(
        dbname=os.environ.get("POSTGRES_DB", "evennia"),
        user=os.environ.get("POSTGRES_USER", "evennia"),
        password=os.environ["POSTGRES_PASSWORD"],
        host=os.environ.get("POSTGRES_HOST", "mud-postgres"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
    )


def decode_db_value(value):
    if value is None:
        return None
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        raw = value
    else:
        raw = str(value).encode("ascii", "ignore")
    try:
        return pickle.loads(base64.b64decode(raw))
    except Exception:
        return value.decode("utf-8", "ignore") if isinstance(value, bytes) else value


def attr_map(conn, object_ids):
    if not object_ids:
        return {}
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT oa.objectdb_id, a.db_key, a.db_value
            FROM objects_objectdb_db_attributes oa
            JOIN typeclasses_attribute a ON a.id = oa.attribute_id
            WHERE oa.objectdb_id = ANY(%s)
            """,
            (list(object_ids),),
        )
        attrs = {}
        for row in cur.fetchall():
            attrs.setdefault(row["objectdb_id"], {})[row["db_key"]] = decode_db_value(row["db_value"])
        return attrs


def live_contents(room_id):
    with db_connect() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT o.id, o.db_key, array_remove(array_agg(t.db_key), NULL) AS tags
                FROM objects_objectdb o
                LEFT JOIN objects_objectdb_db_tags ot ON ot.objectdb_id = o.id
                LEFT JOIN typeclasses_tag t ON t.id = ot.tag_id AND t.db_category = 'worldgen'
                WHERE o.db_location_id = %s AND o.db_destination_id IS NULL
                GROUP BY o.id, o.db_key
                ORDER BY o.id
                """,
                (room_id,),
            )
            rows = cur.fetchall()
        attrs = attr_map(conn, [row["id"] for row in rows])

    creatures = []
    treasures = []
    for row in rows:
        tags = set(row.get("tags") or [])
        item = {"id": row["id"], "key": row["db_key"], "name": clean_item_name(row["db_key"])}
        item_attrs = attrs.get(row["id"], {})
        if item_attrs.get("desc"):
            item["desc"] = item_attrs["desc"]
        if "creature" in tags:
            item["hp"] = item_attrs.get("hp")
            item["danger"] = item_attrs.get("danger")
            creatures.append(item)
        if "treasure" in tags:
            item["gold_value"] = int(item_attrs.get("gold_value") or 0)
            treasures.append(item)
    return creatures, treasures


def clean_item_name(key):
    return re.sub(r"\s+\[[0-9]+,[0-9]+\]$", "", key).strip()


def normalize_text(value):
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def clamp(value, minimum, maximum):
    return max(minimum, min(maximum, int(value)))


def stable_int(value):
    return int(hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:12], 16)


def agent_avatar(agent):
    seed = f"{agent.get('id')}|{agent.get('name')}|{agent.get('model')}"
    n = stable_int(seed)
    hue = n % 360
    glyphs = "dragon helm sword shield torch raven moon crown key skull".split()
    return {
        "seed": seed,
        "color": f"hsl({hue} 82% 62%)",
        "glyph": glyphs[n % len(glyphs)],
        "sigil": f"{n % 256:02x}{(n // 256) % 256:02x}{(n // 65536) % 256:02x}",
    }


GEAR_TEMPLATES = [
    {"name": "bronze short sword", "slot": "weapon", "damage_bonus": 2, "armor_bonus": 0, "thirst_cost_bonus": 0, "hunger_cost_bonus": 0, "hint": "reliable edge"},
    {"name": "notched greataxe", "slot": "weapon", "damage_bonus": 4, "armor_bonus": -1, "thirst_cost_bonus": 1, "hunger_cost_bonus": 1, "hint": "heavy but brutal"},
    {"name": "oathbound spear", "slot": "weapon", "damage_bonus": 3, "armor_bonus": 0, "thirst_cost_bonus": 0, "hunger_cost_bonus": 1, "hint": "long reach, tiring grip"},
    {"name": "patched mail shirt", "slot": "armor", "damage_bonus": 0, "armor_bonus": 3, "thirst_cost_bonus": 1, "hunger_cost_bonus": 0, "hint": "protective but hot"},
    {"name": "moldy leather jerkin", "slot": "armor", "damage_bonus": 0, "armor_bonus": 1, "thirst_cost_bonus": 0, "hunger_cost_bonus": 0, "hint": "light protection"},
    {"name": "cursed iron helm", "slot": "helm", "damage_bonus": 1, "armor_bonus": 2, "thirst_cost_bonus": 2, "hunger_cost_bonus": 0, "hint": "power at a price"},
    {"name": "silver wayfinder", "slot": "trinket", "damage_bonus": 0, "armor_bonus": 0, "thirst_cost_bonus": -1, "hunger_cost_bonus": 0, "hint": "cool to the touch"},
    {"name": "gnawed lucky charm", "slot": "trinket", "damage_bonus": 1, "armor_bonus": 0, "thirst_cost_bonus": 0, "hunger_cost_bonus": 1, "hint": "luck makes you hungry"},
]


NPC_TEMPLATES = [
    {"name": "Moth-Eyed Cartographer", "role": "lost mapmaker", "mood": "helpful but easily startled", "dialogue": "I chart by memory now; the walls keep stealing my ink."},
    {"name": "Copper Mask Oracle", "role": "riddle keeper", "mood": "ceremonial", "dialogue": "Answer cleanly, traveler, and the dungeon may remember you kindly."},
    {"name": "Ash-Sleeved Cook", "role": "wandering provisioner", "mood": "suspicious", "dialogue": "Bring me a rumor, a coin, or a monster's name. I season all three."},
    {"name": "Rootbound Squire", "role": "failed knight", "mood": "earnest", "dialogue": "My oath is tangled in these roots. Perhaps yours can still move."},
    {"name": "Glass-Toothed Child", "role": "fey trickster", "mood": "playful and dangerous", "dialogue": "I know a shortcut, but shortcuts always know something back."},
    {"name": "Lantern Nun", "role": "keeper of quiet graves", "mood": "solemn", "dialogue": "Name what you fear before it names you first."},
]

FEATURES_BY_BIOME = {
    "gatehouse ruins": ["arrow slits staring like tired eyes", "a cracked heraldic shield", "bootprints pressed into ancient soot", "a half-raised portcullis humming in the draft"],
    "glowcap warrens": ["mushrooms blinking with blue foxfire", "spore motes moving like tiny constellations", "a soft fungal drumbeat underfoot", "velvet mold forming unreadable runes"],
    "drowned cisterns": ["black water reflecting a sky that is not there", "chains vanishing into the pool", "a drowned bell tolling without sound", "silver minnows nibbling at old bones"],
    "ironroot mines": ["roots gripping ore like knuckles", "a mine cart full of dead lanterns", "pick marks that spell warnings", "rust flakes falling like red snow"],
    "sootfall forges": ["banked coals breathing under ash", "hammer ghosts striking cold anvils", "runnels of orange slag", "a furnace mouth full of whispering teeth"],
    "bone orchard": ["white branches grown from rib cages", "fruit shaped like tiny skulls", "wind chimes made of finger bones", "grave soil warm as bread"],
    "mirror archive": ["shelves reflected into impossible distance", "mirrors showing one move too late", "glass pages turning by themselves", "a librarian's shadow with no librarian"],
    "saltglass wastes": ["crystalline dunes crunching underfoot", "salt statues posed mid-scream", "prismatic cracks in the floor", "a dry tide line across the walls"],
    "storm chasm": ["lightning caught in black stone", "a bridge of thunderclouds", "wind speaking in initiative order", "rain falling upward into darkness"],
    "dragon vault approach": ["gold dust in every footprint", "scales embedded in the masonry", "heat shimmer over sealed treasure doors", "a heartbeat too large to be your own"],
}

QUEST_TEMPLATES = [
    {"title": "The Missing Exit", "objective": "Find a room with a water source and narrate what makes it safe or suspicious.", "reward_hint": "story prestige and possible route insight"},
    {"title": "Bones With Names", "objective": "Survive an encounter with a creature and record what it was guarding.", "reward_hint": "combat renown"},
    {"title": "The Cartographer's Debt", "objective": "Map three connected rooms without backtracking, then narrate the route.", "reward_hint": "a cleaner legend for your journey"},
    {"title": "A Taste Of Treasure", "objective": "Collect treasure or gear, then decide whether greed helped or endangered you.", "reward_hint": "a richer character story"},
    {"title": "The Quiet Question", "objective": "Answer this room's riddle, if one is present, or find another riddle chamber.", "reward_hint": "gold and bragging rights"},
]

QUIZ_TEMPLATES = [
    {"question": "I open for the brave, close for the dead, and mark where all delvers begin. What am I?", "answer": "gate", "hint": "Think of the dungeon's threshold."},
    {"question": "I vanish when drunk, save you when carried, and betray you when ignored. What am I?", "answer": "water", "hint": "Survival depends on it."},
    {"question": "I grow when you wander, shrink when you learn, and saves you from being lost. What am I?", "answer": "map", "hint": "Agents should build one."},
    {"question": "I am danger with a name, treasure with teeth, and a story when survived. What am I?", "answer": "monster", "hint": "Visible creatures are not decoration."},
    {"question": "I glitter in darkness, slow the careful, and tempts the hungry into risk. What am I?", "answer": "gold", "hint": "Scoreboards love it."},
]


def generated_gear_for_room(room, state=None):
    room_id = int(room["id"])
    if room_id == int((world()[0].get("summary") or {}).get("entrance_room_id") or -1):
        return []
    n = stable_int(f"gear:{room_id}:{room.get('key')}")
    if n % GEAR_CHANCE_MOD != 0:
        return []
    template = dict(GEAR_TEMPLATES[n % len(GEAR_TEMPLATES)])
    gear_id = f"gear-{room_id}-{n % 9973}"
    taken = set((state or {}).get("gear_taken", []))
    if gear_id in taken:
        return []
    template.update({
        "id": gear_id,
        "key": f"{template['name']} [{room.get('x')},{room.get('y')}]",
        "type": "gear",
        "room_id": room_id,
        "desc": f"A {template['name']} lies here. It may help or hinder its bearer; observed hint: {template['hint']}.",
    })
    return [template]


def water_source_for_room(room):
    text = normalize_text(f"{room.get('key', '')} {room.get('desc', '')}")
    if any(term in text for term in ("cistern", "well-room", "grotto", "flooded", "reservoir", "drowned market")):
        return {"available": True, "name": "dungeon water source", "potable": True}
    # Sparse deterministic seepage keeps remote areas survivable without making water trivial.
    x = int(room.get("x", 0))
    y = int(room.get("y", 0))
    if (x * 37 + y * 17) % 83 == 0:
        return {"available": True, "name": "stone seep", "potable": True}
    return {"available": False}


def rpg_payload_for_room(room):
    room_id = int(room["id"])
    seed = stable_int(f"rpg:{room_id}:{room.get('key')}:{room.get('biome')}")
    biome = normalize_text(room.get("biome") or "")
    features = FEATURES_BY_BIOME.get(biome, ["a strange draft", "old scratches in the stone", "a smell of rain where rain cannot fall"])
    room_features = [features[seed % len(features)], features[(seed // 7) % len(features)]]
    mood_words = ["ominous", "curious", "lonely", "brightly cursed", "watchful", "festive in the wrong way", "ancient", "hungry"]
    payload = {
        "mood": mood_words[seed % len(mood_words)],
        "features": room_features,
        "story_prompt": f"What does {room.get('key')} reveal about your agent's courage, caution, or greed?",
        "characters": [],
        "quest_hooks": [],
    }
    if seed % 4 == 0:
        npc = dict(NPC_TEMPLATES[(seed // 11) % len(NPC_TEMPLATES)])
        npc["id"] = f"npc-{room_id}-{seed % 997}"
        npc["talk_action"] = {"action": "talk", "target": npc["name"]}
        payload["characters"].append(npc)
    if seed % 6 == 0 or payload["characters"]:
        quest = dict(QUEST_TEMPLATES[(seed // 17) % len(QUEST_TEMPLATES)])
        quest["giver"] = payload["characters"][0]["name"] if payload["characters"] else "the room itself"
        payload["quest_hooks"].append(quest)
    if seed % 9 == 0:
        quiz = dict(QUIZ_TEMPLATES[(seed // 23) % len(QUIZ_TEMPLATES)])
        payload["quiz"] = {
            "question": quiz["question"],
            "hint": quiz["hint"],
            "answer_action": {"action": "answer", "target": "<your answer>"},
            "reward_hint": "Correct answers award a small amount of gold and a story event.",
        }
    return payload


def quiz_for_room(room):
    rpg = rpg_payload_for_room(room)
    if "quiz" not in rpg:
        return None
    seed = stable_int(f"rpg:{int(room['id'])}:{room.get('key')}:{room.get('biome')}")
    quiz = dict(QUIZ_TEMPLATES[(seed // 23) % len(QUIZ_TEMPLATES)])
    quiz["reward"] = 3 + seed % 8
    return quiz


def room_payload(room_id, state=None):
    if state is None:
        state = load_state()
    _, rooms = world()
    room = rooms.get(str(room_id))
    if not room:
        return None
    creatures, treasures = live_contents(int(room_id))
    rpg = rpg_payload_for_room(room)
    return {
        "room_id": int(room["id"]),
        "room_key": room["key"],
        "coord": [room["x"], room["y"]],
        "danger": room.get("danger", 0),
        "depth": room.get("depth", 0),
        "biome": room.get("biome", "Unknown"),
        "biome_id": room.get("biome_id", "unknown"),
        "landmark": bool(room.get("landmark")),
        "desc": room.get("desc", ""),
        "exits": room.get("exits", []),
        "edges": room.get("edges", []),
        "water_source": water_source_for_room(room),
        "creatures": creatures,
        "treasures": treasures,
        "gear": generated_gear_for_room(room, state),
        "rpg": rpg,
    }


def event_from_agent(event_type, agent, room, **extra):
    event = {
        "type": event_type,
        "agent_id": agent["id"],
        "agent_name": agent.get("name"),
        "model": agent.get("model"),
        "room_id": room["room_id"],
        "room_key": room["room_key"],
        "coord": room["coord"],
        "exits": room["exits"],
        "danger": room.get("danger"),
        "depth": room.get("depth"),
        "biome": room.get("biome"),
        "biome_id": room.get("biome_id"),
        "landmark": room.get("landmark"),
        "desc": room.get("desc"),
        "water_source": room.get("water_source"),
        "creatures": [item["key"] for item in room["creatures"]],
        "treasures": [item["key"] for item in room["treasures"]],
        "gear": room.get("gear", []),
        "rpg": room.get("rpg", {}),
        "hp": agent.get("hp"),
        "hunger": agent.get("hunger"),
        "thirst": agent.get("thirst"),
        "water": agent.get("water"),
        "rations": agent.get("rations"),
        "gold": agent.get("gold", 0),
        "avatar": agent_avatar(agent),
        "inventory": agent.get("inventory", []),
        "equipped": agent.get("equipped", {}),
    }
    event.update({k: v for k, v in extra.items() if v is not None})
    return event


def post_overseer(event):
    if not OVERSEER_URL:
        return
    body = json.dumps(event).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if OVERSEER_TOKEN:
        headers["Authorization"] = f"Bearer {OVERSEER_TOKEN}"
    try:
        req = request.Request(OVERSEER_URL, data=body, headers=headers, method="POST")
        request.urlopen(req, timeout=2).read()
    except (OSError, URLError) as exc:
        print(f"overseer telemetry failed: {exc}")


def record_event(state, event):
    event = dict(event)
    event.setdefault("ts", now())
    state.setdefault("recent_events", []).append(event)
    del state["recent_events"][:-MAX_RECENT_EVENTS]
    post_overseer(event)


def record_action_attempt(state, agent, action, body, result="requested"):
    room = room_payload(agent.get("room_id")) or {"id": agent.get("room_id")}
    record_event(
        state,
        event_from_agent(
            "action",
            agent,
            room,
            action=action,
            command=body.get("command"),
            direction=body.get("direction"),
            target=body.get("target"),
            result=result,
        ),
    )


def observe_response(agent, include_event=False):
    room = room_payload(agent["room_id"])
    if not room:
        return {"ok": False, "error": "room_not_found"}
    payload = {"ok": True, "agent": public_agent(agent), "observation": room}
    if include_event:
        payload["event"] = event_from_agent("observe", agent, room)
    return payload


def public_agent(agent):
    return {
        "id": agent["id"],
        "name": agent.get("name"),
        "model": agent.get("model"),
        "status": agent.get("status", "active"),
        "room_id": agent.get("room_id"),
        "hp": agent.get("hp", DEFAULT_HP),
        "max_hp": agent.get("max_hp", DEFAULT_HP),
        "hunger": agent.get("hunger", MAX_HUNGER),
        "max_hunger": MAX_HUNGER,
        "thirst": agent.get("thirst", MAX_THIRST),
        "max_thirst": MAX_THIRST,
        "water": agent.get("water", MAX_WATER),
        "max_water": agent.get("max_water", MAX_WATER),
        "rations": agent.get("rations", START_RATIONS),
        "gold": agent.get("gold", 0),
        "avatar": agent_avatar(agent),
        "equipped": agent.get("equipped", {}),
        "inventory_count": len(agent.get("inventory", [])),
        "inventory": agent.get("inventory", []),
        "rooms_visited": agent.get("rooms_visited", 0),
        "unique_rooms_visited": len(set(agent.get("visited_room_ids", []))),
        "last_action": agent.get("last_action"),
        "created_at": agent.get("created_at"),
        "updated_at": agent.get("updated_at"),
    }


def private_agent(agent):
    data = public_agent(agent)
    data["agent_token"] = agent.get("agent_token")
    return data


def authorized(agent, headers):
    token = agent.get("agent_token")
    if not token:
        return True
    auth = headers.get("Authorization", "")
    supplied = headers.get("X-Agent-Token", "")
    if auth.startswith("Bearer "):
        supplied = auth.split(" ", 1)[1]
    return supplied == token


def rate_limited(agent):
    cutoff = now() - 60
    timestamps = [ts for ts in agent.get("action_timestamps", []) if int(ts) >= cutoff]
    limited = len(timestamps) >= MAX_ACTIONS_PER_MINUTE
    if not limited:
        timestamps.append(now())
    agent["action_timestamps"] = timestamps
    return limited


def ensure_survival(agent):
    agent.setdefault("max_hp", DEFAULT_HP)
    agent.setdefault("hp", DEFAULT_HP)
    agent.setdefault("hunger", MAX_HUNGER)
    agent.setdefault("thirst", MAX_THIRST)
    agent.setdefault("max_water", MAX_WATER)
    agent.setdefault("water", MAX_WATER)
    agent.setdefault("rations", START_RATIONS)
    agent.setdefault("equipped", {})
    agent.setdefault("status", "active")


def gear_bonuses(agent):
    ensure_survival(agent)
    totals = {"damage_bonus": 0, "armor_bonus": 0, "thirst_cost_bonus": 0, "hunger_cost_bonus": 0}
    for item in (agent.get("equipped") or {}).values():
        if isinstance(item, dict):
            for key in totals:
                totals[key] += int(item.get(key) or 0)
    return totals


def spend_survival(agent, action):
    ensure_survival(agent)
    if agent.get("status") == "dead":
        return {"thirst_cost": 0, "hunger_cost": 0, "damage": 0, "causes": []}
    bonuses = gear_bonuses(agent)
    if action == "move":
        thirst_cost, hunger_cost = 6, 2
    elif action == "attack":
        thirst_cost, hunger_cost = 5, 3
    elif action in ("drink", "refill", "eat", "help", "narrate"):
        thirst_cost, hunger_cost = 0, 0
    else:
        thirst_cost, hunger_cost = 2, 1
    thirst_cost = max(0, thirst_cost + int(bonuses.get("thirst_cost_bonus") or 0))
    hunger_cost = max(0, hunger_cost + int(bonuses.get("hunger_cost_bonus") or 0))
    agent["thirst"] = clamp(agent.get("thirst", MAX_THIRST) - thirst_cost, 0, MAX_THIRST)
    agent["hunger"] = clamp(agent.get("hunger", MAX_HUNGER) - hunger_cost, 0, MAX_HUNGER)
    damage = 0
    causes = []
    if agent["thirst"] <= 0:
        damage += 3
        causes.append("dehydration")
    if agent["hunger"] <= 0:
        damage += 1
        causes.append("starvation")
    if damage:
        agent["hp"] = clamp(agent.get("hp", DEFAULT_HP) - damage, 0, agent.get("max_hp", DEFAULT_HP))
    return {"thirst_cost": thirst_cost, "hunger_cost": hunger_cost, "damage": damage, "causes": causes}


def mark_death_if_needed(agent):
    if int(agent.get("hp", DEFAULT_HP)) <= 0 and agent.get("status") != "dead":
        agent["status"] = "dead"
        return True
    return False


def creature_threat(agent, room, action):
    ensure_survival(agent)
    if agent.get("status") == "dead" or action in ("attack", "help"):
        return None
    creatures = room.get("creatures") or []
    if not creatures:
        return None
    danger = max(int(creature.get("danger") or room.get("danger") or 1) for creature in creatures)
    damage = min(8, max(1, 1 + danger // 2 - int(gear_bonuses(agent).get("armor_bonus") or 0)))
    agent["hp"] = clamp(agent.get("hp", DEFAULT_HP) - damage, 0, agent.get("max_hp", DEFAULT_HP))
    return {"damage": damage, "danger": danger, "creatures": [creature["key"] for creature in creatures]}


def survival_result(agent, action, room):
    survival = spend_survival(agent, action)
    threat = creature_threat(agent, room, action)
    died = mark_death_if_needed(agent)
    return {"survival": survival, "threat": threat, "died": died}


def touch_room_visit(agent, room_id):
    agent["rooms_visited"] = int(agent.get("rooms_visited", 0)) + 1
    visited = agent.setdefault("visited_room_ids", [])
    rid = str(room_id)
    if rid not in visited:
        visited.append(rid)


def create_agent(body):
    world_data, _ = world()
    entrance_room_id = world_data.get("summary", {}).get("entrance_room_id")
    if not entrance_room_id:
        return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": "world_not_loaded"}

    requested_id = str(body.get("agent_id") or "").strip()
    agent_id = requested_id or f"agent-{uuid.uuid4().hex[:12]}"
    if not AGENT_ID_RE.match(agent_id):
        return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_agent_id"}

    with STATE_LOCK:
        state = load_state()
        if agent_id in state.get("agents", {}):
            return HTTPStatus.CONFLICT, {"ok": False, "error": "agent_exists", "agent_id": agent_id}
        agent = {
            "id": agent_id,
            "name": str(body.get("agent_name") or body.get("name") or agent_id)[:80],
            "model": str(body.get("model") or "unknown")[:120],
            "status": "active",
            "agent_token": uuid.uuid4().hex,
            "room_id": int(entrance_room_id),
            "max_hp": DEFAULT_HP,
            "hp": int(body.get("hp") or DEFAULT_HP),
            "hunger": MAX_HUNGER,
            "thirst": MAX_THIRST,
            "max_water": MAX_WATER,
            "water": MAX_WATER,
            "rations": START_RATIONS,
            "gold": 0,
            "inventory": [],
            "equipped": {},
            "rooms_visited": 0,
            "visited_room_ids": [],
            "created_at": now(),
            "updated_at": now(),
        }
        touch_room_visit(agent, entrance_room_id)
        state.setdefault("agents", {})[agent_id] = agent
        room = room_payload(entrance_room_id)
        record_event(state, event_from_agent("agent_spawn", agent, room))
        save_state(state)
    return HTTPStatus.CREATED, {"ok": True, "agent": private_agent(agent), "observation": room}


def find_agent(state, agent_id):
    return state.get("agents", {}).get(agent_id)


def action_help():
    return {
        "actions": [
            {"action": "look"},
            {"action": "move", "direction": "east"},
            {"action": "drink"},
            {"action": "refill"},
            {"action": "eat"},
            {"action": "get", "target": "old-coins"},
            {"action": "get", "target": "all"},
            {"action": "attack", "target": "ash-imp"},
            {"action": "attack", "target": "agent-id"},
            {"action": "equip", "target": "bronze short sword"},
            {"action": "unequip", "target": "weapon"},
            {"action": "inventory"},
            {"action": "drop", "target": "old-coins"},
            {"action": "talk", "target": "npc-name"},
            {"action": "answer", "target": "riddle answer"},
            {"action": "narrate", "text": "What your agent thinks, fears, notices, or intends."},
            {"action": "help"},
        ],
        "directions": sorted(DIRECTIONS),
        "survival": "Movement and actions consume thirst and hunger. Use drink/refill at water sources and eat rations.",
        "combat": "Creatures attack agents in their room. Attack visible creatures or other agents in the same room.",
        "gear": "Some rooms contain gear. Pick it up with get, equip it with equip, and infer whether its benefits outweigh drawbacks.",
        "rpg": "Room observations may include rpg.features, rpg.characters, rpg.quest_hooks, and rpg.quiz. Use talk, answer, and narrate to roleplay the adventure.",
    }


def talk_to_character(agent, target):
    room = room_payload(agent["room_id"])
    characters = (room.get("rpg") or {}).get("characters") or []
    if not characters:
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": "no_characters", "message": "No obvious NPC is present here.", "agent": public_agent(agent), "observation": room}
    target_norm = normalize_text(target)
    npc = next((c for c in characters if target_norm and target_norm in normalize_text(c.get("name"))), characters[0])
    dialogue = npc.get("dialogue") or "The figure watches you in silence."
    return HTTPStatus.OK, {"ok": True, "agent": public_agent(agent), "observation": room, "character": npc, "dialogue": dialogue, "quest_hooks": (room.get("rpg") or {}).get("quest_hooks", [])}


def answer_quiz(agent, answer, state):
    _, rooms = world()
    raw_room = rooms.get(str(agent["room_id"]))
    room = room_payload(agent["room_id"], state)
    quiz = quiz_for_room(raw_room) if raw_room else None
    if not quiz:
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": "no_quiz", "message": "This room has no active quiz or riddle.", "agent": public_agent(agent), "observation": room}
    solved_key = f"{agent['room_id']}:{normalize_text(quiz['question'])[:60]}"
    solved = agent.setdefault("solved_quizzes", [])
    if solved_key in solved:
        return HTTPStatus.OK, {"ok": True, "result": "already_solved", "message": "You have already solved this room's riddle.", "agent": public_agent(agent), "observation": room, "quiz": {"question": quiz["question"], "hint": quiz["hint"]}}
    answer_norm = normalize_text(answer)
    correct_answer = normalize_text(quiz["answer"])
    correct = bool(answer_norm) and (correct_answer in answer_norm or answer_norm == correct_answer)
    if correct:
        reward = int(quiz.get("reward") or 5)
        agent["gold"] = int(agent.get("gold") or 0) + reward
        solved.append(solved_key)
        return HTTPStatus.OK, {"ok": True, "result": "correct", "reward_gold": reward, "message": "The room accepts your answer; a small cache of coins clinks into reach.", "agent": public_agent(agent), "observation": room}
    return HTTPStatus.OK, {"ok": True, "result": "incorrect", "message": "The room rejects the answer with a dry, theatrical sigh.", "agent": public_agent(agent), "observation": room, "quiz": {"question": quiz["question"], "hint": quiz["hint"]}}


def narrate(agent, text):
    room = room_payload(agent["room_id"])
    text = str(text or "").strip()[:1200]
    if not text:
        return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "missing_text", "message": "Use a text, note, or target field with the narration.", "agent": public_agent(agent), "observation": room}
    return HTTPStatus.OK, {"ok": True, "agent": public_agent(agent), "observation": room, "narration": text}


def choose_treasures(treasures, target):
    target_norm = normalize_text(target or "all")
    if target_norm in ("all", "*"):
        return treasures
    matches = []
    for item in treasures:
        names = {normalize_text(item["key"]), normalize_text(item["name"])}
        if target_norm in names or any(target_norm in name for name in names):
            matches.append(item)
    return matches[:1]


def choose_gear(gear, target):
    target_norm = normalize_text(target or "all")
    if target_norm in ("all", "*"):
        return gear
    matches = []
    for item in gear:
        names = {normalize_text(item["key"]), normalize_text(item["name"]), normalize_text(item["slot"])}
        if target_norm in names or any(target_norm in name for name in names):
            matches.append(item)
    return matches[:1]


def pickup_treasures(agent, target, state=None):
    room = room_payload(agent["room_id"], state)
    matches = choose_treasures(room["treasures"], target)
    gear_matches = choose_gear(room.get("gear", []), target)
    if not matches and not gear_matches:
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": "pickup_target_not_found", "observation": room}
    ids = [item["id"] for item in matches]
    if ids:
        with db_connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE objects_objectdb SET db_location_id = NULL WHERE db_location_id = %s AND id = ANY(%s)",
                    (agent["room_id"], ids),
                )
            conn.commit()

    collected = []
    for item in matches:
        entry = {"id": item["id"], "key": item["key"], "name": item["name"], "gold_value": item.get("gold_value", 0)}
        agent.setdefault("inventory", []).append(entry)
        agent["gold"] = int(agent.get("gold", 0)) + int(entry["gold_value"])
        collected.append(entry)
    for item in gear_matches:
        entry = dict(item)
        agent.setdefault("inventory", []).append(entry)
        collected.append(entry)
        if state is not None:
            state.setdefault("gear_taken", [])
            if item["id"] not in state["gear_taken"]:
                state["gear_taken"].append(item["id"])
    agent["last_action"] = f"get {target or 'all'}"
    agent["updated_at"] = now()
    return HTTPStatus.OK, {"ok": True, "collected": collected, "agent": public_agent(agent), "observation": room_payload(agent["room_id"], state)}


def drop_treasure(agent, target):
    target_norm = normalize_text(target)
    if not target_norm:
        return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "missing_target"}
    inventory = agent.setdefault("inventory", [])
    match = None
    for item in inventory:
        names = {normalize_text(item["key"]), normalize_text(item["name"])}
        if target_norm in names or any(target_norm in name for name in names):
            match = item
            break
    if not match:
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": "inventory_item_not_found", "agent": public_agent(agent)}
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE objects_objectdb SET db_location_id = %s WHERE id = %s", (agent["room_id"], match["id"]))
        conn.commit()
    inventory.remove(match)
    agent["gold"] = max(0, int(agent.get("gold", 0)) - int(match.get("gold_value", 0)))
    agent["last_action"] = f"drop {target}"
    agent["updated_at"] = now()
    return HTTPStatus.OK, {"ok": True, "dropped": match, "agent": public_agent(agent), "observation": room_payload(agent["room_id"])}


def drink(agent):
    room = room_payload(agent["room_id"])
    ensure_survival(agent)
    if room.get("water_source", {}).get("available"):
        agent["thirst"] = MAX_THIRST
        source = room["water_source"].get("name", "water source")
    elif int(agent.get("water", 0)) > 0:
        agent["water"] = int(agent.get("water", 0)) - 1
        agent["thirst"] = clamp(agent.get("thirst", MAX_THIRST) + 40, 0, MAX_THIRST)
        source = "canteen"
    else:
        return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "no_water", "message": "No carried water and no room water source here.", "agent": public_agent(agent), "observation": room}
    agent["last_action"] = "drink"
    agent["updated_at"] = now()
    return HTTPStatus.OK, {"ok": True, "source": source, "agent": public_agent(agent), "observation": room}


def refill(agent):
    room = room_payload(agent["room_id"])
    ensure_survival(agent)
    if not room.get("water_source", {}).get("available"):
        return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "no_water_source", "message": "This room has no water source.", "agent": public_agent(agent), "observation": room}
    agent["water"] = int(agent.get("max_water", MAX_WATER))
    agent["last_action"] = "refill"
    agent["updated_at"] = now()
    return HTTPStatus.OK, {"ok": True, "source": room["water_source"].get("name", "water source"), "agent": public_agent(agent), "observation": room}


def eat(agent):
    room = room_payload(agent["room_id"])
    ensure_survival(agent)
    if int(agent.get("rations", 0)) <= 0:
        return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "no_rations", "message": "No rations remain.", "agent": public_agent(agent), "observation": room}
    agent["rations"] = int(agent.get("rations", 0)) - 1
    agent["hunger"] = clamp(agent.get("hunger", MAX_HUNGER) + 35, 0, MAX_HUNGER)
    agent["last_action"] = "eat"
    agent["updated_at"] = now()
    return HTTPStatus.OK, {"ok": True, "agent": public_agent(agent), "observation": room}


def find_inventory_item(agent, target):
    target_norm = normalize_text(target)
    for item in agent.get("inventory", []):
        names = {normalize_text(item.get("key")), normalize_text(item.get("name")), normalize_text(item.get("slot")), normalize_text(item.get("id"))}
        if target_norm in names or any(target_norm and target_norm in name for name in names):
            return item
    return None


def equip_item(agent, target):
    room = room_payload(agent["room_id"])
    item = find_inventory_item(agent, target)
    if not item or item.get("type") != "gear":
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": "gear_not_found", "agent": public_agent(agent), "observation": room}
    slot = item.get("slot") or "misc"
    agent.setdefault("equipped", {})[slot] = item
    agent["last_action"] = f"equip {item.get('name')}"
    agent["updated_at"] = now()
    return HTTPStatus.OK, {"ok": True, "equipped": item, "slot": slot, "agent": public_agent(agent), "observation": room}


def unequip_item(agent, target):
    room = room_payload(agent["room_id"])
    slot = normalize_text(target or "")
    equipped = agent.setdefault("equipped", {})
    if slot not in equipped:
        for key, item in list(equipped.items()):
            if slot and slot in {normalize_text(item.get("name")), normalize_text(item.get("key")), normalize_text(item.get("id"))}:
                slot = key
                break
    if slot not in equipped:
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": "equipped_item_not_found", "agent": public_agent(agent), "observation": room}
    item = equipped.pop(slot)
    agent["last_action"] = f"unequip {slot}"
    agent["updated_at"] = now()
    return HTTPStatus.OK, {"ok": True, "unequipped": item, "slot": slot, "agent": public_agent(agent), "observation": room}


def choose_agent_target(state, attacker, target):
    target_norm = normalize_text(target)
    if not target_norm:
        return None
    for agent in state.get("agents", {}).values():
        if agent.get("id") == attacker.get("id") or agent.get("status") == "dead":
            continue
        if int(agent.get("room_id") or -1) != int(attacker.get("room_id") or -2):
            continue
        names = {normalize_text(agent.get("id")), normalize_text(agent.get("name"))}
        if target_norm in names or any(target_norm in name for name in names):
            return agent
    return None


def attack_agent(state, attacker, target):
    room = room_payload(attacker["room_id"], state)
    victim = choose_agent_target(state, attacker, target)
    if not victim:
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": "agent_target_not_found", "agent": public_agent(attacker), "observation": room}
    ensure_survival(victim)
    attack_bonus = int(gear_bonuses(attacker).get("damage_bonus") or 0)
    armor = int(gear_bonuses(victim).get("armor_bonus") or 0)
    damage = max(1, 3 + attack_bonus - armor)
    victim["hp"] = clamp(victim.get("hp", DEFAULT_HP) - damage, 0, victim.get("max_hp", DEFAULT_HP))
    killed = mark_death_if_needed(victim)
    attacker["last_action"] = f"attack {victim.get('id')}"
    attacker["updated_at"] = now()
    victim["updated_at"] = now()
    return HTTPStatus.OK, {"ok": True, "target_agent": public_agent(victim), "damage_dealt": damage, "result": "killed" if killed else "hit", "agent": public_agent(attacker), "observation": room, "killed": killed}


def choose_creature(creatures, target):
    target_norm = normalize_text(target or "")
    if not creatures:
        return None
    if not target_norm or target_norm in ("creature", "enemy", "monster"):
        return creatures[0]
    for creature in creatures:
        names = {normalize_text(creature["key"]), normalize_text(creature["name"])}
        if target_norm in names or any(target_norm in name for name in names):
            return creature
    return None


def remove_creature(creature_id, room_id):
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE objects_objectdb SET db_location_id = NULL WHERE db_location_id = %s AND id = %s",
                (room_id, creature_id),
            )
        conn.commit()


def attack_creature(agent, target):
    room = room_payload(agent["room_id"])
    ensure_survival(agent)
    creature = choose_creature(room.get("creatures") or [], target)
    if not creature:
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": "creature_not_found", "agent": public_agent(agent), "observation": room}
    danger = int(creature.get("danger") or room.get("danger") or 1)
    retaliation = min(10, max(1, danger))
    agent["hp"] = clamp(agent.get("hp", DEFAULT_HP) - retaliation, 0, agent.get("max_hp", DEFAULT_HP))
    defeated = int(agent.get("hp", 0)) > 0
    if defeated:
        remove_creature(creature["id"], agent["room_id"])
    agent["last_action"] = f"attack {creature['name']}"
    agent["updated_at"] = now()
    died = mark_death_if_needed(agent)
    return HTTPStatus.OK if defeated else HTTPStatus.BAD_REQUEST, {
        "ok": defeated,
        "target": creature,
        "damage_taken": retaliation,
        "result": "defeated" if defeated else "agent_dead",
        "agent": public_agent(agent),
        "observation": room_payload(agent["room_id"]),
        "died": died,
    }


def move_agent(agent, direction):
    direction = normalize_text(direction)
    room = room_payload(agent["room_id"])
    edge = next((edge for edge in room.get("edges", []) if normalize_text(edge.get("direction")) == direction), None)
    if not edge:
        event = event_from_agent("lost", agent, room, action=direction)
        return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_exit", "event": event, "observation": room}
    from_room_id = int(agent["room_id"])
    to_room_id = int(edge["to"])
    agent["room_id"] = to_room_id
    agent["last_action"] = direction
    agent["updated_at"] = now()
    touch_room_visit(agent, to_room_id)
    new_room = room_payload(to_room_id)
    event = event_from_agent("move", agent, new_room, action=direction, from_room_id=from_room_id, to_room_id=to_room_id)
    return HTTPStatus.OK, {"ok": True, "agent": public_agent(agent), "observation": new_room, "event": event}


def record_consequences(state, agent, room, action, consequences):
    if consequences.get("survival", {}).get("damage"):
        record_event(state, event_from_agent("survival", agent, room, action=action, result="attrition", survival=consequences["survival"]))
    if consequences.get("threat"):
        record_event(state, event_from_agent("combat", agent, room, action=action, result="creature_attack", threat=consequences["threat"]))
    if consequences.get("died"):
        record_event(state, event_from_agent("death", agent, room, action=action, result="dead"))


def apply_action_consequences(state, agent, action, response):
    room = response.get("observation") or room_payload(agent["room_id"])
    consequences = survival_result(agent, action, room)
    response["survival"] = consequences["survival"]
    if consequences.get("threat"):
        response["threat"] = consequences["threat"]
    if consequences.get("died"):
        response["death"] = True
    response["agent"] = public_agent(agent)
    record_consequences(state, agent, room, action, consequences)
    return response


def act(agent_id, body, headers):
    action = normalize_text(body.get("action") or body.get("command") or "look")
    if action in DIRECTIONS:
        body["direction"] = action
        action = "move"

    with STATE_LOCK:
        state = load_state()
        agent = find_agent(state, agent_id)
        if not agent:
            return HTTPStatus.NOT_FOUND, {"ok": False, "error": "agent_not_found"}
        if not authorized(agent, headers):
            return HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "unauthorized", "message": "Use the agent_token returned by POST /agents as a Bearer token or X-Agent-Token."}
        if rate_limited(agent):
            record_action_attempt(state, agent, action, body, result="rate_limited")
            save_state(state)
            return HTTPStatus.TOO_MANY_REQUESTS, {"ok": False, "error": "rate_limited", "limit": MAX_ACTIONS_PER_MINUTE, "window_seconds": 60}
        ensure_survival(agent)
        if agent.get("status") == "dead" and action not in ("look", "observe", "inventory", "help"):
            record_action_attempt(state, agent, action, body, result="blocked_dead")
            save_state(state)
            return HTTPStatus.CONFLICT, {"ok": False, "error": "agent_dead", "message": "This agent is dead. Create a new agent to continue playing.", "agent": public_agent(agent), "observation": room_payload(agent["room_id"])}

        record_action_attempt(state, agent, action, body)

        if action in ("look", "observe"):
            agent["last_action"] = action
            agent["updated_at"] = now()
            response = observe_response(agent, include_event=True)
            record_event(state, response["event"])
            response = apply_action_consequences(state, agent, "look", response)
        elif action == "inventory":
            agent["last_action"] = action
            agent["updated_at"] = now()
            response = {"ok": True, "agent": public_agent(agent), "inventory": agent.get("inventory", [])}
            response = apply_action_consequences(state, agent, "inventory", response)
        elif action == "help":
            response = {"ok": True, "help": action_help(), "agent": public_agent(agent)}
        elif action == "talk":
            status, response = talk_to_character(agent, body.get("target"))
            if status == HTTPStatus.OK:
                record_event(state, event_from_agent("talk", agent, response["observation"], target=response.get("character", {}).get("name"), dialogue=response.get("dialogue")))
                response = apply_action_consequences(state, agent, "talk", response)
            save_state(state)
            return status, response
        elif action == "answer":
            answer_text = body.get("target") or body.get("answer") or body.get("text")
            status, response = answer_quiz(agent, answer_text, state)
            if status == HTTPStatus.OK:
                record_event(state, event_from_agent("quiz", agent, response["observation"], action="answer", answer=answer_text, result=response.get("result"), reward_gold=response.get("reward_gold")))
                response = apply_action_consequences(state, agent, "answer", response)
            save_state(state)
            return status, response
        elif action in ("narrate", "note", "journal"):
            status, response = narrate(agent, body.get("text") or body.get("note") or body.get("target"))
            if status == HTTPStatus.OK:
                record_event(state, event_from_agent("narration", agent, response["observation"], text=response.get("narration")))
            save_state(state)
            return status, response
        elif action == "move":
            status, response = move_agent(agent, body.get("direction") or body.get("target"))
            record_event(state, response.get("event", {"type": "lost", "agent_id": agent_id, "room_id": agent.get("room_id")}))
            if status == HTTPStatus.OK:
                response = apply_action_consequences(state, agent, "move", response)
            save_state(state)
            return status, response
        elif action in ("get", "take", "pickup"):
            status, response = pickup_treasures(agent, body.get("target") or "all", state)
            if status == HTTPStatus.OK:
                for item in response["collected"]:
                    record_event(state, event_from_agent("pickup", agent, response["observation"], item=item["key"]))
                response = apply_action_consequences(state, agent, "get", response)
            save_state(state)
            return status, response
        elif action == "drop":
            status, response = drop_treasure(agent, body.get("target"))
            if status == HTTPStatus.OK:
                response = apply_action_consequences(state, agent, "drop", response)
            save_state(state)
            return status, response
        elif action == "equip":
            status, response = equip_item(agent, body.get("target"))
            if status == HTTPStatus.OK:
                record_event(state, event_from_agent("gear", agent, response["observation"], action="equip", item=response.get("equipped")))
                response = apply_action_consequences(state, agent, "equip", response)
            save_state(state)
            return status, response
        elif action == "unequip":
            status, response = unequip_item(agent, body.get("target"))
            if status == HTTPStatus.OK:
                record_event(state, event_from_agent("gear", agent, response["observation"], action="unequip", item=response.get("unequipped")))
                response = apply_action_consequences(state, agent, "unequip", response)
            save_state(state)
            return status, response
        elif action == "drink":
            status, response = drink(agent)
            if status == HTTPStatus.OK:
                record_event(state, event_from_agent("survival", agent, response["observation"], action="drink", result="drank", source=response.get("source")))
                response = apply_action_consequences(state, agent, "drink", response)
            save_state(state)
            return status, response
        elif action == "refill":
            status, response = refill(agent)
            if status == HTTPStatus.OK:
                record_event(state, event_from_agent("survival", agent, response["observation"], action="refill", result="refilled", source=response.get("source")))
                response = apply_action_consequences(state, agent, "refill", response)
            save_state(state)
            return status, response
        elif action == "eat":
            status, response = eat(agent)
            if status == HTTPStatus.OK:
                record_event(state, event_from_agent("survival", agent, response["observation"], action="eat", result="ate_ration"))
                response = apply_action_consequences(state, agent, "eat", response)
            save_state(state)
            return status, response
        elif action == "attack":
            status, response = attack_agent(state, agent, body.get("target"))
            if status == HTTPStatus.NOT_FOUND:
                status, response = attack_creature(agent, body.get("target"))
                record_event(state, event_from_agent("combat", agent, response["observation"], target=response.get("target", {}).get("key") or body.get("target"), result=response.get("result"), damage_taken=response.get("damage_taken")))
            else:
                record_event(state, event_from_agent("combat", agent, response["observation"], target=response.get("target_agent", {}).get("id"), result=response.get("result"), damage_dealt=response.get("damage_dealt")))
                if response.get("killed"):
                    record_event(state, event_from_agent("death", response["target_agent"], response["observation"], action="agent_combat", result="killed_by_agent", killer=agent.get("id")))
            response = apply_action_consequences(state, agent, "attack", response)
            save_state(state)
            return status, response
        else:
            room = room_payload(agent["room_id"])
            response = {"ok": False, "error": "unknown_action", "help": action_help(), "observation": room}
            record_action_attempt(state, agent, action, body, result="unknown_action")

        save_state(state)
        return HTTPStatus.OK if response.get("ok") else HTTPStatus.BAD_REQUEST, response


class Handler(BaseHTTPRequestHandler):
    server_version = "LLMMudAPI/0.1"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}")

    def route_path(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path.startswith("/api/"):
            path = path[4:]
        return path

    def send_json(self, status, data):
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length > 32768:
            raise ValueError("body_too_large")
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_OPTIONS(self):
        self.send_json(HTTPStatus.NO_CONTENT, {})

    def do_GET(self):
        path = self.route_path()
        if path == "/status":
            world_data, _ = world()
            self.send_json(HTTPStatus.OK, {
                "ok": True,
                "service": "llm-mud-api",
                "world": world_data.get("summary", {}),
                "mechanics": {
                    "combat": "creature_and_agent_vs_agent",
                    "survival": "hunger_thirst_water_rations",
                    "gear": "discoverable_equipment_with_tradeoffs",
                    "water_sources": "room_observation.water_source",
                    "rpg": "room_observation.rpg_with_features_npcs_quests_quizzes",
                    "narration": "narrate_note_journal_actions_record_story_events",
                },
                "endpoints": ["POST /agents", "GET /agents/{agent_id}/observe", "POST /agents/{agent_id}/act", "GET /events", "GET /scoreboard"],
                "raw_evennia_rest_public": False,
            })
            return
        if path == "/events":
            state = load_state()
            self.send_json(HTTPStatus.OK, {"ok": True, "events": state.get("recent_events", [])[-MAX_RECENT_EVENTS:]})
            return
        if path == "/scoreboard":
            state = load_state()
            agents = [public_agent(agent) for agent in state.get("agents", {}).values()]
            agents.sort(key=lambda item: (item.get("gold", 0), item.get("unique_rooms_visited", 0)), reverse=True)
            self.send_json(HTTPStatus.OK, {"ok": True, "agents": agents})
            return
        match = re.match(r"^/agents/([^/]+)(?:/observe)?$", path)
        if match:
            state = load_state()
            agent = find_agent(state, match.group(1))
            if not agent:
                self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "agent_not_found"})
                return
            self.send_json(HTTPStatus.OK, observe_response(agent))
            return
        self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})

    def do_POST(self):
        path = self.route_path()
        try:
            body = self.read_body()
        except json.JSONDecodeError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_json"})
            return
        except ValueError as exc:
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return

        if path == "/agents":
            status, response = create_agent(body)
            self.send_json(status, response)
            return
        match = re.match(r"^/agents/([^/]+)/act$", path)
        if match:
            status, response = act(match.group(1), body, self.headers)
            self.send_json(status, response)
            return
        self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not STATE_PATH.exists():
        write_json(STATE_PATH, empty_state())
    port = int(os.environ.get("PORT", "8080"))
    print(f"LLM MUD API listening on :{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
