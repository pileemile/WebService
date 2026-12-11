"""Bloc 2, étape 11 : chaque attaque du cours devient un test qui tourne tout seul.

Un test de sécurité vérifie un REFUS : le bon code d'erreur, ET rien de modifié en base.
Lancer avec tous les autres : pytest
"""
import ast
import base64
import json
import logging
import time
from pathlib import Path

import jwt
import pytest
from fastapi.routing import APIRoute

from app import config, security
from app.main import app
from app.policy import POLICY_ATTR

from .conftest import DEMO_PASSWORD, EMAILS, auth, menu_item_of, token_for
from .test_api import assert_error

ROOT = Path(__file__).resolve().parent.parent


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def b64url(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).rstrip(b"=").decode()


def b64url_decode(segment: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


def login(c, name_or_email: str, password: str):
    email = EMAILS.get(name_or_email, name_or_email)
    return c.post("/v1/auth/login", json={"email": email, "password": password})


# ====================================================================== Étape 1 : comptes et rôles
def test_inscription_cree_toujours_un_client(anonymous, sql):
    r = anonymous.post("/v1/auth/register", json={
        "email": "Nouveau@Example.com", "password": "une phrase de passe longue", "display_name": "Nouveau",
    })
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "client"
    assert r.json()["email"] == "nouveau@example.com"
    assert "password" not in r.text and "une phrase de passe longue" not in r.text
    row = sql.execute("SELECT role, password_hash FROM users WHERE email = 'nouveau@example.com'").fetchone()
    assert row["role"] == "client"
    assert row["password_hash"].startswith("$argon2id$")


def test_attaque_inscription_en_admin_refusee(anonymous, sql):
    """Attaque : s'inscrire en ajoutant "role": "admin" au corps (cas 6 de la partie 1)."""
    before = sql.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
    r = anonymous.post("/v1/auth/register", json={
        "email": "pirate@example.com", "password": "une phrase de passe longue", "display_name": "Pirate",
        "role": "admin",
    })
    assert_error(r, 422, "VALIDATION_ERROR")
    assert sql.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0] == before
    assert sql.execute("SELECT COUNT(*) FROM users WHERE email = 'pirate@example.com'").fetchone()[0] == 0


def test_aucun_mot_de_passe_lisible_en_base(sql):
    rows = sql.execute("SELECT * FROM users").fetchall()
    for row in rows:
        assert DEMO_PASSWORD not in [str(v) for v in tuple(row)]
        assert row["password_hash"].startswith("$argon2id$") or row["password_hash"] == "!"
    roles = [r["role"] for r in rows]
    assert roles.count("client") >= 2 and roles.count("courier") >= 1 and roles.count("admin") >= 1


def test_mot_de_passe_absent_de_toutes_les_reponses(anonymous):
    r = login(anonymous, "alice", DEMO_PASSWORD)
    assert DEMO_PASSWORD not in r.text
    me = anonymous.get("/v1/users/me", headers=bearer(r.json()["access_token"]))
    assert set(me.json()) == {"id", "display_name", "email", "phone", "role", "created_at"}
    assert DEMO_PASSWORD not in me.text and "argon2" not in me.text


# ====================================================================== Étape 2 : connexion et jeton
def test_connexion_rend_un_jeton_de_15_minutes_au_plus(anonymous):
    r = login(anonymous, "alice", DEMO_PASSWORD)
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] <= 900
    claims = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] <= 15 * 60
    assert claims["sub"] == "1" and claims["role"] == "client"
    assert not {"email", "password", "password_hash", "phone"} & set(claims)


def test_attaque_enumeration_meme_reponse_compte_existant_ou_non(anonymous):
    """Attaque (cas 2) : comparer les réponses pour savoir quels e-mails ont un compte."""
    wrong_password = login(anonymous, "alice", "pas le bon mot de passe")
    unknown_account = login(anonymous, "inconnu@miamzy.test", "pas le bon mot de passe")
    assert wrong_password.status_code == unknown_account.status_code == 401
    assert wrong_password.json() == unknown_account.json()
    assert wrong_password.json()["error"]["code"] == "INVALID_CREDENTIALS"


TP1_ROUTES = [
    ("GET", "/v1/orders", None),
    ("GET", "/v1/orders/1", None),
    ("POST", "/v1/restaurants/1/orders", {"items": [{"menu_item_id": 1, "quantity": 1}]}),
    ("POST", "/v1/orders/1/payments", {"method": "card"}),
    ("GET", "/v1/users/1", None),
    ("PUT", "/v1/couriers/1/position", {"lat": 48.85, "lng": 2.35}),
    ("GET", "/v1/couriers/1/position", None),
]


