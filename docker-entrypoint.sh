#!/bin/sh
set -e

# Remplit la base au premier lancement, ou à chaque lancement si RESEED=1
if [ ! -f "$MIAMZY_DB" ] || [ "${RESEED:-0}" = "1" ]; then
  python -m app.seed "$MIAMZY_DB"
fi

exec "$@"
