#!/usr/bin/env bash
# Génère les preuves texte (sorties curl) dans preuves/.  L'API doit tourner sur $BASE.
# Usage : ./scripts/preuves.sh   (après : python -m app.seed && uvicorn app.main:app)
set -u
cd "$(dirname "$0")/.."
BASE="${BASE:-http://127.0.0.1:8000}"
PY=".venv/bin/python"
OUT="preuves"
mkdir -p "$OUT"

# Chaque appel de preuve utilise sa propre clé d'API, pour ne pas consommer la limite de l'étape 6.
call() {  # call <titre> <curl args...>
  local title="$1"; shift
  echo "### $title"
  echo "\$ curl -H 'X-API-Key: ${KEY:-preuves}' $*"
  curl -s -i -H "X-API-Key: ${KEY:-preuves}" "$@" | tr -d '\r'
  echo; echo
}

# Crée une commande neuve (donc non payée) et affiche son id.
new_order() {
  curl -s -H "X-API-Key: preuves" -X POST "$BASE/v1/restaurants/2/orders" -H "Content-Type: application/json" \
    -d '{"user_id": 2, "items": [{"menu_item_id": 9, "quantity": 1}]}' | "$PY" -c "import json,sys; print(json.load(sys.stdin)['id'])"
}

sql() { "$PY" -c "import sqlite3,sys; c=sqlite3.connect('miamzy.db'); [print(r) for r in c.execute(sys.argv[1])]" "$1"; }

# ---------------------------------------------------------------- Étape 1
{
  call "1. Lister les commandes" "$BASE/v1/orders?limit=3"
  call "2. Consulter une commande" "$BASE/v1/orders/42"
  call "3. Créer une commande (201 + Location)" -X POST "$BASE/v1/restaurants/1/orders" \
       -H "Content-Type: application/json" -d '{"user_id": 1, "items": [{"menu_item_id": 1, "quantity": 2}]}'
  call "4. Payer une commande (201)" -X POST "$BASE/v1/orders/$(new_order)/payments" \
       -H "Content-Type: application/json" -H "Idempotency-Key: $(cat /proc/sys/kernel/random/uuid)" -d '{"method": "card"}'
  call "5. Profil utilisateur" "$BASE/v1/users/1"
} > "$OUT/etape1_routes.txt"

# ---------------------------------------------------------------- Étape 2
{
  call "Commande inconnue -> 404" "$BASE/v1/orders/999999"
  call "Panier vide -> 422" -X POST "$BASE/v1/restaurants/1/orders" -H "Content-Type: application/json" \
       -d '{"user_id": 1, "items": []}'
  call "JSON illisible -> 400 (jamais 500)" -X POST "$BASE/v1/restaurants/1/orders" -H "Content-Type: application/json" \
       -d '{"user_id": 1, "items": ['
} > "$OUT/etape2_erreurs.txt"

# ---------------------------------------------------------------- Étape 3
{
  echo "### Demande de 100 000 éléments -> 100 maximum"
  echo "\$ curl '$BASE/v1/orders?limit=100000'"
  curl -s -H "X-API-Key: preuves" "$BASE/v1/orders?limit=100000" | "$PY" -c \
    "import json,sys; b=json.load(sys.stdin); print('nombre d elements renvoyes :', len(b['data'])); print('pagination :', b['pagination']); print('premier id :', b['data'][0]['id'], '/ dernier id :', b['data'][-1]['id'])"
  echo
  echo "### Requête SQL envoyée à la base (même texte que dans app/routers/orders.py) et son plan d'exécution"
  Q="SELECT id, restaurant_id, user_id, status, subtotal_cents, discount_cents, total_cents, promo_code, created_at FROM orders WHERE id < 4901 ORDER BY id DESC LIMIT 101"
  echo "$Q"
  echo "EXPLAIN QUERY PLAN ->"; sql "EXPLAIN QUERY PLAN $Q"
} > "$OUT/etape3_pagination.txt"

