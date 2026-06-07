import random
import re
import socket
import time
from pathlib import Path


def env_value(key):
    for line in Path('/srv/sites/mud/.env').read_text().splitlines():
        if line.startswith(key + '='):
            return line.split('=', 1)[1]
    raise SystemExit('Missing ' + key)


USER = env_value('EVENNIA_SUPERUSER_USERNAME')
PASSWORD = env_value('EVENNIA_SUPERUSER_PASSWORD')
ANSI_RE = re.compile(rb'\x1b\[[0-9;?]*[ -/]*[@-~]')
EXIT_RE = re.compile(r'Exits?: ([^\n\r]+)')
REVERSE = {'north': 'south', 'south': 'north', 'east': 'west', 'west': 'east'}


def clean(data):
    out = bytearray()
    i = 0
    while i < len(data):
        b = data[i]
        if b == 255:
            i += 3
            continue
        if b == 0:
            i += 1
            continue
        out.append(b)
        i += 1
    return ANSI_RE.sub(b'', bytes(out)).decode('utf-8', 'ignore').replace(PASSWORD, '[redacted]')


def recv_for(sock, seconds=1.0):
    end = time.time() + seconds
    chunks = []
    sock.setblocking(False)
    while time.time() < end:
        try:
            chunk = sock.recv(65535)
            if chunk:
                chunks.append(chunk)
            else:
                break
        except BlockingIOError:
            time.sleep(0.04)
    return clean(b''.join(chunks)).strip()


def command(sock, cmd, wait=1.0):
    sock.sendall((cmd + '\n').encode())
    return recv_for(sock, wait)


def parse_exits(text):
    match = EXIT_RE.search(text)
    if not match:
        return []
    raw = match.group(1).strip().rstrip('.')
    raw = raw.replace(' and ', ', ')
    return [part.strip() for part in raw.split(',') if part.strip()]


def first_line(text):
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith('['):
            return line
    return ''


def main():
    rng = random.Random('llm-mud-play-probe')
    last_move = None
    rooms_seen = []
    pickups = []

    with socket.create_connection(('127.0.0.1', 4000), timeout=10) as sock:
        recv_for(sock, 0.8)
        print(command(sock, 'connect ' + USER + ' ' + PASSWORD, 1.2))
        print('--- home ---')
        print(command(sock, 'home', 1.0))
        print('--- enter dungeon ---')
        entered = command(sock, 'vast dungeon', 1.0)
        print(entered)
        rooms_seen.append(first_line(entered))
        current = entered

        for step in range(1, 31):
            get_result = command(sock, 'get all', 0.6)
            if 'You pick up' in get_result or 'You get' in get_result or 'You take' in get_result:
                pickups.append(get_result)
                print(f'--- pickup step {step} ---')
                print(get_result)

            exits = [ex for ex in parse_exits(current) if ex in REVERSE]
            if not exits:
                current = command(sock, 'look', 0.8)
                exits = [ex for ex in parse_exits(current) if ex in REVERSE]
            if not exits:
                print(f'--- step {step}: no traversable cardinal exits parsed ---')
                print(current)
                break

            back = REVERSE.get(last_move)
            choices = [ex for ex in exits if ex != back] or exits
            move = rng.choice(choices)
            print(f'--- step {step}: {move} ---')
            current = command(sock, move, 1.0)
            print(current)
            rooms_seen.append(first_line(current))
            last_move = move

        print('--- inventory ---')
        print(command(sock, 'inventory', 1.0))
        print('--- summary ---')
        print('rooms_seen=' + str(len([r for r in rooms_seen if r])))
        print('unique_room_headers=' + str(len(set(r for r in rooms_seen if r))))
        print('pickup_events=' + str(len(pickups)))
        command(sock, 'quit', 0.4)


if __name__ == '__main__':
    main()
