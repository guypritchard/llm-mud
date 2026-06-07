#!/usr/bin/env bash
set -euo pipefail

SRC="${1:-/tmp/llm-mud-nas}"
PUBLIC_DIR="/mnt/ssd/sites/mud/public"
CT_PUBLIC_DIR="/srv/sites/mud/public"
CADDY="/etc/caddy/Caddyfile"

mkdir -p "$PUBLIC_DIR"
cp -a "$SRC/public/." "$PUBLIC_DIR/"
find "$PUBLIC_DIR" -type d -exec chmod 755 {} \;
find "$PUBLIC_DIR" -type f -exec chmod 644 {} \;
mkdir -p /mnt/ssd/sites/mud/docs
cp -a "$SRC/docs/sharing.md" /mnt/ssd/sites/mud/docs/sharing.md
chmod 644 /mnt/ssd/sites/mud/docs/sharing.md

pct exec 101 -- cp "$CADDY" "$CADDY.bak.llm-mud-public-$(date +%Y%m%d-%H%M%S)"

pct exec 101 -- python3 - <<'PY'
from pathlib import Path

path = Path('/etc/caddy/Caddyfile')
text = path.read_text()
marker = '    # Tenant: llm-mud\n'
block = '''    # Tenant: llm-mud
    redir /llm-mud /llm-mud/ permanent

    redir /llm-mud/overseer /llm-mud/overseer/ permanent

    handle_path /llm-mud/overseer/* {
        reverse_proxy 127.0.0.1:4181
    }

    handle_path /llm-mud/api/* {
        reverse_proxy 127.0.0.1:4182
    }

    handle_path /llm-mud/* {
        root * /srv/sites/mud/public
        header Cache-Control "public, max-age=300, must-revalidate"
        file_server
    }

'''

if marker in text:
    start = text.index(marker)
    next_marker = text.find('    # Tenant:', start + len(marker))
    catch_all = text.find('    # Umbrella landing', start + len(marker))
    end_candidates = [i for i in [next_marker, catch_all] if i != -1]
    end = min(end_candidates) if end_candidates else start + len(marker)
    text = text[:start] + block + text[end:]
else:
    anchor = '    # Umbrella landing page at "/"\n'
    if anchor not in text:
        raise SystemExit('Could not find amber-fly umbrella landing anchor')
    text = text.replace(anchor, block + anchor, 1)

path.write_text(text)
PY

pct exec 101 -- caddy validate --config "$CADDY" --adapter caddyfile
pct exec 101 -- systemctl reload caddy

echo "Public LLM MUD path deployed at https://amber-fly.org/llm-mud/"
