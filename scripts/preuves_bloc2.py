"""Génère les preuves du bloc 2 dans preuves/bloc2/, contre l'API qui TOURNE (vraies requêtes HTTP).

Usage (base neuve, API lancée dans un autre terminal, journaux redirigés dans un fichier) :
    python -m app.seed
    uvicorn app.main:app 2> api.log
    python scripts/preuves_bloc2.py http://127.0.0.1:8000 api.log

Le mot de passe des comptes de démo et la clé de signature sont lus dans .env (comme l'API).
Ils n'apparaissent JAMAIS dans les preuves : les jetons sont tronqués, le mot de passe masqué.
"""
import base64
import json
import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import httpx
import jwt

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import config  # noqa: E402  (charge .env)

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
LOG_FILE = Path(sys.argv[2]) if len(sys.argv) > 2 else None
OUT = ROOT / "preuves" / "bloc2"
OUT.mkdir(parents=True, exist_ok=True)
PASSWORD = config.demo_password()
SECRET = config.jwt_secret()
EMAILS = {"alice": "alice@miamzy.test", "bilal": "bilal@miamzy.test", "chloe": "chloe@miamzy.test",
          "admin": "admin@miamzy.test"}
SHOWN_HEADERS = ("location", "www-authenticate", "retry-after")

http = httpx.Client(base_url=BASE, timeout=10)
db = sqlite3.connect(config.DB_PATH)
db.row_factory = sqlite3.Row
lines: list[str] = []


def mask(text: str) -> str:
    """Retire de la preuve ce qui ne doit pas être publié."""
    text = text.replace(PASSWORD, "<mot de passe de démo, masqué>").replace(SECRET, "<clé, masquée>")
    for token in list(TOKENS.values()) + EXTRA_TOKENS:
        text = text.replace(token, short(token))
    return text


def short(token: str) -> str:
    return token[:24] + "…(tronqué)…" + token[-6:]


def out(s: str = "") -> None:
    lines.append(mask(s))


def call(title: str, method: str, url: str, *, token: str | None = None, body=None, headers=None, show_body=True):
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Bearer {token}"
    r = http.request(method, url, json=body, headers=h)
    if r.content and r.headers.get("content-type", "").startswith("application/json"):
        if isinstance(r.json(), dict) and "access_token" in r.json():
            EXTRA_TOKENS.append(r.json()["access_token"])  # jamais publié en entier
    out(f"### {title}")
    out(f"> {method} {url}")
    for k, v in h.items():
        out(f"> {k}: {v}")
    if body is not None:
        out(f"> {json.dumps(body, ensure_ascii=False)}")
    out(f"< HTTP/1.1 {r.status_code} {r.reason_phrase}")
    for k in SHOWN_HEADERS:
        if k in r.headers:
            out(f"< {k}: {r.headers[k]}")
    if show_body and r.content:
        out(json.dumps(r.json(), ensure_ascii=False, indent=None if len(r.content) < 300 else 1)[:1500])
    out()
    return r