# ---------------------------------------------------------------- Étape 4
ORDER_ID=$(new_order)
IDEM_KEY="$(cat /proc/sys/kernel/random/uuid)"
{
  echo "Commande neuve : $ORDER_ID   —   Idempotency-Key : $IDEM_KEY"; echo
  for i in 1 2 3; do
    call "Envoi n°$i (même clé)" -X POST "$BASE/v1/orders/$ORDER_ID/payments" -H "Content-Type: application/json" \
         -H "Idempotency-Key: $IDEM_KEY" -d '{"method": "card"}'
  done
  echo "### Table payments pour la commande $ORDER_ID (id, order_id, amount_cents, method, status, idempotency_key, created_at)"
  sql "SELECT id, order_id, amount_cents, method, status, idempotency_key, created_at FROM payments WHERE order_id = $ORDER_ID"
  echo
  call "Sans clé -> refusé" -X POST "$BASE/v1/orders/$ORDER_ID/payments" -H "Content-Type: application/json" -d '{"method": "card"}'
  call "Clé différente, même commande -> 409 (déjà payée, pas de second débit)" -X POST "$BASE/v1/orders/$ORDER_ID/payments" \
       -H "Content-Type: application/json" -H "Idempotency-Key: $(cat /proc/sys/kernel/random/uuid)" -d '{"method": "card"}'
  call "Clé différente, autre commande non payée -> nouveau paiement" -X POST "$BASE/v1/orders/$(new_order)/payments" \
       -H "Content-Type: application/json" -H "Idempotency-Key: $(cat /proc/sys/kernel/random/uuid)" -d '{"method": "card"}'
} > "$OUT/etape4_paiement_idempotent.txt"

# ---------------------------------------------------------------- Étape 5
{
  call "Profil de l'utilisateur 1" "$BASE/v1/users/1"
  echo "### Colonnes de la table users en base"
  sql "SELECT name FROM pragma_table_info('users')"
  echo; echo "### Ligne complète en base (pour comparer)"
  sql "SELECT * FROM users WHERE id = 1"
} > "$OUT/etape5_profil.txt"

# ---------------------------------------------------------------- Étape 6
{
  echo "### Boucle de 200 requêtes (scripts/rafale.sh), client A"
  ./scripts/rafale.sh "$BASE/v1/orders/1" "client-A"
  echo
  KEY=client-A call "Réponse 429 complète (client A)" "$BASE/v1/orders/1"
  echo "### Pendant ce temps, un client B n'est pas bloqué"
  curl -s -o /dev/null -w "client B -> %{http_code}\n" -H "X-API-Key: client-B" "$BASE/v1/orders/1"
} > "$OUT/etape6_rate_limit.txt"

# ---------------------------------------------------------------- Étape 7
{
  call "Sans code promo (comportement v1.0 inchangé)" -X POST "$BASE/v1/restaurants/1/orders" \
       -H "Content-Type: application/json" -d '{"user_id": 1, "items": [{"menu_item_id": 1, "quantity": 2}]}'
  call "Avec code promo BIENVENUE10" -X POST "$BASE/v1/restaurants/1/orders" \
       -H "Content-Type: application/json" -d '{"user_id": 1, "items": [{"menu_item_id": 1, "quantity": 2}], "promo_code": "BIENVENUE10"}'
  call "Code promo expiré -> 422" -X POST "$BASE/v1/restaurants/1/orders" \
       -H "Content-Type: application/json" -d '{"user_id": 1, "items": [{"menu_item_id": 1, "quantity": 2}], "promo_code": "NOEL2025"}'
} > "$OUT/etape7_code_promo.txt"

# ---------------------------------------------------------------- Étape 8
.venv/bin/pytest 2>&1 | tail -30 > "$OUT/etape8_tests_verts.txt"

# ---------------------------------------------------------------- Bonus 9
"$PY" scripts/simuler_livreurs.py "$BASE" > "$OUT/etape9_livreurs.txt" 2>&1

echo "Preuves écrites dans $OUT/ :"; ls -1 "$OUT"
