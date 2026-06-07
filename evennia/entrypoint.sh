#!/usr/bin/env bash
set -euo pipefail

GAME_DIR=/usr/src/game

if [ ! -f "$GAME_DIR/server/conf/settings.py" ]; then
  echo "Initializing Evennia game directory..."
  rm -rf /tmp/evennia-init
  mkdir -p /tmp/evennia-init
  cd /tmp/evennia-init
  evennia --init game
  cp -a /tmp/evennia-init/game/. "$GAME_DIR/"
fi

cd "$GAME_DIR"

cat > server/conf/llm_mud_settings.py <<'PY'
import os

SERVERNAME = os.environ.get("EVENNIA_SERVERNAME", "LLM MUD")
REST_API_ENABLED = True
ALLOWED_HOSTS = ["*"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "evennia"),
        "USER": os.environ.get("POSTGRES_USER", "evennia"),
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "HOST": os.environ.get("POSTGRES_HOST", "mud-postgres"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.BasicAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}
PY

if ! grep -q "llm_mud_settings" server/conf/settings.py; then
  cat >> server/conf/settings.py <<'PY'

# LLM MUD container overrides.
try:
    from server.conf.llm_mud_settings import *
except ImportError:
    pass
PY
fi

PYTHONPATH="$GAME_DIR" django-admin migrate --settings=server.conf.settings --noinput

python - <<'PY'
import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.conf.settings")
django.setup()

from django.contrib.auth import get_user_model

username = os.environ.get("EVENNIA_SUPERUSER_USERNAME", "admin")
email = os.environ.get("EVENNIA_SUPERUSER_EMAIL", "admin@mud.local")
password = os.environ.get("EVENNIA_SUPERUSER_PASSWORD")

if password:
    User = get_user_model()
    if not User.objects.filter(username=username).exists():
        User.objects.create_superuser(username=username, email=email, password=password)
        print(f"Created Evennia superuser: {username}")
PY

exec evennia start -l