def write(name: str) -> None:
    (OUT / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("écrit :", OUT / name)
    lines.clear()


def query(sql: str, params=()) -> list[sqlite3.Row]:
    return db.execute(sql, params).fetchall()


def b64(d: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).rstrip(b"=").decode()


TOKENS: dict[str, str] = {}
EXTRA_TOKENS: list[str] = []


def login(name: str) -> str:
    r = http.post("/v1/auth/login", json={"email": EMAILS[name], "password": PASSWORD})
    r.raise_for_status()
    TOKENS[name] = r.json()["access_token"]
    return TOKENS[name]


# =========================================================================== Étape 1
out("# Étape 1 — Des comptes et des rôles")
out()
out("## Table users (extrait : comptes de démo + 2 clients générés). password_hash tronqué à 45 caractères.")
out(f"{'id':>3} | {'email':<28} | {'role':<8} | courier_id | password_hash")
for r in query("SELECT id, email, role, courier_id, password_hash FROM users ORDER BY id LIMIT 6"):
    out(f"{r['id']:>3} | {r['email']:<28} | {r['role']:<8} | {str(r['courier_id']):<10} | {r['password_hash'][:45]}…")
out()
out("Les comptes 5 à 50 ont l'empreinte « ! » : aucun mot de passe ne la vérifie, personne ne peut s'y connecter.")
out("Recherche du mot de passe de démo EN CLAIR dans toute la table users :")
hits = [r["id"] for r in query("SELECT * FROM users") if PASSWORD in [str(v) for v in tuple(r)]]
out(f"  -> {len(hits)} ligne(s) trouvée(s)")
out()
out("Répartition des rôles :")
for r in query("SELECT role, COUNT(*) AS n FROM users GROUP BY role ORDER BY role"):
    out(f"  {r['role']:<8} {r['n']}")
out()
email = f"nouveau-{uuid.uuid4().hex[:6]}@example.com"
call("Inscription normale -> 201, rôle client, aucun mot de passe dans la réponse", "POST", "/v1/auth/register",
     body={"email": email, "password": "une phrase de passe longue", "display_name": "Nouveau"})
call("Inscription en tentant de se donner le rôle admin -> 422, aucun compte créé", "POST", "/v1/auth/register",
     body={"email": "pirate@example.com", "password": "une phrase de passe longue", "display_name": "Pirate",
           "role": "admin"})
out("Vérification en base après les deux appels :")
for r in query("SELECT id, email, role FROM users WHERE email IN (?, 'pirate@example.com')", (email,)):
    out(f"  id={r['id']} email={r['email']} role={r['role']}")
out("  (pirate@example.com absent : la requête refusée n'a rien écrit)")
write("etape1_comptes_roles.txt")

# =========================================================================== Étape 2
out("# Étape 2 — Une connexion qui rend un jeton")
out()
r = call("Bons identifiants -> 200 et un jeton signé", "POST", "/v1/auth/login",
         body={"email": EMAILS["alice"], "password": PASSWORD})
TOKENS["alice"] = r.json()["access_token"]
claims = jwt.decode(TOKENS["alice"], options={"verify_signature": False})
out("Contenu du jeton (décodé, comme sur jwt.io) :")
out(json.dumps(claims, ensure_ascii=False, indent=1))
out(f"Durée de validité : exp - iat = {claims['exp'] - claims['iat']} s ({(claims['exp'] - claims['iat']) // 60} min)")
out("Ni e-mail, ni téléphone, ni mot de passe dans le jeton : son contenu est lisible par tous.")
out()
a = call("Mauvais mot de passe pour un compte qui EXISTE -> 401", "POST", "/v1/auth/login",
         body={"email": EMAILS["alice"], "password": "azerty-azerty"})
b = call("Compte qui N'EXISTE PAS -> 401, même message", "POST", "/v1/auth/login",
         body={"email": "inconnu@miamzy.test", "password": "azerty-azerty"})
out(f"Corps identiques : {a.json() == b.json()}")
out()
out("## Les routes du TP 1, appelées SANS jeton")
for method, url, body in [
    ("GET", "/v1/orders", None), ("GET", "/v1/orders/42", None),
    ("POST", "/v1/restaurants/1/orders", {"items": [{"menu_item_id": 1, "quantity": 2}]}),
    ("POST", "/v1/orders/42/payments", {"method": "card"}), ("GET", "/v1/users/1", None),
    ("PUT", "/v1/couriers/1/position", {"lat": 48.85, "lng": 2.35}), ("GET", "/v1/couriers/1/position", None),
]:
    resp = http.request(method, url, json=body)
    out(f"{method:<5} {url:<32} -> {resp.status_code} {resp.json()['error']['code']}")
out()
now = int(claims["iat"])
expired = jwt.encode({**claims, "iat": now - 16 * 60, "exp": now - 60, "jti": "expire"}, SECRET, algorithm="HS256")
EXTRA_TOKENS.append(expired)
out("Jeton expiré : même jeton qu'Alice, mais émis il y a 16 min (exp dépassé d'1 min), signé avec la clé de l'API.")
call("Jeton expiré -> 401", "GET", "/v1/orders?limit=1", token=expired)
write("etape2_connexion_jeton.txt")

# =========================================================================== Étape 3
out("# Étape 3 — Un jeton qu'on ne peut pas modifier (incident 3 rejoué)")
out()
header, payload, signature = TOKENS["alice"].split(".")
forged_claims = {**claims, "role": "admin"}
tampered = f"{header}.{b64(forged_claims)}.{signature}"
unsigned = f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(forged_claims)}."
other_key = jwt.encode(forged_claims, "cle-de-l-attaquant-" + "x" * 32, algorithm="HS256")
EXTRA_TOKENS += [tampered, other_key]
out("Contenu modifié dans les trois jetons : \"role\": \"client\" -> \"role\": \"admin\". Cible : la route admin.")
out()
call("Contrôle : le vrai jeton d'Alice (cliente) sur la route admin -> 403", "GET", "/v1/admin/orders?limit=1",
     token=TOKENS["alice"])
