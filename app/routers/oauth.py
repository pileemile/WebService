"""Bloc 2, étape 12 (bonus) : l'écran d'autorisation. Le client donne LUI-MÊME son accord à une appli.

OAuth 2, flux « code d'autorisation » avec PKCE (RFC 6749 + RFC 7636), réduit à l'essentiel :

  1. L'appli envoie le navigateur du client sur GET /v1/oauth/authorize?client_id=...&code_challenge=...
  2. Miamzy affiche « Budget Repas souhaite lire vos commandes : Refuser / Autoriser ».
     Le client s'identifie SUR MIAMZY : l'appli ne voit jamais son mot de passe.
  3. Autoriser -> Miamzy renvoie le navigateur vers l'appli avec un CODE (60 s, usage unique).
  4. L'appli échange ce code contre un jeton (POST /v1/oauth/token) en prouvant qu'elle est bien celle
     qui a lancé la demande (code_verifier, PKCE). Un code volé en route ne sert donc à rien.
  5. Jeton délégué : lecture des commandes DE CE CLIENT, rien d'autre. Révocable par le client :
     DELETE /v1/users/me/authorizations/{id}.
"""
import base64
import hashlib
import html
import logging
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .. import config, ratelimit, security
from ..db import get_db, immediate_transaction, utc_now_iso
from ..errors import ApiError
from ..policy import allow, current_principal, public
from ..schemas import AuthorizationOut, ErrorResponse
from ..security import Principal
from .auth import BAD_CREDENTIALS, verify_credentials

router = APIRouter(prefix="/oauth", tags=["oauth (bonus)"])
me_router = APIRouter(tags=["oauth (bonus)"])
security_log = logging.getLogger("miamzy.security")

_PKCE_CHARS = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
MAX_FORM_BYTES = 8 * 1024


# ------------------------------------------------------------------ outils
async def form_fields(request: Request) -> dict[str, str]:
    """Lit un formulaire HTML (application/x-www-form-urlencoded). Un paramètre répété est refusé."""
    if not request.headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
        raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "Envoyez un formulaire (application/x-www-form-urlencoded).")
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "Formulaire trop volumineux.")
    try:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=20, strict_parsing=False)
    except (UnicodeDecodeError, ValueError):
        raise ApiError(400, "BAD_REQUEST", "Formulaire illisible.")
    if any(len(v) > 1 for v in parsed.values()):
        raise ApiError(400, "BAD_REQUEST", "Un paramètre est répété.")
    return {k: v[0] for k, v in parsed.items()}


