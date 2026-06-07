#!/usr/bin/env bash
set -euo pipefail

SRC="${1:-/tmp/llm-mud-nas}"
DEST="/mnt/ssd/sites/mud"
CT_DEST="/srv/sites/mud"
CADDY="/etc/caddy/Caddyfile"
LAN_RANGES="192.168.0.0/16 10.0.0.0/8 172.16.0.0/12 100.64.0.0/10"

if [ ! -d "$SRC" ]; then
  echo "Source directory not found: $SRC" >&2
  exit 1
fi

mkdir -p "$DEST" "$DEST/postgres" "$DEST/redis" "$DEST/game" "$DEST/docs" "$DEST/overseer-data" "$DEST/api-data"
rm -rf "$DEST/evennia" "$DEST/observer" "$DEST/overseer" "$DEST/api" "$DEST/docs" "$DEST/tools" "$DEST/docker-compose.yml" "$DEST/README.md" "$DEST/deploy-on-nas.sh"
cp -a "$SRC/evennia" "$SRC/observer" "$SRC/overseer" "$SRC/api" "$SRC/docs" "$SRC/tools" "$SRC/docker-compose.yml" "$SRC/README.md" "$SRC/deploy-on-nas.sh" "$DEST/"

if [ ! -f "$DEST/.env" ]; then
  cat > "$DEST/.env" <<EOF
POSTGRES_DB=evennia
POSTGRES_USER=evennia
POSTGRES_PASSWORD=$(openssl rand -hex 24)
EVENNIA_SERVERNAME=LLM MUD
EVENNIA_SUPERUSER_USERNAME=admin
EVENNIA_SUPERUSER_EMAIL=admin@mud.local
EVENNIA_SUPERUSER_PASSWORD=$(openssl rand -hex 24)
OVERSEER_INGEST_TOKEN=$(openssl rand -hex 24)
EOF
  chmod 600 "$DEST/.env"
fi

if ! grep -q '^OVERSEER_INGEST_TOKEN=' "$DEST/.env"; then
  printf '\nOVERSEER_INGEST_TOKEN=%s\n' "$(openssl rand -hex 24)" >> "$DEST/.env"
  chmod 600 "$DEST/.env"
fi

pct exec 101 -- bash -lc "cd '$CT_DEST' && docker compose up -d --build"

pct exec 101 -- cp "$CADDY" "$CADDY.bak.llm-mud-$(date +%Y%m%d-%H%M%S)"
pct exec 101 -- bash -lc "sed -i '/# >>> llm-mud >>>/,/# <<< llm-mud <<</d' '$CADDY'"
pct exec 101 -- bash -lc "cat >> '$CADDY'" <<EOF
# >>> llm-mud >>>
http://mud.local, http://mud-observer.local {
    @lan {
        remote_ip $LAN_RANGES
    }
    handle @lan {
        reverse_proxy 127.0.0.1:4180 {
            header_up Host {host}
            header_up X-Real-IP {remote}
            header_up X-Forwarded-For {remote}
            header_up X-Forwarded-Proto {scheme}
        }
    }
    handle {
        respond "Internal only" 403
    }
}

http://mud-game.local {
    @lan {
        remote_ip $LAN_RANGES
    }
    handle @lan {
        reverse_proxy 127.0.0.1:4001 {
            header_up Host {host}
            header_up X-Real-IP {remote}
            header_up X-Forwarded-For {remote}
            header_up X-Forwarded-Proto {scheme}
        }
    }
    handle {
        respond "Internal only" 403
    }
}

http://mud-api.local {
    @lan {
        remote_ip $LAN_RANGES
    }
    handle @lan {
        reverse_proxy 127.0.0.1:4001 {
            header_up Host {host}
            header_up X-Real-IP {remote}
            header_up X-Forwarded-For {remote}
            header_up X-Forwarded-Proto {scheme}
        }
    }
    handle {
        respond "Internal only" 403
    }
}
# <<< llm-mud <<<
EOF

pct exec 101 -- caddy validate --config "$CADDY" --adapter caddyfile
pct exec 101 -- systemctl reload caddy

for name in mud mud-observer mud-game mud-api; do
  unit="/etc/systemd/system/avahi-publish-${name}.service"
  pct exec 101 -- bash -lc "cat > '$unit'" <<EOF
[Unit]
Description=Publish ${name}.local mDNS name
After=network-online.target avahi-daemon.service
Wants=network-online.target
Requires=avahi-daemon.service

[Service]
Type=simple
ExecStart=/usr/bin/avahi-publish -a -R ${name}.local 192.168.4.38
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  pct exec 101 -- systemctl enable --now "avahi-publish-${name}.service"
  pct exec 101 -- systemctl restart "avahi-publish-${name}.service"
done

DASH="/mnt/ssd/sites/dashboard/index.html"
if [ -f "$DASH" ]; then
  cp "$DASH" "$DASH.bak.llm-mud-$(date +%Y%m%d-%H%M%S)"
  python3 - <<'PY'
from pathlib import Path

path = Path('/mnt/ssd/sites/dashboard/index.html')
html = path.read_text(encoding='utf-8')
start = '<!-- >>> llm-mud-dashboard-link >>> -->'
end = '<!-- <<< llm-mud-dashboard-link <<< -->'
block = '''<!-- >>> llm-mud-dashboard-link >>> -->
<style>
  .llm-mud-quicklink{position:fixed;right:18px;bottom:18px;z-index:9999;display:block;max-width:270px;padding:14px 16px;border:1px solid rgba(117,226,217,.42);border-radius:16px;background:rgba(3,12,16,.92);box-shadow:0 16px 48px rgba(0,0,0,.36);color:#eaffff;text-decoration:none;font-family:Inter,system-ui,-apple-system,Segoe UI,sans-serif}
  .llm-mud-quicklink b{display:block;font-size:.82rem;letter-spacing:.12em;text-transform:uppercase;color:#75e2d9;margin-bottom:4px}
  .llm-mud-quicklink span{display:block;font-size:.95rem;color:#c9dddd}
</style>
<a class="llm-mud-quicklink" href="http://mud.local/" title="Open the LLM MUD observer dashboard">
  <b>LLM MUD Observer</b>
  <span>Watch agents quest, fight and collect treasure</span>
</a>
<!-- <<< llm-mud-dashboard-link <<< -->'''

while start in html and end in html:
    i = html.index(start)
    j = html.index(end, i) + len(end)
    html = html[:i] + html[j:]

if '</body>' in html:
    html = html.replace('</body>', block + '\n</body>', 1)
else:
    html += '\n' + block + '\n'

path.write_text(html, encoding='utf-8')
PY
fi

pct exec 101 -- docker compose -f "$CT_DEST/docker-compose.yml" ps

echo "LLM MUD stack deployed. Credentials are stored in $DEST/.env"
