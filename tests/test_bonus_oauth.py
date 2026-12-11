"""Bonus étape 12 : l'écran d'autorisation (OAuth 2, code d'autorisation + PKCE).

Parcours testé : page -> Autoriser -> code -> jeton limité -> lecture des commandes -> révocation -> 401.
"""
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest

from app import config
from app.routers.oauth import pkce_challenge

from .conftest import DEMO_PASSWORD, EMAILS, auth
from .test_api import assert_error

CLIENT_ID = config.OAUTH_DEMO_CLIENT_ID
REDIRECT = config.OAUTH_DEMO_REDIRECT_URI


def authorize_params(challenge: str, **overrides) -> dict:
    return {"client_id": CLIENT_ID, "redirect_uri": REDIRECT, "response_type": "code", "scope": "orders:read",
            "state": "etat-123", "code_challenge": challenge, "code_challenge_method": "S256", **overrides}


def decide(c, challenge: str, decision: str, email: str = EMAILS["alice"], password: str = DEMO_PASSWORD, **overrides):
    form = {**authorize_params(challenge, **overrides), "decision": decision, "email": email, "password": password}
    return c.post("/v1/oauth/authorize", data=form, follow_redirects=False)


def query_of(response) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(response.headers["location"]).query).items()}


def exchange(c, code: str, verifier: str, **overrides):
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "client_id": CLIENT_ID,
            "code_verifier": verifier, **overrides}
    return c.post("/v1/oauth/token", data=form)


@pytest.fixture
def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, pkce_challenge(verifier)


@pytest.fixture
def delegated(anonymous, pkce):
    """Parcours complet : Alice autorise Budget Repas, qui obtient un jeton."""
    verifier, challenge = pkce
    r = decide(anonymous, challenge, "allow")
    assert r.status_code == 303, r.text
    token = exchange(anonymous, query_of(r)["code"], verifier).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------------ la page
def test_page_d_autorisation(anonymous, pkce):
    r = anonymous.get("/v1/oauth/authorize", params=authorize_params(pkce[1]))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    for text in ("Budget Repas", "Cette application souhaite lire vos commandes", "Refuser", "Autoriser"):
        assert text in r.text
    # Anti-clickjacking : la page ne peut pas être affichée dans un cadre d'un autre site.
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


@pytest.mark.parametrize("override", [
    {"client_id": "appli-inconnue"},
    {"redirect_uri": "https://site-pirate.example/vol"},       # redirection ouverte
    {"redirect_uri": REDIRECT + "/../autre"},
    {"code_challenge": ""},                                     # PKCE obligatoire
    {"code_challenge_method": "plain"},
    {"scope": "orders:write"},
])
def test_attaque_demande_d_autorisation_trafiquee(anonymous, pkce, override):
    r = anonymous.get("/v1/oauth/authorize", params=authorize_params(pkce[1], **override), follow_redirects=False)
    assert r.status_code == 400
    assert "location" not in r.headers  # on ne redirige jamais vers une adresse non vérifiée


# ------------------------------------------------------------------ Refuser / Autoriser
def test_refuser_renvoie_access_denied_sans_rien_creer(anonymous, sql, pkce):
    r = decide(anonymous, pkce[1], "deny", email="", password="")
    assert r.status_code == 303
    assert r.headers["location"].startswith(REDIRECT)
    assert query_of(r) == {"error": "access_denied", "state": "etat-123"}
    assert sql.execute("SELECT COUNT(*) FROM oauth_grants").fetchone()[0] == 0


def test_autoriser_produit_un_jeton_limite_pour_ce_client(anonymous, sql, pkce):
    verifier, challenge = pkce
    r = decide(anonymous, challenge, "allow")
    assert r.status_code == 303
    params = query_of(r)
    assert params["state"] == "etat-123" and params["code"]
    # Le code n'est pas stocké en clair.
    assert sql.execute("SELECT COUNT(*) FROM oauth_codes WHERE code_hash = ?", (params["code"],)).fetchone()[0] == 0

    t = exchange(anonymous, params["code"], verifier)
    assert t.status_code == 200, t.text
    assert t.json()["scope"] == "orders:read" and t.json()["token_type"] == "bearer"
    assert t.headers["cache-control"] == "no-store"
    h = {"Authorization": f"Bearer {t.json()['access_token']}"}

    orders = anonymous.get("/v1/orders", params={"limit": 100}, headers=h).json()["data"]
    assert orders and {o["user_id"] for o in orders} == {1}  # les commandes d'Alice, et seulement elles


def test_mauvais_mot_de_passe_pas_de_code(anonymous, sql, pkce):
    r = decide(anonymous, pkce[1], "allow", password="pas-le-bon")
    assert r.status_code == 401
    assert "location" not in r.headers and "E-mail ou mot de passe incorrect." in r.text
    assert sql.execute("SELECT COUNT(*) FROM oauth_codes").fetchone()[0] == 0


def test_attaque_force_brute_par_la_page_d_autorisation(anonymous, pkce):
    """Le blocage de l'étape 6 s'applique aussi ici : la page n'est pas une porte dérobée."""
    codes = [decide(anonymous, pkce[1], "allow", password=f"essai-{i}").status_code for i in range(5)]
    assert codes == [401] * 5
    blocked = decide(anonymous, pkce[1], "allow")  # bon mot de passe
    assert blocked.status_code == 429 and "location" not in blocked.headers
    # ... et la connexion classique est bloquée aussi : les échecs des deux portes s'additionnent.
    r = anonymous.post("/v1/auth/login", json={"email": EMAILS["alice"], "password": DEMO_PASSWORD})
    assert_error(r, 429, "TOO_MANY_LOGIN_ATTEMPTS")