call("1. Rôle changé à la main, signature d'origine conservée -> 401", "GET", "/v1/admin/orders?limit=1", token=tampered)
call("2. Jeton sans signature (\"alg\": \"none\") -> 401", "GET", "/v1/admin/orders?limit=1", token=unsigned,
     show_body=True)
out(f"(jeton envoyé, complet : {unsigned})")
out()
call("3. Jeton signé avec une autre clé -> 401", "GET", "/v1/admin/orders?limit=1", token=other_key)
out("Ligne qui VÉRIFIE (et ne se contente pas de lire) le jeton, app/security.py :")
src = (ROOT / "app" / "security.py").read_text(encoding="utf-8").splitlines()
start = next(i for i, l in enumerate(src) if "return jwt.decode(" in l)
for i in range(start, start + 8):
    out(f"  {i + 1:>3}  {src[i]}")
write("etape3_jeton_falsifie.txt")

# =========================================================================== Étape 4
login("bilal")
out("# Étape 4 — Chacun ses commandes : Alice (id 1) et Bilal (id 2), mêmes requêtes")
out()
for name in ("alice", "bilal"):
    data = http.get("/v1/orders?limit=100", headers={"Authorization": f"Bearer {TOKENS[name]}"}).json()["data"]
    out(f"GET /v1/orders?limit=100 avec le jeton de {name:<5} -> {len(data)} commandes, user_id présents : "
        f"{sorted({o['user_id'] for o in data})}")
out()
alice_order = query("SELECT id FROM orders WHERE user_id = 1 AND status = 'pending' ORDER BY id LIMIT 1")[0]["id"]
bilal_order = query("SELECT id FROM orders WHERE user_id = 2 AND status = 'pending' ORDER BY id LIMIT 1")[0]["id"]
out(f"Commande {alice_order} : à Alice.  Commande {bilal_order} : à Bilal (les deux non payées).")
out()
for name, order in (("alice", alice_order), ("bilal", alice_order), ("bilal", bilal_order), ("alice", bilal_order)):
    call(f"{name} consulte la commande {order}", "GET", f"/v1/orders/{order}", token=TOKENS[name], show_body=False)
call("Alice consulte une commande qui n'existe pas (comparaison) -> même 404", "GET", "/v1/orders/999999",
     token=TOKENS["alice"])
call("Alice consulte le profil de Bilal -> 404", "GET", "/v1/users/2", token=TOKENS["alice"])
call("Bilal consulte son propre profil -> 200", "GET", "/v1/users/2", token=TOKENS["bilal"])
call(f"Alice paie la commande {bilal_order} de Bilal -> refusé (404)", "POST", f"/v1/orders/{bilal_order}/payments",
     token=TOKENS["alice"], body={"method": "card"}, headers={"Idempotency-Key": str(uuid.uuid4())})
row = query("SELECT status FROM orders WHERE id = ?", (bilal_order,))[0]
n = query("SELECT COUNT(*) AS n FROM payments WHERE order_id = ?", (bilal_order,))[0]["n"]
out(f"En base après la tentative : commande {bilal_order} status={row['status']}, paiements={n}")
write("etape4_chacun_ses_commandes.txt")

