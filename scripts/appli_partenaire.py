"""Bonus étape 12 : « Budget Repas », une appli partenaire de DÉMONSTRATION, qui ne fait pas partie de Miamzy.

Elle joue le rôle de l'appli tierce : elle demande au client l'accès à ses commandes Miamzy,
échange le code contre un jeton (PKCE), puis affiche ses dépenses.

Usage (API Miamzy lancée sur le port 8000, base remplie par python -m app.seed) :
    python scripts/appli_partenaire.py                       # http://127.0.0.1:8001
    python scripts/appli_partenaire.py http://127.0.0.1:8000 8001
"""
import base64
import hashlib
import html
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

API = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8001
CLIENT_ID = "budget-repas"
REDIRECT_URI = f"http://127.0.0.1:{PORT}/callback"

PENDING: dict[str, str] = {}  # state -> code_verifier (demandes en cours)
SESSION: dict[str, str] = {}  # démo mono-utilisateur : le jeton obtenu

STYLE = """body{margin:0;background:#eef3f0;font:16px/1.5 system-ui,sans-serif;color:#1d2b24}
main{max-width:640px;margin:48px auto;background:#fff;border-radius:14px;padding:28px;border:1px solid #d5e2da}
.brand{color:#2b8a3e;font-weight:700;margin:0 0 12px} h1{font-size:1.3rem;margin:0 0 12px}
a.btn{display:inline-block;background:#2b8a3e;color:#fff;padding:10px 16px;border-radius:8px;text-decoration:none;font-weight:600}
table{width:100%;border-collapse:collapse;margin:12px 0} th,td{padding:6px 8px;border-bottom:1px solid #e5ece8;text-align:left}
td.n{text-align:right;font-variant-numeric:tabular-nums} .warn{background:#fff5f5;border:1px solid #ffc9c9;color:#a61e1e;padding:10px 12px;border-radius:8px}
.muted{color:#5f6b65;font-size:.9rem}"""


def page(inner: str) -> bytes:
    return (f"<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'><title>Budget Repas</title>"
            f"<style>{STYLE}</style></head><body><main><p class='brand'>Budget Repas</p>{inner}</main></body></html>").encode()


def euros(cents: int) -> str:
    return f"{cents / 100:,.2f} €".replace(",", " ").replace(".", ",")


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: bytes, status: int = 200, location: str | None = None):
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/":
            return self._home()
        if url.path == "/connect":
            return self._connect()
        if url.path == "/callback":
            return self._callback(q)
        if url.path == "/commandes":
            return self._orders()
        self._send(page("<h1>Page introuvable</h1>"), 404)

    def _home(self):
        self._send(page("<h1>Suivez ce que vous dépensez en livraison de repas</h1>"
                        "<p>Budget Repas lit vos commandes Miamzy et fait vos comptes. "
                        "Nous ne voyons jamais votre mot de passe Miamzy.</p>"
                        "<p><a class='btn' href='/connect'>Connecter mon compte Miamzy</a></p>"))

    def _connect(self):
        # PKCE : un secret (verifier) gardé ici, et son empreinte (challenge) envoyée à Miamzy.
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)  # protège le retour contre une requête forgée (CSRF)
        PENDING[state] = verifier
        params = {"client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "response_type": "code",
                  "scope": "orders:read", "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
        self._send(b"", 302, f"{API}/v1/oauth/authorize?{urlencode(params)}")

    def _callback(self, q: dict):
        verifier = PENDING.pop(q.get("state", ""), None)
        if verifier is None:
            return self._send(page("<h1>Retour inattendu</h1><p class='warn'>Paramètre state inconnu : demande ignorée.</p>"), 400)
        if q.get("error"):
            return self._send(page("<h1>Accès refusé</h1><p>Vous avez refusé l'accès à vos commandes. "
                                   "Budget Repas ne peut rien afficher.</p><p><a class='btn' href='/connect'>Réessayer</a></p>"))
        r = httpx.post(f"{API}/v1/oauth/token", data={
            "grant_type": "authorization_code", "code": q.get("code", ""), "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID, "code_verifier": verifier})
        if r.status_code != 200:
            return self._send(page(f"<h1>Échec</h1><pre>{html.escape(r.text)}</pre>"), 502)
        SESSION["token"] = r.json()["access_token"]
        self._send(b"", 302, "/commandes")

    def _orders(self):
        token = SESSION.get("token")
        if not token:
            return self._send(page("<p>Pas encore connecté.</p><p><a class='btn' href='/connect'>Connecter mon compte Miamzy</a></p>"))
        r = httpx.get(f"{API}/v1/orders", params={"limit": 10}, headers={"Authorization": f"Bearer {token}"})
        if r.status_code != 200:
            err = r.json().get("error", {})
            return self._send(page(
                "<h1>Miamzy refuse l'accès</h1>"
                f"<p class='warn'>HTTP {r.status_code} — {html.escape(err.get('code', ''))} : {html.escape(err.get('message', ''))}</p>"
                "<p>Le client a retiré l'autorisation donnée à Budget Repas.</p>"
                "<p><a class='btn' href='/connect'>Demander à nouveau l'accès</a></p>"))
        orders = r.json()["data"]
        rows = "".join(
            f"<tr><td>{o['id']}</td><td>{html.escape(o['created_at'][:10])}</td><td>Restaurant {o['restaurant_id']}</td>"
            f"<td>{html.escape(o['status'])}</td><td class='n'>{euros(o['total_cents'])}</td></tr>" for o in orders)
        total = sum(o["total_cents"] for o in orders)
        self._send(page(
            f"<h1>Vos 10 dernières commandes Miamzy</h1><table><tr><th>N°</th><th>Date</th><th>Restaurant</th>"
            f"<th>Statut</th><th class='n'>Total</th></tr>{rows}</table>"
            f"<p><strong>Dépensé sur ces commandes : {euros(total)}</strong></p>"
            "<p class='muted'>Données lues avec un jeton limité à la lecture de VOS commandes "
            f"(scope <code>orders:read</code>). <a href='/commandes'>Actualiser</a></p>"))

    def log_message(self, fmt, *args):
        sys.stderr.write("[Budget Repas] " + (fmt % args) + "\n")


if __name__ == "__main__":
    print(f"Budget Repas : http://127.0.0.1:{PORT}  (API Miamzy : {API})")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