@pytest.mark.parametrize("method,url,body", TP1_ROUTES)
def test_attaque_appel_sans_jeton_401(anonymous, sql, method, url, body):
    payments_before = sql.execute("SELECT COUNT(*) FROM payments").fetchone()[0]
    orders_before = sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    r = anonymous.request(method, url, json=body, headers={"Idempotency-Key": "k"})
    assert_error(r, 401, "AUTH_REQUIRED")
    assert r.headers["WWW-Authenticate"] == "Bearer"
    assert sql.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == payments_before
    assert sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == orders_before


def test_jeton_expire_401(anonymous, monkeypatch):
    monkeypatch.setattr(config, "JWT_TTL_SECONDS", -60)  # émis il y a 16 minutes, valable 15
    expired = token_for("alice")
    r = anonymous.get("/v1/orders", headers=bearer(expired))
    assert_error(r, 401, "TOKEN_EXPIRED")


# ====================================================================== Étape 3 : jeton infalsifiable
def test_attaque_role_modifie_a_la_main_401(anonymous):
    """Attaque (incident 3) : décoder le jeton, remplacer "client" par "admin", garder la signature."""
    header, payload, signature = token_for("alice").split(".")
    claims = b64url_decode(payload)
    claims["role"] = "admin"
    forged = f"{header}.{b64url(claims)}.{signature}"
    r = anonymous.get("/v1/admin/orders", headers=bearer(forged))
    assert_error(r, 401, "TOKEN_INVALID")


def test_attaque_jeton_sans_signature_401(anonymous):
    """Attaque : "alg": "none", aucune signature. Le serveur ne doit pas laisser le jeton choisir l'algorithme."""
    claims = jwt.decode(token_for("alice"), options={"verify_signature": False})
    claims["role"] = "admin"
    unsigned = f"{b64url({'alg': 'none', 'typ': 'JWT'})}.{b64url(claims)}."
    r = anonymous.get("/v1/admin/orders", headers=bearer(unsigned))
    assert_error(r, 401, "TOKEN_INVALID")


def test_attaque_jeton_signe_avec_une_autre_cle_401(anonymous):
    claims = jwt.decode(token_for("alice"), options={"verify_signature": False})
    claims["role"] = "admin"
    other_key = jwt.encode(claims, "une-autre-cle-secrete-de-plus-de-32-caracteres", algorithm="HS256")
    r = anonymous.get("/v1/admin/orders", headers=bearer(other_key))
    assert_error(r, 401, "TOKEN_INVALID")


def test_jeton_signe_avec_un_autre_algorithme_401(anonymous):
    """La bonne clé ne suffit pas : l'algorithme est imposé par le serveur (HS256), pas par le jeton."""
    claims = jwt.decode(token_for("alice"), options={"verify_signature": False})
    other_alg = jwt.encode(claims, config.jwt_secret(), algorithm="HS512")
    assert_error(anonymous.get("/v1/orders", headers=bearer(other_alg)), 401, "TOKEN_INVALID")


# ====================================================================== Étape 4 : chacun ses commandes
def test_la_liste_ne_contient_que_mes_commandes(anonymous):
    for name, user_id in (("alice", 1), ("bilal", 2)):
        data = anonymous.get("/v1/orders", params={"limit": 100}, headers=auth(name)).json()["data"]
        assert data and {o["user_id"] for o in data} == {user_id}


def test_attaque_idor_commande_d_un_autre_404(anonymous, sql):
    """Attaque (cas 1) : changer le numéro dans l'URL pour lire la commande de quelqu'un d'autre."""
    bilal_order = sql.execute("SELECT id FROM orders WHERE user_id = 2 LIMIT 1").fetchone()["id"]
    assert anonymous.get(f"/v1/orders/{bilal_order}", headers=auth("bilal")).status_code == 200
    r = anonymous.get(f"/v1/orders/{bilal_order}", headers=auth("alice"))
    assert_error(r, 404, "ORDER_NOT_FOUND")
    # Même réponse qu'une commande qui n'existe pas : on ne peut pas savoir qu'elle existe.
    assert r.json()["error"]["message"].replace(str(bilal_order), "X") == \
        anonymous.get("/v1/orders/999999", headers=auth("alice")).json()["error"]["message"].replace("999999", "X")