def pkce_challenge(verifier: str) -> str:
    """S256 : base64url(sha256(code_verifier)), sans « = »."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _with_query(uri: str, params: dict) -> str:
    return uri + ("&" if "?" in uri else "?") + urlencode({k: v for k, v in params.items() if v})


# ------------------------------------------------------------------ pages HTML
class PageError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message


def _page_headers(redirect_uri: str | None = None) -> dict[str, str]:
    # Seule la page Miamzy peut envoyer le formulaire (form-action), vers elle-même ou vers l'adresse de
    # retour enregistrée. Elle ne peut pas être affichée dans un cadre (anti-clickjacking : un site piégé
    # ne peut pas superposer un faux bouton au-dessus de « Autoriser »).
    origin = ""
    if redirect_uri:
        u = urlsplit(redirect_uri)
        origin = f" {u.scheme}://{u.netloc}"
    return {
        "Content-Security-Policy": f"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'{origin}; "
                                   "frame-ancestors 'none'; base-uri 'none'",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }


_STYLE = """
:root { color-scheme: light; --ink:#1d1d1f; --muted:#5f6368; --line:#e3e3e8; --accent:#d9480f; --bg:#f6f5f2; }
* { box-sizing: border-box; }
body { margin:0; min-height:100vh; display:grid; place-items:center; background:var(--bg);
       font: 16px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color:var(--ink); }
main { width:min(440px, 92vw); background:#fff; border:1px solid var(--line); border-radius:14px; padding:28px 28px 24px; }
.brand { font-weight:700; letter-spacing:.02em; color:var(--accent); margin:0 0 18px; }
h1 { font-size:1.25rem; line-height:1.35; margin:0 0 16px; font-weight:600; }
h2 { font-size:.8rem; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:18px 0 6px; font-weight:600; }
ul { margin:0; padding-left:1.1em; } li { margin:2px 0; }
.ok li::marker { content:"✓  "; color:#2b8a3e; } .no li::marker { content:"✕  "; color:#c92a2a; }
label { display:block; font-size:.9rem; margin:14px 0 4px; }
input[type=email], input[type=password] { width:100%; padding:10px 12px; font:inherit; border:1px solid #c9c9d1; border-radius:8px; }
input:focus-visible, button:focus-visible { outline:3px solid #ffa94d; outline-offset:1px; }
.actions { display:flex; gap:10px; margin-top:20px; }
button { flex:1; padding:11px 14px; font:inherit; font-weight:600; border-radius:8px; cursor:pointer; border:1px solid #c9c9d1; background:#fff; color:var(--ink); }
button.primary { background:var(--accent); border-color:var(--accent); color:#fff; }
.app { font-size:1.05rem; font-weight:700; margin:0 0 4px; }
.error { background:#fff5f5; border:1px solid #ffc9c9; color:#a61e1e; padding:10px 12px; border-radius:8px; margin:0 0 14px; }
.note { color:var(--muted); font-size:.85rem; margin:16px 0 0; }
"""


def _render(title: str, inner: str, status: int = 200, redirect_uri: str | None = None, headers=None) -> HTMLResponse:
    doc = (
        "<!DOCTYPE html><html lang=\"fr\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{html.escape(title)} — Miamzy</title><style>{_STYLE}</style></head>"
        f"<body><main><p class=\"brand\">Miamzy</p>{inner}</main></body></html>"
    )
    return HTMLResponse(doc, status_code=status, headers={**_page_headers(redirect_uri), **(headers or {})})


def _error_page(status: int, message: str, headers=None) -> HTMLResponse:
    return _render("Demande refusée", f"<h1>Demande refusée</h1><p class=\"error\">{html.escape(message)}</p>",
                   status=status, headers=headers)


@dataclass
class AuthRequest:
    client_id: str
    client_name: str
    redirect_uri: str
    scope: str
    state: str
    code_challenge: str


def _validate(db: sqlite3.Connection, p: dict[str, str]) -> AuthRequest:
    """Valide la demande d'autorisation. Revalidée au POST : les champs cachés du formulaire peuvent
    avoir été modifiés. Tant que l'appli et son adresse de retour ne sont pas vérifiées, on ne
    redirige JAMAIS (sinon : redirection ouverte vers un site d'hameçonnage)."""
    client = db.execute(
        "SELECT client_id, name, redirect_uri FROM oauth_clients WHERE client_id = ?", (p.get("client_id", ""),)
    ).fetchone()
    if client is None:
        raise PageError(400, "Application inconnue : cette demande ne vient pas d'une application enregistrée chez Miamzy.")
    if p.get("redirect_uri") != client["redirect_uri"]:
        raise PageError(400, "Adresse de retour non enregistrée pour cette application.")
    if p.get("response_type") != "code":
        raise PageError(400, "Paramètre response_type invalide (attendu : code).")
    if p.get("scope") not in config.OAUTH_SCOPES:
        raise PageError(400, "Droit demandé inconnu.")
    if p.get("code_challenge_method") != "S256" or not _PKCE_CHARS.match(p.get("code_challenge", "")):
        raise PageError(400, "Demande incomplète : code_challenge (PKCE, méthode S256) obligatoire.")
    state = p.get("state", "")
    if len(state) > 200:
        raise PageError(400, "Paramètre state trop long.")
    return AuthRequest(client["client_id"], client["name"], client["redirect_uri"], p["scope"], state,
                       p["code_challenge"])


def _consent_page(req: AuthRequest, error: str | None = None, email: str = "", status: int = 200) -> HTMLResponse:
    e = html.escape
    hidden = "".join(
        f'<input type="hidden" name="{name}" value="{e(value)}">'
        for name, value in (("client_id", req.client_id), ("redirect_uri", req.redirect_uri), ("response_type", "code"),
                            ("scope", req.scope), ("state", req.state), ("code_challenge", req.code_challenge),
                            ("code_challenge_method", "S256"))
    )
    error_html = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
    inner = f"""
<p class="app">{e(req.client_name)}</p>
<h1>Cette application souhaite {e(config.OAUTH_SCOPES[req.scope])}</h1>
<h2>Elle pourra</h2>
<ul class="ok"><li>voir la liste et le détail de vos commandes (restaurants, plats, montants, dates)</li></ul>
<h2>Elle ne pourra pas</h2>
<ul class="no"><li>commander ou payer à votre place</li><li>voir votre e-mail, votre téléphone ou votre mot de passe</li>
<li>modifier votre compte</li></ul>
<form method="post" action="/v1/oauth/authorize">
{hidden}{error_html}
<label for="email">E-mail Miamzy</label>
<input id="email" name="email" type="email" autocomplete="username" required value="{e(email)}">
<label for="password">Mot de passe Miamzy</label>
<input id="password" name="password" type="password" autocomplete="current-password" required>
<div class="actions">
<button type="submit" name="decision" value="deny" formnovalidate>Refuser</button>
<button type="submit" name="decision" value="allow" class="primary">Autoriser</button>
</div>
</form>
<p class="note">Votre mot de passe reste chez Miamzy : {e(req.client_name)} ne le voit jamais.
Vous pourrez retirer cet accès à tout moment.</p>"""
    return _render(f"Autoriser {req.client_name}", inner, status=status, redirect_uri=req.redirect_uri)


# ------------------------------------------------------------------ 1-2. la page
@router.get("/authorize", response_class=HTMLResponse)
@public
def authorize_page(request: Request, db: sqlite3.Connection = Depends(get_db)):
    """Page « Cette application souhaite lire vos commandes : Refuser / Autoriser »."""
    try:
        req = _validate(db, dict(request.query_params))
    except PageError as exc:
        return _error_page(exc.status, exc.message)
    return _consent_page(req)


# ------------------------------------------------------------------ 3. la décision
@router.post("/authorize", response_class=HTMLResponse)
@public
def authorize_decision(
    request: Request,
    form: dict[str, str] = Depends(form_fields),
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        req = _validate(db, form)
    except PageError as exc:
        return _error_page(exc.status, exc.message)

    decision = form.get("decision")
    if decision == "deny":
        # Refuser n'exige pas de se connecter : rien n'est créé, l'appli apprend seulement le refus.
        return RedirectResponse(_with_query(req.redirect_uri, {"error": "access_denied", "state": req.state}), 303)
    if decision != "allow":
        return _error_page(400, "Décision inconnue.")

    email = form.get("email", "")
    ip = ratelimit.client_ip(request)
    user, retry_after = verify_credentials(db, email, form.get("password", ""), ip)
    if retry_after is not None:
        return _error_page(429, f"Trop d'échecs de connexion. Réessayez dans {retry_after} s.",
                           headers={"Retry-After": str(retry_after)})
    if user is None:
        return _consent_page(req, error=BAD_CREDENTIALS, email=email, status=401)
    if user["role"] != "client":
        return _consent_page(req, error="Seul un compte client peut autoriser une application à lire ses commandes.",
                             status=403)

    code = secrets.token_urlsafe(32)
    with immediate_transaction(db):
        grant = db.execute(
            "SELECT id FROM oauth_grants WHERE user_id = ? AND client_id = ? AND scope = ? AND revoked_at IS NULL",
            (user["id"], req.client_id, req.scope),
        ).fetchone()
        grant_id = grant["id"] if grant else db.execute(
            "INSERT INTO oauth_grants (user_id, client_id, scope, created_at) VALUES (?, ?, ?, ?)",
            (user["id"], req.client_id, req.scope, utc_now_iso()),
        ).lastrowid
        db.execute(
            "INSERT INTO oauth_codes (code_hash, grant_id, redirect_uri, code_challenge, expires_at) VALUES (?, ?, ?, ?, ?)",
            (_hash_code(code), grant_id, req.redirect_uri, req.code_challenge, int(time.time()) + config.OAUTH_CODE_TTL_SECONDS),
        )
    security_log.info("autorisation accordée user_id=%s client_id=%s grant_id=%s", user["id"], req.client_id, grant_id)
    return RedirectResponse(_with_query(req.redirect_uri, {"code": code, "state": req.state}), 303)


# ------------------------------------------------------------------ 4. code -> jeton
def _invalid_grant(message: str) -> ApiError:
    return ApiError(400, "INVALID_GRANT", message)


@router.post("/token", responses={400: {"model": ErrorResponse}, 415: {"model": ErrorResponse}})
@public
def token_exchange(form: dict[str, str] = Depends(form_fields), db: sqlite3.Connection = Depends(get_db)):
    """Échange le code contre un jeton. Appelé par l'appli (serveur à serveur), pas par le navigateur."""
    if form.get("grant_type") != "authorization_code":
        raise ApiError(400, "UNSUPPORTED_GRANT_TYPE", "grant_type doit valoir authorization_code.")
    missing = [k for k in ("code", "redirect_uri", "client_id", "code_verifier") if not form.get(k)]
    if missing:
        raise ApiError(400, "INVALID_REQUEST", "Paramètres manquants.",
                       [{"field": f"form.{k}", "message": "obligatoire"} for k in missing])

    with immediate_transaction(db):
        row = db.execute(
            "SELECT c.code_hash, c.redirect_uri, c.code_challenge, c.expires_at, c.used_at, "
            "g.id AS grant_id, g.user_id, g.client_id, g.scope, g.revoked_at "
            "FROM oauth_codes c JOIN oauth_grants g ON g.id = c.grant_id WHERE c.code_hash = ?",
            (_hash_code(form["code"]),),
        ).fetchone()
        if row is None:
            raise _invalid_grant("Code d'autorisation inconnu.")
        if row["used_at"] is not None:
            # Un code rejoué a été volé (ou intercepté) : par prudence, on coupe tout l'accord.
            db.execute("UPDATE oauth_grants SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ?",
                       (utc_now_iso(), row["grant_id"]))
            security_log.warning("code d'autorisation rejoué : accord %s révoqué", row["grant_id"])
            return JSONResponse(status_code=400, content={"error": {
                "code": "INVALID_GRANT", "message": "Code déjà utilisé : l'autorisation a été révoquée.", "details": []}})
        # Usage unique, quoi qu'il arrive ensuite (un mauvais code_verifier « grille » aussi le code).
        db.execute("UPDATE oauth_codes SET used_at = ? WHERE code_hash = ?", (int(time.time()), row["code_hash"]))

    if row["expires_at"] < time.time():
        raise _invalid_grant("Code d'autorisation expiré : recommencez la demande.")
    if row["client_id"] != form["client_id"] or row["redirect_uri"] != form["redirect_uri"]:
        raise _invalid_grant("Ce code n'a pas été délivré à cette application.")
    if not secrets.compare_digest(pkce_challenge(form["code_verifier"]), row["code_challenge"]):
        raise _invalid_grant("code_verifier incorrect (PKCE).")
    if row["revoked_at"] is not None:
        raise _invalid_grant("Le client a retiré son autorisation.")

    token, _ = security.create_delegated_token(row["user_id"], row["grant_id"], row["client_id"], row["scope"])
    return JSONResponse(
        {"access_token": token, "token_type": "bearer", "expires_in": config.OAUTH_TOKEN_TTL_SECONDS, "scope": row["scope"]},
        headers={"Cache-Control": "no-store"},
    )


# ------------------------------------------------------------------ 5. le client retire son accord
GRANT_COLUMNS = "g.id, g.client_id, c.name AS client_name, g.scope, g.created_at, g.revoked_at"


@me_router.get("/users/me/authorizations", response_model=list[AuthorizationOut],
               responses={k: {"model": ErrorResponse} for k in (401, 403, 429)})
@allow("client")
def list_my_authorizations(principal: Principal = Depends(current_principal), db: sqlite3.Connection = Depends(get_db)):
    """Les applications que j'ai autorisées (accords en cours)."""
    rows = db.execute(
        f"SELECT {GRANT_COLUMNS} FROM oauth_grants g JOIN oauth_clients c ON c.client_id = g.client_id "
        "WHERE g.user_id = ? AND g.revoked_at IS NULL ORDER BY g.id",
        (principal.user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


@me_router.delete("/users/me/authorizations/{grant_id}", status_code=204,
                  responses={k: {"model": ErrorResponse} for k in (401, 403, 404, 429)})
@allow("client")
def revoke_my_authorization(grant_id: int, principal: Principal = Depends(current_principal),
                            db: sqlite3.Connection = Depends(get_db)):
    """Retire l'accès à une application. Ses jetons sont refusés dès la requête suivante (401)."""
    cur = db.execute(
        "UPDATE oauth_grants SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ? AND user_id = ?",
        (utc_now_iso(), grant_id, principal.user_id),
    )
    if cur.rowcount == 0:  # l'accord d'un autre : 404, comme s'il n'existait pas
        raise ApiError(404, "AUTHORIZATION_NOT_FOUND", f"Aucune autorisation avec l'id {grant_id}.")
    security_log.info("autorisation révoquée user_id=%s grant_id=%s", principal.user_id, grant_id)
    return Response(status_code=204)
