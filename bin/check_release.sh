#!/usr/bin/env sh

set -eu

APP_PROJECT_DIR="$(
    CDPATH= cd -- "$(dirname -- "$0")/.." \
        && pwd
)"

cd "$APP_PROJECT_DIR"

if [ -x "$APP_PROJECT_DIR/.venv/bin/python" ]; then
    RELEASE_PYTHON="$APP_PROJECT_DIR/.venv/bin/python"
else
    RELEASE_PYTHON="python"
fi

EXPECTED_PYTHON_VERSION="$(cat .python-version)"
ACTUAL_PYTHON_VERSION="$(
    "$RELEASE_PYTHON" -c \
        'import platform; print(platform.python_version())'
)"

if [ "$ACTUAL_PYTHON_VERSION" != "$EXPECTED_PYTHON_VERSION" ]; then
    echo \
        "Falsche Python-Version: erwartet $EXPECTED_PYTHON_VERSION, gefunden $ACTUAL_PYTHON_VERSION." \
        >&2
    exit 1
fi

# Die Prüfungen verwenden bewusst eine isolierte lokale
# SQLite-Datenbank und den lokalen Speicher-Cache.
export DEBUG=1
export DATABASE_URL=
export REDIS_URL=

echo "Prüfe Python-Abhängigkeiten ..."
"$RELEASE_PYTHON" -m pip check

echo "Prüfe Git-Diffs ..."
git diff --check
git diff --cached --check

echo "Prüfe Railway-Infrastruktur ..."

if [ ! -x .railway/node_modules/.bin/tsc ]
then
    echo \
        "Railway-IaC-Abhängigkeiten fehlen. Bitte 'npm --prefix .railway ci' ausführen." \
        >&2
    exit 1
fi

npm --prefix .railway run check

echo "Prüfe Django-Konfiguration ..."
"$RELEASE_PYTHON" manage.py check

echo "Prüfe fehlende Migrationen ..."
"$RELEASE_PYTHON" manage.py makemigrations --check --dry-run

echo "Prüfe statische Dateien mit dem Produktions-Manifest ..."
RELEASE_STATIC_DIR="$(mktemp -d)"
trap 'rm -rf -- "$RELEASE_STATIC_DIR"' EXIT
trap 'exit 1' HUP INT TERM
DJANGO_SETTINGS_MODULE=tippspiel.settings "$RELEASE_PYTHON" - "$RELEASE_STATIC_DIR" <<'PYTHON'
import sys

import django
from django.conf import settings
from django.core.management import call_command

settings.STATIC_ROOT = sys.argv[1]
settings.STORAGES = {
    **settings.STORAGES,
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
django.setup()
call_command("collectstatic", interactive=False, verbosity=0)
PYTHON

echo "Führe Tests aus ..."
"$RELEASE_PYTHON" manage.py test tipping.tests

echo "Release-Prüfung erfolgreich."
