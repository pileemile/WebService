#!/usr/bin/env bash
# Étape 6 : boucle de 200 requêtes, puis on compte les codes HTTP obtenus.
# Usage : ./scripts/rafale.sh [URL] [X-API-Key]
URL="${1:-http://127.0.0.1:8000/v1/orders/1}"
KEY="${2:-client-bavard}"

for i in $(seq 1 200); do
  curl -s -o /dev/null -w "%{http_code}\n" -H "X-API-Key: $KEY" "$URL"
done | sort | uniq -c
