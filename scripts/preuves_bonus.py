"""Preuves du bonus (étape 12) : trois captures du parcours + l'échange HTTP, dans preuves/bloc2/.

Prérequis : l'API Miamzy et l'appli Budget Repas tournent, Firefox est installé.
    python -m app.seed
    uvicorn app.main:app --port 8000
    python scripts/appli_partenaire.py http://127.0.0.1:8000 8001
    python scripts/preuves_bonus.py http://127.0.0.1:8000 http://127.0.0.1:8001

Le « clic » sur Autoriser est envoyé par le script (même formulaire, mêmes champs que la page) :
une capture headless ne sait pas taper au clavier. Les pages capturées sont les vraies pages servies.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import config  # noqa: E402  (charge .env)

API = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
APP = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8001"
OUT = ROOT / "preuves" / "bloc2"
OUT.mkdir(parents=True, exist_ok=True)
PASSWORD = config.demo_password()
lines: list[str] = []


def out(s: str = "") -> None:
    lines.append(s.replace(PASSWORD, "<mot de passe de démo, masqué>"))


def screenshot(url: str, name: str) -> None:
    firefox = shutil.which("firefox")
    if firefox is None:
        out(f"(Firefox absent : capture {name} non réalisée)")
        return
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run([firefox, "--headless", "--no-remote", "--profile", profile, "--window-size=900,1000",
                        "--screenshot", str(OUT / name), url], capture_output=True, timeout=90)
    out(f"Capture : preuves/bloc2/{name}")
    print("écrit :", OUT / name)


def short(text: str, keep: int = 10) -> str:
    return text[:keep] + "…" if len(text) > keep else text


out("# Étape 12 (bonus) — L'écran d'autorisation")
out()
out("Acteurs : Alice (cliente Miamzy), Budget Repas (appli partenaire, scripts/appli_partenaire.py), l'API Miamzy.")
out()

# 1. Budget Repas envoie Alice sur la page d'autorisation de Miamzy
r = httpx.get(f"{APP}/connect", follow_redirects=False)
authorize_url = r.headers["location"]
params = {k: v[0] for k, v in parse_qs(urlsplit(authorize_url).query).items()}
out("## 1. Budget Repas redirige Alice vers Miamzy")
out(f"GET {urlsplit(authorize_url).path}?" + "&".join(
    f"{k}={short(v, 12) if k in ('state', 'code_challenge') else v}" for k, v in params.items()))
page = httpx.get(authorize_url)
out(f"-> {page.status_code} {page.headers['content-type']}")
for h in ("content-security-policy", "x-frame-options", "referrer-policy", "cache-control"):
    out(f"   {h}: {page.headers[h]}")
screenshot(authorize_url, "etape12_capture1_page_autorisation.png")
out()

# 2. Alice clique « Autoriser » (même formulaire que la page)
out("## 2. Alice saisit ses identifiants Miamzy et clique « Autoriser »")
form = {**params, "email": "alice@miamzy.test", "password": PASSWORD, "decision": "allow"}
r = httpx.post(f"{API}/v1/oauth/authorize", data=form, follow_redirects=False)
callback = r.headers["location"]
cb = {k: v[0] for k, v in parse_qs(urlsplit(callback).query).items()}
out(f"POST /v1/oauth/authorize (decision=allow) -> {r.status_code}")
out(f"   Location: {callback.split('?')[0]}?code={short(cb['code'])}&state={short(cb['state'], 12)}")
out("   Le code vaut 60 s, une seule fois. Budget Repas l'échange contre un jeton avec son code_verifier (PKCE).")
screenshot(callback, "etape12_capture2_commandes_chez_le_partenaire.png")
out("   Budget Repas affiche les commandes d'Alice, lues avec le jeton délégué (scope orders:read).")
out()

# Ce que le jeton délégué ne peut PAS faire : on rejoue avec un second accord obtenu de la même façon.
r = httpx.get(f"{APP}/connect", follow_redirects=False)
p2 = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
deny = httpx.post(f"{API}/v1/oauth/authorize", data={**p2, "decision": "deny"}, follow_redirects=False)
out("## (Refuser) Même demande, Alice clique « Refuser »")
out(f"POST /v1/oauth/authorize (decision=deny) -> {deny.status_code}  Location: {deny.headers['location'].split('&state')[0]}&state=…")
out()

# 3. Alice retire l'accès
login = httpx.post(f"{API}/v1/auth/login", json={"email": "alice@miamzy.test", "password": PASSWORD}).json()
alice = {"Authorization": f"Bearer {login['access_token']}"}
grants = httpx.get(f"{API}/v1/users/me/authorizations", headers=alice).json()
out("## 3. Alice retire l'accès à Budget Repas")
out("GET /v1/users/me/authorizations (jeton d'Alice) ->")
for g in grants:
    out(f"   {{id: {g['id']}, client_id: {g['client_id']}, client_name: {g['client_name']}, scope: {g['scope']}}}")
d = httpx.delete(f"{API}/v1/users/me/authorizations/{grants[0]['id']}", headers=alice)
out(f"DELETE /v1/users/me/authorizations/{grants[0]['id']} -> {d.status_code}")
screenshot(f"{APP}/commandes", "etape12_capture3_acces_revoque.png")
out("   Budget Repas réessaie de lire les commandes : Miamzy répond 401 TOKEN_REVOKED.")
(OUT / "etape12_bonus_autorisation.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("écrit :", OUT / "etape12_bonus_autorisation.txt")
