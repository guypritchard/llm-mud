import json
import hashlib
import os
import time
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


DATA_DIR = Path(os.environ.get("OVERSEER_DATA_DIR", "/data"))
STATIC_DIR = Path(os.environ.get("OVERSEER_STATIC_DIR", "/app/static"))
INGEST_TOKEN = os.environ.get("OVERSEER_INGEST_TOKEN", "")
STATE_PATH = DATA_DIR / "state.json"
WORLD_PATH = DATA_DIR / "world.json"
AGENT_EVENTS_DIR = DATA_DIR / "agent-events"
MAX_RECENT_EVENTS = 500
MAX_AGENT_PATH = 2000
MAX_AGENT_JOURNAL = 1200
MAX_AGENT_RECENT_EVENTS = 500
DEFAULT_AGENT_EVENT_LIMIT = 1000
MAX_AGENT_EVENT_LIMIT = 5000
STREAM_POLL_SECONDS = 0.5
IDLE_AFTER_SECONDS = int(os.environ.get("OVERSEER_IDLE_AFTER_SECONDS", "120"))
TIMEOUT_AFTER_SECONDS = int(os.environ.get("OVERSEER_TIMEOUT_AFTER_SECONDS", "600"))


def now():
    return int(time.time())


def stable_int(value):
    return int(hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:12], 16)


def agent_avatar(agent):
    seed = f"{agent.get('id')}|{agent.get('name')}|{agent.get('model')}"
    n = stable_int(seed)
    hue = n % 360
    glyphs = "dragon helm sword shield torch raven moon crown key skull".split()
    return {"seed": seed, "color": f"hsl({hue} 82% 62%)", "glyph": glyphs[n % len(glyphs)], "sigil": f"{n % 256:02x}{(n // 256) % 256:02x}{(n // 65536) % 256:02x}"}


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError:
        return default


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def safe_agent_filename(agent_id):
    digest = hashlib.sha256(str(agent_id).encode("utf-8")).hexdigest()[:16]
    stem = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(agent_id))[:80] or "unknown"
    return f"{stem}-{digest}.jsonl"


def append_agent_event_log(agent_id, event):
    AGENT_EVENTS_DIR.mkdir(parents=True, exist_ok=True)
    path = AGENT_EVENTS_DIR / safe_agent_filename(agent_id)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, separators=(",", ":")) + "\n")


def load_agent_events(agent_id, limit=DEFAULT_AGENT_EVENT_LIMIT):
    try:
        limit = int(limit or DEFAULT_AGENT_EVENT_LIMIT)
    except (TypeError, ValueError):
        limit = DEFAULT_AGENT_EVENT_LIMIT
    limit = max(1, min(MAX_AGENT_EVENT_LIMIT, limit))
    path = AGENT_EVENTS_DIR / safe_agent_filename(agent_id)
    events = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
                if len(events) > limit:
                    del events[: len(events) - limit]
    except FileNotFoundError:
        return []
    return events[-limit:]


def empty_state():
    return {
        "updated_at": now(),
        "agents": {},
        "room_stats": {},
        "routes": {},
        "room_snapshots": {},
        "recent_events": [],
        "totals": {
            "events": 0,
            "moves": 0,
            "deaths": 0,
            "pickups": 0,
            "lost": 0,
            "combats": 0,
        },
    }


def last_move_at(agent):
    if agent.get("last_move_at"):
        return int(agent["last_move_at"])
    path = agent.get("path") or []
    for step in reversed(path):
        if step.get("action"):
            return int(step.get("ts") or 0)
    return int(agent.get("updated_at") or 0)