def test_attaque_idor_profil_d_un_autre_404(anonymous):
    assert anonymous.get("/v1/users/2", headers=auth("bilal")).status_code == 200
    assert_error(anonymous.get("/v1/users/2", headers=auth("alice")), 404, "USER_NOT_FOUND")
    assert_error(anonymous.get("/v1/users/999", headers=auth("alice")), 404, "USER_NOT_FOUND")


def test_attaque_payer_la_commande_d_un_autre_refuse(anonymous, sql):
    bilal_order = sql.execute("SELECT id FROM orders WHERE user_id = 2 AND status = 'pending' LIMIT 1").fetchone()["id"]
    r = anonymous.post(f"/v1/orders/{bilal_order}/payments", json={"method": "card"},
                       headers={**auth("alice"), "Idempotency-Key": "cle-alice"})
    assert_error(r, 404, "ORDER_NOT_FOUND")
    assert sql.execute("SELECT status FROM orders WHERE id = ?", (bilal_order,)).fetchone()[0] == "pending"
    assert sql.execute("SELECT COUNT(*) FROM payments WHERE order_id = ?", (bilal_order,)).fetchone()[0] == 0


def test_attaque_rejouer_la_cle_d_idempotence_d_un_autre(anonymous, sql):
    """Bilal a payé avec la clé K. Alice renvoie K sur la commande de Bilal pour lire son reçu : 404."""
    bilal_order = sql.execute("SELECT id FROM orders WHERE user_id = 2 AND status = 'pending' LIMIT 1").fetchone()["id"]
    ok = anonymous.post(f"/v1/orders/{bilal_order}/payments", json={"method": "card"},
                        headers={**auth("bilal"), "Idempotency-Key": "cle-K"})
    assert ok.status_code == 201
    r = anonymous.post(f"/v1/orders/{bilal_order}/payments", json={"method": "card"},
                       headers={**auth("alice"), "Idempotency-Key": "cle-K"})
    assert_error(r, 404, "ORDER_NOT_FOUND")


def test_commander_au_nom_d_un_autre_refuse(client, sql):
    before = sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    r = client.post("/v1/restaurants/1/orders", json={"user_id": 2, "items": [{"menu_item_id": menu_item_of(sql, 1), "quantity": 1}]})
    assert_error(r, 403, "FORBIDDEN")
    assert sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before


# ====================================================================== Étape 5 : routes réservées
def test_route_admin_liste_toutes_les_commandes(anonymous):
    r = anonymous.get("/v1/admin/orders", params={"limit": 100}, headers=auth("admin"))
    assert r.status_code == 200
    assert len({o["user_id"] for o in r.json()["data"]}) > 1  # plusieurs clients


def test_attaque_route_admin_par_un_client_403_sans_jeton_401(anonymous):
    """Attaque (cas 5) : appeler l'URL d'une fonction admin qu'on ne voit pas dans l'interface."""
    assert_error(anonymous.get("/v1/admin/orders", headers=auth("alice")), 403, "FORBIDDEN")
    assert_error(anonymous.get("/v1/admin/orders", headers=auth("chloe")), 403, "FORBIDDEN")
    assert_error(anonymous.get("/v1/admin/orders"), 401, "AUTH_REQUIRED")