# =========================================================================== Étape 5
login("admin")
login("chloe")
out("# Étape 5 — Des routes réservées")
out()
r = call("Admin -> 200 (toutes les commandes de tous les clients)", "GET", "/v1/admin/orders?limit=8",
         token=TOKENS["admin"], show_body=False)
out(f"  user_id des 8 commandes renvoyées : {[o['user_id'] for o in r.json()['data']]}")
out()
call("Client (Alice) -> 403", "GET", "/v1/admin/orders?limit=8", token=TOKENS["alice"])
call("Sans jeton -> 401", "GET", "/v1/admin/orders?limit=8")
order = query("SELECT id, user_id FROM orders WHERE courier_id = 1 AND status = 'paid' AND user_id IN (1, 2) "
              "ORDER BY id LIMIT 1")[0]
owner = "alice" if order["user_id"] == 1 else "bilal"
out(f"## Passer la commande {order['id']} (payée, de {owner}, confiée à la livreuse Chloé) à « livrée »")
call(f"Le client propriétaire ({owner}) -> 403", "PATCH", f"/v1/orders/{order['id']}", token=TOKENS[owner],
     body={"status": "delivered"})
call("La livreuse Chloé -> 200", "PATCH", f"/v1/orders/{order['id']}", token=TOKENS["chloe"], body={"status": "delivered"})
write("etape5_routes_reservees.txt")

# =========================================================================== Étape 7
out("# Étape 7 — Des champs et des valeurs vérifiés")
out()
call("Modifier son profil en envoyant \"role\": \"admin\" -> 422", "PATCH", "/v1/users/me", token=TOKENS["alice"],
     body={"display_name": "Alice", "role": "admin"})
out(f"Rôle d'Alice en base ensuite : {query('SELECT role FROM users WHERE id = 1')[0]['role']}")
out()
call("Commande avec une quantité négative -> 422", "POST", "/v1/restaurants/1/orders", token=TOKENS["alice"],
     body={"items": [{"menu_item_id": 1, "quantity": -3}]})
before = query("SELECT COUNT(*) AS n FROM orders")[0]["n"]
call("Commande en envoyant son propre prix -> 422 : le prix envoyé n'est jamais utilisé", "POST",
     "/v1/restaurants/1/orders", token=TOKENS["alice"],
     body={"items": [{"menu_item_id": 1, "quantity": 2, "unit_price_cents": 1}], "total_cents": 1})
out(f"Commandes en base avant / après : {before} / {query('SELECT COUNT(*) AS n FROM orders')[0]['n']}")
price = query("SELECT price_cents FROM menu_items WHERE id = 1")[0]["price_cents"]
r = call("La même commande, sans prix -> 201, prix calculé par le serveur", "POST", "/v1/restaurants/1/orders",
         token=TOKENS["alice"], body={"items": [{"menu_item_id": 1, "quantity": 2}]}, show_body=False)
out(f"  total_cents = {r.json()['total_cents']} (= 2 × {price}, prix du menu en base)")
out()
paid = query("SELECT id FROM orders WHERE courier_id = 1 AND status = 'paid' ORDER BY id LIMIT 1")[0]["id"]
call("Statut de commande qui n'existe pas -> 422", "PATCH", f"/v1/orders/{paid}", token=TOKENS["chloe"],
     body={"status": "rembourse"})
write("etape7_champs_valeurs.txt")

# =========================================================================== Étape 8
out("# Étape 8 — Une recherche sans injection")
out()
call("?q=piz -> les pizzerias", "GET", "/v1/restaurants?q=piz", token=TOKENS["alice"])
out("(q = ' OR '1'='1, encodé dans l'URL)")
call("?q=' OR '1'='1 -> 0 résultat", "GET", "/v1/restaurants?q=%27%20OR%20%271%27%3D%271", token=TOKENS["alice"])
out("## La ligne qui construit la requête (app/routers/restaurants.py)")
src = (ROOT / "app" / "routers" / "restaurants.py").read_text(encoding="utf-8").splitlines()
i = next(i for i, l in enumerate(src) if "WHERE name LIKE ?" in l)
for j in range(i - 4, i + 3):
    out(f"  {j + 1:>3}  {src[j]}")