def test_seul_un_client_peut_autoriser(anonymous, pkce):
    r = decide(anonymous, pkce[1], "allow", email=EMAILS["admin"])
    assert r.status_code == 403 and "location" not in r.headers


# ------------------------------------------------------------------ attaques sur le code
def test_attaque_code_vole_sans_code_verifier(anonymous, pkce):
    """PKCE : intercepter le code ne suffit pas, il faut le secret que seule l'appli connaît."""
    r = decide(anonymous, pkce[1], "allow")
    stolen = query_of(r)["code"]
    assert_error(exchange(anonymous, stolen, secrets.token_urlsafe(48)), 400, "INVALID_GRANT")
    # Le code est grillé : même le bon verifier ne marche plus ensuite.
    assert_error(exchange(anonymous, stolen, pkce[0]), 400, "INVALID_GRANT")


def test_attaque_code_rejoue_revoque_l_accord(anonymous, sql, pkce):
    r = decide(anonymous, pkce[1], "allow")
    code = query_of(r)["code"]
    first = exchange(anonymous, code, pkce[0])
    assert first.status_code == 200
    assert_error(exchange(anonymous, code, pkce[0]), 400, "INVALID_GRANT")
    assert sql.execute("SELECT revoked_at FROM oauth_grants").fetchone()[0] is not None
    h = {"Authorization": f"Bearer {first.json()['access_token']}"}
    assert_error(anonymous.get("/v1/orders", headers=h), 401, "TOKEN_REVOKED")


def test_code_expire(anonymous, sql, pkce):
    r = decide(anonymous, pkce[1], "allow")
    sql.execute("UPDATE oauth_codes SET expires_at = 0")
    sql.commit()
    assert_error(exchange(anonymous, query_of(r)["code"], pkce[0]), 400, "INVALID_GRANT")


def test_code_pour_une_autre_appli_ou_adresse(anonymous, pkce):
    r = decide(anonymous, pkce[1], "allow")
    assert_error(exchange(anonymous, query_of(r)["code"], pkce[0], redirect_uri="https://site-pirate.example/vol"),
                 400, "INVALID_GRANT")


# ------------------------------------------------------------------ ce que le jeton délégué ne peut pas faire
def test_jeton_delegue_ne_lit_que_les_commandes_de_ce_client(anonymous, sql, delegated):
    bilal_order = sql.execute("SELECT id FROM orders WHERE user_id = 2 LIMIT 1").fetchone()["id"]
    alice_order = sql.execute("SELECT id FROM orders WHERE user_id = 1 LIMIT 1").fetchone()["id"]
    assert anonymous.get(f"/v1/orders/{alice_order}", headers=delegated).status_code == 200
    assert_error(anonymous.get(f"/v1/orders/{bilal_order}", headers=delegated), 404, "ORDER_NOT_FOUND")


def test_attaque_jeton_delegue_tente_d_ecrire_ou_de_lire_le_profil(anonymous, sql, delegated):
    pending = sql.execute("SELECT id FROM orders WHERE user_id = 1 AND status = 'pending' LIMIT 1").fetchone()["id"]
    before = sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    h = {**delegated, "Idempotency-Key": "cle-appli"}
    assert_error(anonymous.post("/v1/restaurants/1/orders", json={"items": [{"menu_item_id": 1, "quantity": 1}]},
                                headers=h), 403, "FORBIDDEN")
    assert_error(anonymous.post(f"/v1/orders/{pending}/payments", json={"method": "card"}, headers=h), 403, "FORBIDDEN")
    assert_error(anonymous.get("/v1/users/me", headers=h), 403, "FORBIDDEN")  # ni e-mail ni téléphone
    assert_error(anonymous.patch("/v1/users/me", json={"display_name": "Pirate"}, headers=h), 403, "FORBIDDEN")
    assert_error(anonymous.get("/v1/users/me/authorizations", headers=h), 403, "FORBIDDEN")
    assert sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before
    assert sql.execute("SELECT status FROM orders WHERE id = ?", (pending,)).fetchone()[0] == "pending"


# ------------------------------------------------------------------ révocation
def test_le_client_revoque_puis_le_jeton_est_refuse(anonymous, delegated):
    assert anonymous.get("/v1/orders", headers=delegated).status_code == 200
    grants = anonymous.get("/v1/users/me/authorizations", headers=auth("alice")).json()
    assert [(g["client_id"], g["client_name"], g["scope"]) for g in grants] == [(CLIENT_ID, "Budget Repas", "orders:read")]

    assert anonymous.delete(f"/v1/users/me/authorizations/{grants[0]['id']}", headers=auth("alice")).status_code == 204
    assert_error(anonymous.get("/v1/orders", headers=delegated), 401, "TOKEN_REVOKED")
    assert anonymous.get("/v1/users/me/authorizations", headers=auth("alice")).json() == []


def test_attaque_revoquer_l_accord_d_un_autre(anonymous, sql, delegated):
    grant_id = sql.execute("SELECT id FROM oauth_grants").fetchone()[0]
    assert_error(anonymous.delete(f"/v1/users/me/authorizations/{grant_id}", headers=auth("bilal")),
                 404, "AUTHORIZATION_NOT_FOUND")
    assert anonymous.get("/v1/orders", headers=delegated).status_code == 200  # toujours valable