def test_livreur_marque_livree_un_client_non(anonymous, sql):
    order_id = sql.execute(
        "SELECT id FROM orders WHERE courier_id = 1 AND status = 'paid' ORDER BY id LIMIT 1"
    ).fetchone()["id"]
    owner = sql.execute("SELECT user_id FROM orders WHERE id = ?", (order_id,)).fetchone()[0]
    owner_name = {1: "alice", 2: "bilal"}.get(owner, "alice")

    r = anonymous.patch(f"/v1/orders/{order_id}", json={"status": "delivered"}, headers=auth(owner_name))
    assert_error(r, 403, "FORBIDDEN")
    assert sql.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()[0] == "paid"

    r = anonymous.patch(f"/v1/orders/{order_id}", json={"status": "delivered"}, headers=auth("chloe"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "delivered" and r.json()["delivered_at"]


def test_livreur_ne_livre_que_ses_commandes(anonymous, sql):
    other = sql.execute("SELECT id FROM orders WHERE courier_id = 2 AND status = 'paid' LIMIT 1").fetchone()["id"]
    assert_error(anonymous.patch(f"/v1/orders/{other}", json={"status": "delivered"}, headers=auth("chloe")),
                 404, "ORDER_NOT_FOUND")
    assert sql.execute("SELECT status FROM orders WHERE id = ?", (other,)).fetchone()[0] == "paid"


def test_toute_route_declare_une_regle_d_acces():
    """Refus par défaut, vérifié : aucune route de l'API n'est sans règle."""
    missing = [r.path for r in app.routes if isinstance(r, APIRoute) and getattr(r.endpoint, POLICY_ATTR, None) is None]
    assert missing == []


def test_route_oubliee_est_fermee_meme_pour_l_admin(anonymous):
    def route_oubliee():
        return {"secret": "tous les clients"}

    app.router.add_api_route("/v1/route-oubliee", route_oubliee, methods=["GET"])
    try:
        assert_error(anonymous.get("/v1/route-oubliee"), 401, "AUTH_REQUIRED")
        assert_error(anonymous.get("/v1/route-oubliee", headers=auth("admin")), 403, "FORBIDDEN")
    finally:
        app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", None) != "/v1/route-oubliee"]


# ====================================================================== Étape 6 : force brute
def test_attaque_force_brute_bloquee_apres_5_echecs(anonymous, caplog):
    """Attaque (incident 2) : essayer des mots de passe en série sur un même compte."""
    caplog.set_level(logging.INFO, logger="miamzy.security")
    attempts = [f"essai-{i}-azerty" for i in range(5)]
    codes = [login(anonymous, "bilal", pw).status_code for pw in attempts]
    assert codes == [401] * 5

    blocked = login(anonymous, "bilal", "essai-6-azerty")
    assert_error(blocked, 429, "TOO_MANY_LOGIN_ATTEMPTS")
    assert int(blocked.headers["Retry-After"]) > 0

    # Pendant le blocage, même le BON mot de passe est refusé.
    assert_error(login(anonymous, "bilal", DEMO_PASSWORD), 429, "TOO_MANY_LOGIN_ATTEMPTS")
    # Le blocage ne touche que ce compte.
    assert login(anonymous, "alice", DEMO_PASSWORD).status_code == 200

    # Les échecs sont journalisés... sans le mot de passe tenté.
    failures = [r.getMessage() for r in caplog.records if "échec de connexion" in r.getMessage()]
    assert len(failures) == 5 and all("bilal@miamzy.test" in m for m in failures)
    logs = "\n".join(r.getMessage() for r in caplog.records)
    for pw in [*attempts, "essai-6-azerty", DEMO_PASSWORD]:
        assert pw not in logs


def test_blocage_aussi_pour_un_compte_inexistant(anonymous):
    """Sinon, le 429 trahirait quels e-mails ont un compte."""
    codes = [login(anonymous, "personne@miamzy.test", f"essai-{i}").status_code for i in range(6)]
    assert codes == [401] * 5 + [429]


# ====================================================================== Étape 7 : champs et valeurs
def test_attaque_devenir_admin_en_modifiant_son_profil(client, sql):
    r = client.patch("/v1/users/me", json={"display_name": "Alice", "role": "admin"})
    assert_error(r, 422, "VALIDATION_ERROR")
    row = sql.execute("SELECT role, display_name FROM users WHERE id = 1").fetchone()
    assert row["role"] == "client" and row["display_name"] == "Alice M."  # RIEN n'a changé
    ok = client.patch("/v1/users/me", json={"display_name": "Alice Martin"})
    assert ok.status_code == 200 and ok.json()["role"] == "client"


def test_quantite_negative_422(client, sql):
    r = client.post("/v1/restaurants/1/orders", json={"items": [{"menu_item_id": menu_item_of(sql, 1), "quantity": -3}]})
    assert_error(r, 422, "VALIDATION_ERROR")


def test_attaque_envoyer_son_propre_prix(client, sql):
    """Attaque (cas 6) : glisser un prix ou un total dans la commande. Le prix du client n'est jamais utilisé."""
    item = menu_item_of(sql, 1)
    before = sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    for extra in ({"total_cents": 1}, {"price_cents": 0}, {"status": "paid"}, {"discount_cents": 99999}):
        r = client.post("/v1/restaurants/1/orders", json={"items": [{"menu_item_id": item, "quantity": 2}], **extra})
        assert_error(r, 422, "VALIDATION_ERROR")
    r = client.post("/v1/restaurants/1/orders",
                    json={"items": [{"menu_item_id": item, "quantity": 2, "unit_price_cents": 1}]})
    assert_error(r, 422, "VALIDATION_ERROR")
    assert sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before
    # La seule commande acceptée est au prix du menu.
    ok = client.post("/v1/restaurants/1/orders", json={"items": [{"menu_item_id": item, "quantity": 2}]}).json()
    price = sql.execute("SELECT price_cents FROM menu_items WHERE id = ?", (item,)).fetchone()[0]
    assert ok["total_cents"] == 2 * price


def test_statut_inexistant_422(anonymous, sql):
    order_id = sql.execute("SELECT id FROM orders WHERE courier_id = 1 AND status = 'paid' LIMIT 1").fetchone()["id"]
    r = anonymous.patch(f"/v1/orders/{order_id}", json={"status": "rembourse"}, headers=auth("chloe"))
    assert_error(r, 422, "VALIDATION_ERROR")
    assert sql.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()[0] == "paid"


# ====================================================================== Étape 8 : injection SQL
def test_recherche_par_nom(client):
    r = client.get("/v1/restaurants", params={"q": "piz"})
    assert r.status_code == 200
    assert [x["name"] for x in r.json()["data"]] == ["Pizza Nostra"]


@pytest.mark.parametrize("payload", ["' OR '1'='1", "%' OR '1'='1", "%", "_", "'; DROP TABLE restaurants; --"])
def test_attaque_injection_sql_dans_la_recherche(client, sql, payload):
    """Attaque (cas 7) : faire dire autre chose à la requête. Résultat : 0 restaurant, table intacte."""
    r = client.get("/v1/restaurants", params={"q": payload})
    assert r.status_code == 200
    assert r.json()["data"] == []
    assert sql.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 3


def _sql_fstring_holes() -> list[tuple[str, int, str]]:
    """Toutes les valeurs collées ({...}) dans le texte SQL des appels execute() du projet."""
    holes = []
    for path in (ROOT / "app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("execute", "executemany", "executescript"):
                if node.args and isinstance(node.args[0], ast.JoinedStr):
                    for part in node.args[0].values:
                        if isinstance(part, ast.FormattedValue):
                            holes.append((path.name, node.lineno, ast.unparse(part.value)))
                elif node.args and not isinstance(node.args[0], (ast.Constant, ast.Name)):
                    holes.append((path.name, node.lineno, ast.unparse(node.args[0])))
    return holes


def test_aucune_requete_construite_avec_du_texte_recu():
    """Les seuls morceaux collés dans du SQL sont nos propres constantes (listes de colonnes,
    conditions écrites dans le code, suites de « ? »). Toute VALEUR passe en paramètre."""
    allowed = {"ORDER_COLUMNS", "PAYMENT_COLUMNS", "MY_PROFILE_COLUMNS", "PARTNER_COLUMNS", "GRANT_COLUMNS", "where", "placeholders",
               "SCHEMA"}
    unexpected = [h for h in _sql_fstring_holes() if h[2] not in allowed]
    assert unexpected == []


def test_les_conditions_collees_sont_des_constantes(client):
    """`where` vient de visibility() : texte FIXE choisi selon le rôle, valeurs en paramètres."""
    from app.routers.orders import visibility

    for name in ("alice", "chloe", "admin"):
        p = security.principal_from_claims(security.decode_token(token_for(name)))
        where, params = visibility(p)
        assert where in {"1 = 1", "courier_id = ?", "user_id = ?"}
        assert where.count("?") == len(params)


# ====================================================================== Étape 9 : aucun secret dans le code
def test_api_refuse_de_demarrer_sans_cle_ou_avec_une_cle_courte(monkeypatch):
    monkeypatch.delenv("MIAMZY_JWT_SECRET")
    with pytest.raises(RuntimeError):
        config.jwt_secret()
    monkeypatch.setenv("MIAMZY_JWT_SECRET", "trop-courte")
    with pytest.raises(RuntimeError):
        config.jwt_secret()


def test_la_cle_de_signature_n_est_pas_dans_le_code():
    secret = config.jwt_secret()
    for path in [*(ROOT / "app").rglob("*.py"), *(ROOT / "scripts").rglob("*"), ROOT / ".env.example"]:
        if path.is_file():
            assert secret not in path.read_text(encoding="utf-8", errors="ignore")
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "MIAMZY_JWT_SECRET=\n" in example and "MIAMZY_DEMO_PASSWORD=\n" in example  # clés sans valeur


# ====================================================================== Étape 10 : jeton partenaire
@pytest.fixture
def partner(anonymous):
    r = anonymous.post("/v1/admin/partner-tokens", json={"partner_name": "StatResto", "restaurant_id": 1},
                       headers=auth("admin"))
    assert r.status_code == 201, r.text
    return r.json()


def test_partenaire_lit_les_commandes_de_son_restaurant(anonymous, partner):
    r = anonymous.get("/v1/restaurants/1/orders", headers=bearer(partner["access_token"]))
    assert r.status_code == 200
    assert r.json()["data"] and {o["restaurant_id"] for o in r.json()["data"]} == {1}


def test_attaque_partenaire_tente_d_ecrire_403(anonymous, sql, partner):
    h = {**bearer(partner["access_token"]), "Idempotency-Key": "cle-partenaire"}
    before = sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    pending = sql.execute("SELECT id FROM orders WHERE restaurant_id = 1 AND status = 'pending' LIMIT 1").fetchone()["id"]
    assert_error(anonymous.post("/v1/restaurants/1/orders", json={"items": [{"menu_item_id": 1, "quantity": 1}]},
                                headers=h), 403, "FORBIDDEN")
    assert_error(anonymous.post(f"/v1/orders/{pending}/payments", json={"method": "card"}, headers=h), 403, "FORBIDDEN")
    assert_error(anonymous.patch(f"/v1/orders/{pending}", json={"status": "delivered"}, headers=h), 403, "FORBIDDEN")
    assert_error(anonymous.get("/v1/orders", headers=h), 403, "FORBIDDEN")
    assert_error(anonymous.get("/v1/admin/orders", headers=h), 403, "FORBIDDEN")
    assert sql.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before
    assert sql.execute("SELECT status FROM orders WHERE id = ?", (pending,)).fetchone()[0] == "pending"


def test_attaque_partenaire_lit_un_autre_restaurant_403(anonymous, partner):
    assert_error(anonymous.get("/v1/restaurants/2/orders", headers=bearer(partner["access_token"])), 403, "FORBIDDEN")


def test_jeton_partenaire_revoque_refuse_les_autres_intacts(anonymous, partner):
    other = anonymous.post("/v1/admin/partner-tokens", json={"partner_name": "Autre", "restaurant_id": 2},
                           headers=auth("admin")).json()
    assert anonymous.delete(f"/v1/admin/partner-tokens/{partner['id']}", headers=auth("admin")).status_code == 204
    assert_error(anonymous.get("/v1/restaurants/1/orders", headers=bearer(partner["access_token"])), 401, "TOKEN_REVOKED")
    assert anonymous.get("/v1/restaurants/2/orders", headers=bearer(other["access_token"])).status_code == 200


def test_seul_l_admin_emet_un_jeton_partenaire(anonymous, sql):
    r = anonymous.post("/v1/admin/partner-tokens", json={"partner_name": "X", "restaurant_id": 1}, headers=auth("alice"))
    assert_error(r, 403, "FORBIDDEN")
    assert sql.execute("SELECT COUNT(*) FROM partner_tokens").fetchone()[0] == 0


def test_le_jeton_partenaire_n_est_pas_stocke(anonymous, sql, partner):
    stored = " ".join(str(v) for row in sql.execute("SELECT * FROM partner_tokens") for v in tuple(row))
    assert partner["access_token"] not in stored


# ====================================================================== Bonus : livreurs
def test_livreur_n_envoie_que_sa_position(anonymous):
    assert anonymous.put("/v1/couriers/1/position", json={"lat": 1, "lng": 1}, headers=auth("chloe")).status_code == 200
    assert_error(anonymous.put("/v1/couriers/2/position", json={"lat": 1, "lng": 1}, headers=auth("chloe")), 403, "FORBIDDEN")
    assert_error(anonymous.put("/v1/couriers/1/position", json={"lat": 1, "lng": 1}, headers=auth("alice")), 403, "FORBIDDEN")


def test_inconnu_ne_bloque_pas_le_vrai_livreur(anonymous, monkeypatch):
    """Un inconnu inonde la route du livreur 1 : son propre compteur se vide, pas celui du livreur."""
    from app import ratelimit

    monkeypatch.setattr(ratelimit.courier_limiter, "clock", lambda: 1_000_000.0)
    for _ in range(10):
        anonymous.put("/v1/couriers/1/position", json={"lat": 1, "lng": 1})
    assert anonymous.put("/v1/couriers/1/position", json={"lat": 1, "lng": 1}, headers=auth("chloe")).status_code == 200