out()
out("Le texte SQL est FIXE ; la valeur tapée part à part (paramètre « ? »). Requête réellement exécutée :")
out("  SELECT id, name, city FROM restaurants WHERE name LIKE ? ESCAPE '\\' ORDER BY name LIMIT ?")
out("  paramètres : motif = \"%' OR '1'='1%\", limite = 20  -> cherché tel quel dans les noms : aucun ne le contient")
out()
out("## Aucune requête du projet n'est construite en collant du texte reçu")
out("Vérifié automatiquement par tests/test_securite.py::test_aucune_requete_construite_avec_du_texte_recu :")
out("les seuls morceaux insérés dans du SQL sont nos constantes (listes de colonnes, conditions écrites dans le code).")
grep = subprocess.run(["grep", "-rn", "--include=*.py", r'execute(f"', "app"], capture_output=True, text=True, cwd=ROOT)
for line in grep.stdout.strip().splitlines():
    out("  " + line.strip())
write("etape8_recherche_injection.txt")

# =========================================================================== Étape 10
out("# Étape 10 — Un jeton partenaire en lecture seule")
out()
r = call("L'admin émet un jeton pour StatResto, limité aux commandes du restaurant 1", "POST", "/v1/admin/partner-tokens",
         token=TOKENS["admin"], body={"partner_name": "StatResto", "restaurant_id": 1})
partner = r.json()["access_token"]
partner_id = r.json()["id"]
EXTRA_TOKENS.append(partner)
pc = jwt.decode(partner, options={"verify_signature": False})
out("Contenu du jeton partenaire : " + json.dumps({k: pc[k] for k in ("sub", "typ", "scope", "restaurant_id")}))
out()
r = call("Lire les commandes du restaurant 1 -> 200", "GET", "/v1/restaurants/1/orders?limit=3", token=partner,
         show_body=False)
out(f"  {len(r.json()['data'])} commandes, restaurant_id présents : {sorted({o['restaurant_id'] for o in r.json()['data']})}")
out()
pending = query("SELECT id FROM orders WHERE restaurant_id = 1 AND status = 'pending' LIMIT 1")[0]["id"]
call("Créer une commande -> 403", "POST", "/v1/restaurants/1/orders", token=partner,
     body={"items": [{"menu_item_id": 1, "quantity": 1}]})
call(f"Payer la commande {pending} -> 403", "POST", f"/v1/orders/{pending}/payments", token=partner,
     body={"method": "card"}, headers={"Idempotency-Key": str(uuid.uuid4())})
call("Lire les commandes d'un autre restaurant (2) -> 403", "GET", "/v1/restaurants/2/orders?limit=3", token=partner)
call("L'admin révoque ce jeton (et seulement lui)", "DELETE", f"/v1/admin/partner-tokens/{partner_id}",
     token=TOKENS["admin"])
call("Le même jeton, après révocation -> 401", "GET", "/v1/restaurants/1/orders?limit=3", token=partner)
write("etape10_jeton_partenaire.txt")

# =========================================================================== Étape 6 (en dernier : bloque Bilal 15 min)
out("# Étape 6 — Une connexion qu'on ne peut pas forcer (incident 2 rejoué)")
out()
out("Série de 6 essais de mots de passe sur le compte de Bilal, puis le BON mot de passe :")
out()
for i in range(1, 7):
    call(f"Essai n°{i}", "POST", "/v1/auth/login", body={"email": EMAILS["bilal"], "password": f"essai-{i}-soleil2026"})
call("Le BON mot de passe, pendant le blocage -> 429 aussi", "POST", "/v1/auth/login",
     body={"email": EMAILS["bilal"], "password": PASSWORD})
call("Un autre compte (Alice) n'est pas bloqué -> 200", "POST", "/v1/auth/login",
     body={"email": EMAILS["alice"], "password": PASSWORD}, show_body=False)