def enrich_agent(agent):
    agent = dict(agent)
    if "events" in agent:
        agent["recent_events"] = agent.get("events", [])[-20:]
        agent.pop("events", None)
    ts = now()
    move_at = last_move_at(agent)
    seen_at = int(agent.get("last_seen_at") or agent.get("updated_at") or move_at or 0)
    idle_seconds = max(0, ts - (move_at or seen_at or ts))
    agent["last_move_at"] = move_at or None
    agent["last_seen_at"] = seen_at or None
    agent["avatar"] = agent.get("avatar") or agent_avatar(agent)
    agent["idle_seconds"] = idle_seconds
    if agent.get("status") == "dead":
        agent["display_status"] = "dead"
        agent["on_map"] = True
    elif idle_seconds >= TIMEOUT_AFTER_SECONDS:
        agent["display_status"] = "timed_out"
        agent["on_map"] = False
    elif idle_seconds >= IDLE_AFTER_SECONDS:
        agent["display_status"] = "idle"
        agent["on_map"] = True
    else:
        agent["display_status"] = "active"
        agent["on_map"] = True
    return agent


def rank_agents(agents):
    ranked = sorted(
        agents,
        key=lambda a: (
            int(a.get("gold") or 0),
            int(a.get("unique_rooms_visited") or 0),
            int(a.get("rooms_visited") or 0),
            int(a.get("last_move_at") or 0),
        ),
        reverse=True,
    )
    return [dict(agent, rank=i + 1) for i, agent in enumerate(ranked)]


def public_state():
    world = load_json(WORLD_PATH, {"rooms": [], "summary": {}})
    state = load_json(STATE_PATH, empty_state())
    agents = [enrich_agent(agent) for agent in state.get("agents", {}).values()]
    return {
        "ok": True,
        "generated_at": now(),
        "idle_after_seconds": IDLE_AFTER_SECONDS,
        "timeout_after_seconds": TIMEOUT_AFTER_SECONDS,
        "world_summary": world.get("summary", {}),
        "agents": agents,
        "rankings": rank_agents(agents),
        "room_stats": state.get("room_stats", {}),
        "room_snapshots": state.get("room_snapshots", {}),
        "routes": state.get("routes", {}),
        "recent_events": state.get("recent_events", [])[-MAX_RECENT_EVENTS:],
        "totals": state.get("totals", {}),
    }


def room_id_from_event(event):
    room_id = event.get("room_id") or event.get("to_room_id")
    return str(room_id) if room_id is not None else None


def room_snapshot(event):
    data = {}
    for key in ("room_id", "room_key", "coord", "danger", "depth", "biome", "biome_id", "landmark", "desc", "exits", "water_source", "creatures", "treasures", "gear", "rpg"):
        if key in event:
            data[key] = event[key]
    return data


def update_room_snapshot(state, event):
    room_id = room_id_from_event(event)
    if not room_id:
        return
    snapshot = room_snapshot(event)
    if not snapshot:
        return
    snapshot["updated_at"] = event.get("ts") or now()
    state.setdefault("room_snapshots", {}).setdefault(room_id, {}).update(snapshot)


def event_journal_entry(event):
    event_type = event.get("type", "event")
    room = event.get("room_key") or event.get("room_id") or "an unknown room"
    action = event.get("action") or event.get("command")
    result = event.get("result")
    title = event_type.replace("_", " ").title()
    if event_type == "agent_spawn":
        text = f"Entered the dungeon at {room}."
    elif event_type == "move":
        text = f"Moved {action or 'onward'} into {room}."
    elif event_type == "observe":
        text = f"Surveyed {room}."
    elif event_type == "pickup":
        text = f"Collected {event.get('item') or 'something valuable'} in {room}."
    elif event_type == "combat":
        target = event.get("target") or "an opponent"
        text = f"Faced {target} in {room}; outcome: {result or 'unknown'}."
    elif event_type == "death":
        killer = event.get("killer")
        if killer:
            text = f"Fell in {room}, killed by {killer}."
        else:
            text = f"Died in {room}."
    elif event_type == "lost":
        text = f"Tried {action or 'a direction'} from {room}, but found no passage."
    elif event_type == "survival":
        text = f"Managed survival in {room}: {result or action or 'endured'}."
    elif event_type == "gear":
        text = f"Adjusted gear in {room}: {action or 'equipment changed'}."
    elif event_type == "talk":
        target = event.get("target") or "someone in the room"
        text = f"Spoke with {target} in {room}: {event.get('dialogue') or 'the exchange was quiet.'}"
    elif event_type == "quiz":
        reward = event.get("reward_gold")
        text = f"Answered a room riddle in {room}; result: {result or 'unknown'}{f', reward: {reward} gold' if reward else ''}."
    elif event_type == "narration":
        text = event.get("text") or f"Recorded a personal note in {room}."
    elif event_type == "action":
        target = event.get("target") or event.get("direction")
        detail = f" toward {target}" if target else ""
        outcome = f"; {result}" if result else ""
        text = f"Attempted {action or 'an action'}{detail} in {room}{outcome}."
    else:
        text = f"{title} at {room}."
    return {
        "ts": event.get("ts") or now(),
        "type": event_type,
        "title": title,
        "text": text,
        "room_id": room_id_from_event(event),
        "room_key": event.get("room_key"),
        "action": action,
        "result": result,
    }


