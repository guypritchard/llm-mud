import re
import socket
import sys
import time
from pathlib import Path


def env_value(key):
    for line in Path('/srv/sites/mud/.env').read_text().splitlines():
        if line.startswith(key + '='):
            return line.split('=', 1)[1]
    raise SystemExit('Missing ' + key)


user = env_value('EVENNIA_SUPERUSER_USERNAME')
password = env_value('EVENNIA_SUPERUSER_PASSWORD')
ansi_re = re.compile(rb'\x1b\[[0-9;?]*[ -/]*[@-~]')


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
    return ansi_re.sub(b'', bytes(out)).decode('utf-8', 'ignore').replace(password, '[redacted]')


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
            time.sleep(0.05)
    return clean(b''.join(chunks)).strip()


with socket.create_connection(('127.0.0.1', 4000), timeout=10) as sock:
    print(recv_for(sock, 0.8))
    sock.sendall(('connect ' + user + ' ' + password + '\n').encode())
    print(recv_for(sock, 1.2))
    for cmd in sys.argv[1:]:
        print('--- ' + cmd + ' ---')
        sock.sendall((cmd + '\n').encode())
        print(recv_for(sock, 1.2))
    sock.sendall(b'quit\n')
    print(recv_for(sock, 0.4))