if LOG_FILE and LOG_FILE.exists():
    out("## Journaux du serveur (lignes miamzy.security pour bilal@miamzy.test)")
    for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
        if "miamzy.security" in line and "bilal" in line:
            out("  " + line)
    log = LOG_FILE.read_text(encoding="utf-8")
    tried = [f"essai-{i}-soleil2026" for i in range(1, 7)] + [PASSWORD]
    out()
    out(f"Mots de passe tentés présents dans les journaux : {sum(p in log for p in tried)} sur {len(tried)}")
write("etape6_force_brute.txt")


# =========================================================================== Étape 9 (sans l'API)
def sh(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT).stdout.strip()


out("# Étape 9 — Aucun secret dans le code")
out()
out("## Nos secrets")
out("  MIAMZY_JWT_SECRET     clé de signature des jetons (HS256)            -> .env")
out("  MIAMZY_DEMO_PASSWORD  mot de passe des comptes de démo               -> .env")
out("  jetons partenaires    montrés une fois à l'admin, jamais stockés     -> chez le partenaire")
out("  mot de passe de base  aucun : SQLite est un fichier local, sans serveur ni compte")
out()
out("$ git check-ignore -v .env")
out("  " + sh("git", "check-ignore", "-v", ".env"))
out("$ git ls-files | grep -i env")
out("  " + (sh("sh", "-c", "git ls-files | grep -i env") or "(aucun fichier)"))
out("$ cat .env.example   (fichier d'exemple versionné, sans valeurs)")
for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
    if line.startswith("MIAMZY"):
        out("  " + line)
out()
out("## Recherche des secrets dans TOUT l'historique Git (toutes les branches, tous les commits)")
commits = sh("git", "rev-list", "--all", "--count")
out(f"Commits examinés : {commits}")
history = sh("git", "log", "--all", "-p", "--no-color")
out(f"$ git log --all -p | grep -cF \"<valeur de MIAMZY_JWT_SECRET>\"     -> {history.count(SECRET)}")
out(f"$ git log --all -p | grep -cF \"<valeur de MIAMZY_DEMO_PASSWORD>\"  -> {history.count(PASSWORD)}")
pattern = r"(SECRET|PASSWORD|API_KEY|TOKEN)[A-Z_]*\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"
found = sh("sh", "-c", f"git log --all -p --no-color | grep -cE \"^\\+.*{pattern}\"")
out(f"$ git log --all -p | grep -cE '^\\+.*{pattern}'  -> {found or 0}")
out(f"Fichier .env présent dans l'historique : {sh('git', 'log', '--all', '--oneline', '--', '.env') or 'non'}")
out()
out("Remarque : l'ancien seed (TP 1) créait des mots de passe « motdepasse1 », « motdepasse2 »... Ils restent")
out("dans l'historique, donc on les considère comme publics : ces comptes n'existent plus sous cette forme")
out("(empreinte « ! », aucune connexion possible) et les comptes de démo ont un mot de passe pris dans .env.")
out()
out(f"Longueur de la clé de signature utilisée : {len(SECRET)} caractères (minimum imposé : {config.JWT_SECRET_MIN_LENGTH}),")
out("générée par : python -c \"import secrets; print(secrets.token_urlsafe(48))\"  (48 octets aléatoires)")
out("Sans clé, ou avec une clé de moins de 32 caractères, l'API refuse de démarrer :")
env = {k: v for k, v in os.environ.items() if k != "MIAMZY_JWT_SECRET"}
env["MIAMZY_JWT_SECRET"] = "trop-courte"
err = subprocess.run([sys.executable, "-c", "from app import config; config.jwt_secret()"], capture_output=True,
                     text=True, cwd=ROOT, env=env).stderr.strip().splitlines()[-1]
out("  " + err)
write("etape9_secrets.txt")

# =========================================================================== Étape 11
result = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:warnings"], capture_output=True, text=True, cwd=ROOT)
(OUT / "etape11_tests.txt").write_text("$ pytest\n" + result.stdout, encoding="utf-8")
print("écrit :", OUT / "etape11_tests.txt")
print("Preuves écrites dans", OUT)