def append_agent_journal(agent, event):
    journal = agent.setdefault("journal", [])
    journal.append(event_journal_entry(event))
    del journal[:-MAX_AGENT_JOURNAL]


def append_agent_recent_event(agent, event):
    events = agent.setdefault("events", [])
    events.append(event)
    del events[:-MAX_AGENT_RECENT_EVENTS]
    agent["event_count"] = int(agent.get("event_count") or 0) + 1


def bump_room(room_stats, room_id, field, amount=1):
    if not room_id:
        return
    stat = room_stats.setdefault(str(room_id), {})
    stat[field] = int(stat.get(field, 0)) + amount
    stat["last_event_at"] = now()


def apply_event(state, event):
    event = dict(event)
    event.setdefault("ts", now())
    event_type = event.get("type", "action")
    agent_id = str(event.get("agent_id") or event.get("agent") or "unknown")
    agents = state.setdefault("agents", {})
    room_stats = state.setdefault("room_stats", {})
    totals = state.setdefault("totals", {})

    totals["events"] = int(totals.get("events", 0)) + 1
    update_room_snapshot(state, event)

    agent = agents.setdefault(
        agent_id,
        {
            "id": agent_id,
            "name": event.get("agent_name") or agent_id,
            "model": event.get("model") or "unknown",
            "status": "active",
            "hp": event.get("hp"),
            "gold": event.get("gold", 0),
            "deaths": 0,
            "rooms_visited": 0,
            "unique_rooms_visited": 0,
            "visited_room_ids": [],
            "path": [],
            "last_action": None,
            "updated_at": event["ts"],
        },
    )

    if event.get("agent_name"):
        agent["name"] = event["agent_name"]
    if event.get("model"):
        agent["model"] = event["model"]
    if "hp" in event:
        agent["hp"] = event["hp"]
    for vital in ("hunger", "thirst", "water", "rations"):
        if vital in event:
            agent[vital] = event[vital]
    if "gold" in event:
        agent["gold"] = event["gold"]
    for key in ("avatar", "inventory", "equipped"):
        if key in event:
            agent[key] = event[key]
    if "status" in event:
        agent["status"] = event["status"]
    agent["last_seen_at"] = event["ts"]
    append_agent_recent_event(agent, event)
    append_agent_journal(agent, event)
    append_agent_event_log(agent_id, event)

    if event_type in ("agent_spawn", "observe", "move"):
        room_id = room_id_from_event(event)
        if room_id:
            agent.update(room_snapshot(event))
            agent["room_id"] = room_id
            agent["updated_at"] = event["ts"]
            agent["rooms_visited"] = int(agent.get("rooms_visited", 0)) + 1
            visited = agent.setdefault("visited_room_ids", [])
            if room_id not in visited:
                visited.append(room_id)
            agent["unique_rooms_visited"] = len(set(visited))
            path = agent.setdefault("path", [])
            path.append({"room_id": room_id, "room_key": event.get("room_key"), "coord": event.get("coord"), "ts": event["ts"], "action": event.get("action")})
            del path[:-MAX_AGENT_PATH]
            bump_room(room_stats, room_id, "visits")
            if event_type == "move":
                agent["last_move_at"] = event["ts"]
                agent["last_action"] = event.get("action")
            elif event_type == "agent_spawn":
                agent["last_move_at"] = event["ts"]

    if event_type == "move":
        totals["moves"] = int(totals.get("moves", 0)) + 1
        from_room = event.get("from_room_id")
        to_room = event.get("to_room_id") or event.get("room_id")
        if from_room is not None and to_room is not None:
            key = f"{from_room}->{to_room}"
            routes = state.setdefault("routes", {})
            routes[key] = int(routes.get(key, 0)) + 1

    if event_type == "action":
        agent["last_action"] = event.get("action") or event.get("command")
        rid = room_id_from_event(event)
        bump_room(room_stats, rid, "actions")

    if event_type == "death":
        totals["deaths"] = int(totals.get("deaths", 0)) + 1
        agent["deaths"] = int(agent.get("deaths", 0)) + 1
        agent["status"] = "dead"
        bump_room(room_stats, room_id_from_event(event), "deaths")

    if event_type == "lost":
        totals["lost"] = int(totals.get("lost", 0)) + 1
        bump_room(room_stats, room_id_from_event(event), "lost")

    if event_type == "pickup":
        totals["pickups"] = int(totals.get("pickups", 0)) + 1
        bump_room(room_stats, room_id_from_event(event), "pickups")

    if event_type == "combat":
        totals["combats"] = int(totals.get("combats", 0)) + 1
        bump_room(room_stats, room_id_from_event(event), "combats")

    state.setdefault("recent_events", []).append(event)
    del state["recent_events"][:-MAX_RECENT_EVENTS]
    state["updated_at"] = now()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}")

    def send_json(self, status, data):
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_stream_event(self, event, data):
        body = f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode("utf-8")
        self.wfile.write(body)
        self.wfile.flush()

    def stream_state(self):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        last_mtime = None
        last_heartbeat = 0
        while True:
            try:
                try:
                    mtime = STATE_PATH.stat().st_mtime_ns
                except FileNotFoundError:
                    mtime = 0
                if mtime != last_mtime:
                    self.send_stream_event("state", public_state())
                    last_mtime = mtime
                    last_heartbeat = now()
                elif now() - last_heartbeat >= 15:
                    self.send_stream_event("state", public_state())
                    last_heartbeat = now()
                time.sleep(STREAM_POLL_SECONDS)
            except (BrokenPipeError, ConnectionResetError):
                return

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/agents/") and parsed.path.endswith("/events"):
            agent_id = unquote(parsed.path[len("/api/agents/") : -len("/events")])
            query = parse_qs(parsed.query)
            limit = query.get("limit", [DEFAULT_AGENT_EVENT_LIMIT])[0]
            self.send_json(HTTPStatus.OK, {"ok": True, "agent_id": agent_id, "events": load_agent_events(agent_id, limit)})
            return
        if parsed.path == "/api/world":
            self.send_json(HTTPStatus.OK, load_json(WORLD_PATH, {"ok": False, "rooms": [], "summary": {}}))
            return
        if parsed.path == "/api/state":
            self.send_json(HTTPStatus.OK, public_state())
            return
        if parsed.path == "/api/stream":
            self.stream_state()
            return
        if parsed.path == "/api/status":
            self.send_json(HTTPStatus.OK, {"ok": True, "service": "llm-mud-overseer", "realtime": "sse", "stream": "/api/stream", "ts": now()})
            return
        if parsed.path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/events":
            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})
            return
        auth = self.headers.get("Authorization", "")
        if INGEST_TOKEN and auth != f"Bearer {INGEST_TOKEN}":
            self.send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "unauthorized"})
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_json"})
            return
        events = payload if isinstance(payload, list) else [payload]
        state = load_json(STATE_PATH, empty_state())
        for event in events:
            if isinstance(event, dict):
                apply_event(state, event)
        write_json(STATE_PATH, state)
        self.send_json(HTTPStatus.OK, {"ok": True, "accepted": len(events), "state": public_state()})


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    AGENT_EVENTS_DIR.mkdir(parents=True, exist_ok=True)
    if not STATE_PATH.exists():
        write_json(STATE_PATH, empty_state())
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"LLM MUD overseer listening on :{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
