"""Étape 8 : le filet de sécurité. Lancer : pytest

Chaque test vérifie UNE protection, et échoue si on la retire (voir README, section « sabotage »).
"""
import pytest

from app import config, db, ratelimit

from .conftest import menu_item_of

ERROR_KEYS = {"code", "message", "details"}


def assert_error(response, status: int, code: str):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == ERROR_KEYS
    assert body["error"]["code"] == code
    assert body["error"]["message"]


# ------------------------------------------------------------ Étape 1 : les routes répondent
def test_creer_commande_renvoie_201_et_location(client, sql):
    item = menu_item_of(sql, 1)
    r = client.post("/v1/restaurants/1/orders", json={"user_id": 1, "items": [{"menu_item_id": item, "quantity": 3}]})
    assert r.status_code == 201
    order = r.json()
    assert r.headers["location"] == f"/v1/orders/{order['id']}"
    price = sql.execute("SELECT price_cents FROM menu_items WHERE id = ?", (item,)).fetchone()[0]
    assert order["total_cents"] == 3 * price
    assert order["status"] == "pending"
    assert client.get(r.headers["location"]).json() == order


# ------------------------------------------------------------ Étape 2 : des erreurs qui disent la vérité
def test_commande_inconnue_renvoie_404(client):
    assert_error(client.get("/v1/orders/999999"), 404, "ORDER_NOT_FOUND")


def test_panier_vide_refuse_avec_message(client):
    r = client.post("/v1/restaurants/1/orders", json={"user_id": 1, "items": []})
    assert_error(r, 422, "EMPTY_CART")
    assert r.json()["error"]["details"][0]["field"] == "body.items"


def test_json_illisible_renvoie_400_et_pas_500(client):
    r = client.post(
        "/v1/restaurants/1/orders", content=b'{"user_id": 1, "items": [', headers={"Content-Type": "application/json"}
    )
    assert_error(r, 400, "INVALID_JSON")


def test_toutes_les_erreurs_ont_la_meme_forme(client):
    responses = [
        client.get("/v1/orders/999999"),  # 404 métier
        client.get("/v1/route-qui-nexiste-pas"),  # 404 du routeur
        client.get("/v1/orders?limit=abc"),  # 422 validation
        client.post("/v1/restaurants/1/orders", json={"user_id": 1, "items": []}),  # 422 métier
    ]
    for r in responses:
        assert r.status_code >= 400
        assert set(r.json()) == {"error"}
        assert set(r.json()["error"]) == ERROR_KEYS


# ------------------------------------------------------------ Étape 3 : une liste qui ne déborde jamais
def test_liste_sans_parametre_renvoie_une_page_et_la_suivante(client):
    first = client.get("/v1/orders").json()
    assert len(first["data"]) == config.PAGE_DEFAULT
    assert first["pagination"]["has_more"] is True

    second = client.get("/v1/orders", params={"cursor": first["pagination"]["next_cursor"]}).json()
    assert len(second["data"]) == config.PAGE_DEFAULT
    first_ids = [o["id"] for o in first["data"]]
    second_ids = [o["id"] for o in second["data"]]
    assert max(second_ids) < min(first_ids)  # pas de doublon, pas de trou


def test_liste_plafonnee_meme_si_on_demande_100000(client):
    r = client.get("/v1/orders", params={"limit": 100_000})
    assert r.status_code == 200
    assert len(r.json()["data"]) == config.PAGE_MAX  # la base de test en contient 250
    assert r.json()["pagination"]["limit"] == config.PAGE_MAX


def test_liste_ne_lit_que_la_page_demandee(client, monkeypatch):
    """La requête SQL envoyée à la base doit contenir un LIMIT, pas tout ramener puis couper en Python."""
    statements = []
    real_connect = db.connect

    def spying_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(db, "connect", spying_connect)
    client.get("/v1/orders", params={"limit": 100_000})
    selects = [s for s in statements if "FROM orders" in s]
    assert selects and all(f"LIMIT {config.PAGE_MAX + 1}" in s for s in selects)


# ------------------------------------------------------------ Étape 4 : un paiement rejouable
def test_meme_paiement_envoye_3_fois_cree_un_seul_paiement(client, sql, new_order):
    order = new_order()
    responses = [
        client.post(f"/v1/orders/{order['id']}/payments", json={"method": "card"}, headers={"Idempotency-Key": "cle-A"})
        for _ in range(3)
    ]
    assert [r.status_code for r in responses] == [201, 201, 201]
    assert responses[0].content == responses[1].content == responses[2].content
    assert responses[0].headers["content-type"] == responses[1].headers["content-type"]
    assert responses[0].headers["content-type"] == responses[2].headers["content-type"]
    assert all("idempotent-replayed" not in response.headers for response in responses)
    count = sql.execute("SELECT COUNT(*) FROM payments WHERE order_id = ?", (order["id"],)).fetchone()[0]
    assert count == 1
    assert client.get(f"/v1/orders/{order['id']}").json()["status"] == "paid"


def test_cle_differente_cree_un_nouveau_paiement(client, sql, new_order):
    o1, o2 = new_order(), new_order()
    before = sql.execute("SELECT COUNT(*) FROM payments").fetchone()[0]
    p1 = client.post(f"/v1/orders/{o1['id']}/payments", json={"method": "card"}, headers={"Idempotency-Key": "cle-1"})
    p2 = client.post(f"/v1/orders/{o2['id']}/payments", json={"method": "card"}, headers={"Idempotency-Key": "cle-2"})
    assert p1.status_code == p2.status_code == 201
    assert p1.json()["id"] != p2.json()["id"]
    assert sql.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == before + 2
    # Nouvelle clé sur une commande déjà payée : pas de second débit.
    again = client.post(f"/v1/orders/{o1['id']}/payments", json={"method": "card"}, headers={"Idempotency-Key": "cle-3"})
    assert_error(again, 409, "ORDER_ALREADY_PAID")


def test_paiement_sans_cle_refuse(client, sql, new_order):
    order = new_order()
    r = client.post(f"/v1/orders/{order['id']}/payments", json={"method": "card"})
    assert_error(r, 400, "IDEMPOTENCY_KEY_MISSING")
    assert sql.execute("SELECT COUNT(*) FROM payments WHERE order_id = ?", (order["id"],)).fetchone()[0] == 0


def test_meme_cle_pour_une_autre_requete_refusee(client, new_order):
    o1, o2 = new_order(), new_order()
    client.post(f"/v1/orders/{o1['id']}/payments", json={"method": "card"}, headers={"Idempotency-Key": "cle-X"})
    r = client.post(f"/v1/orders/{o2['id']}/payments", json={"method": "card"}, headers={"Idempotency-Key": "cle-X"})
    assert_error(r, 422, "IDEMPOTENCY_KEY_REUSED")


# ------------------------------------------------------------ Étape 5 : un profil sans fuite
def test_profil_ne_contient_ni_email_ni_telephone_ni_mot_de_passe(client, sql):
    user = sql.execute("SELECT email, phone, password_hash FROM users WHERE id = 1").fetchone()
    r = client.get("/v1/users/1")
    assert r.status_code == 200
    assert set(r.json()) == {"id", "display_name", "created_at"}
    for secret in (user["email"], user["phone"], user["password_hash"]):
        assert secret not in r.text


def test_aucune_route_commande_ne_renvoie_l_utilisateur_complet(client, sql):
    user = sql.execute("SELECT u.email FROM users u JOIN orders o ON o.user_id = u.id WHERE o.id = 1").fetchone()
    for url in ("/v1/orders/1", "/v1/orders"):
        r = client.get(url)
        assert user["email"] not in r.text
        assert "password" not in r.text


# ------------------------------------------------------------ Étape 6 : un compteur à l'entrée
@pytest.fixture
def frozen_clock(monkeypatch):
    """Fige le temps : la fenêtre ne change pas pendant le test (pas de test instable)."""
    monkeypatch.setattr(ratelimit.client_limiter, "clock", lambda: 1_000_000.0)
    monkeypatch.setattr(ratelimit.courier_limiter, "clock", lambda: 1_000_000.0)


def test_au_dela_de_la_limite_429_avec_delai(client, frozen_clock):
    headers = {"X-API-Key": "client-bavard"}
    codes = [client.get("/v1/users/1", headers=headers).status_code for _ in range(config.RATE_LIMIT_REQUESTS)]
    assert codes == [200] * config.RATE_LIMIT_REQUESTS

    r = client.get("/v1/users/1", headers=headers)
    assert_error(r, 429, "RATE_LIMITED")
    assert int(r.headers["Retry-After"]) > 0

    # Un autre client n'est pas bloqué par le premier.
    assert client.get("/v1/users/1", headers={"X-API-Key": "client-sage"}).status_code == 200


def test_requete_refusee_ne_touche_pas_la_base(client, frozen_clock, monkeypatch):
    headers = {"X-API-Key": "client-bavard"}
    for _ in range(config.RATE_LIMIT_REQUESTS):
        client.get("/v1/orders/1", headers=headers)

    opened = []
    real_connect = db.connect

    def counting_connect(*args, **kwargs):
        opened.append(1)
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(db, "connect", counting_connect)
    r = client.get("/v1/orders/1", headers=headers)
    assert r.status_code == 429
    assert opened == []


# ------------------------------------------------------------ Étape 7 : évolution sans casse
def test_commande_sans_code_promo_identique_a_avant(client, new_order):
    order = new_order()
    # Tous les champs v1.0 sont toujours là, avec le même sens.
    for field in ("id", "restaurant_id", "user_id", "status", "total_cents", "currency", "created_at", "items"):
        assert field in order
    assert order["promo_code"] is None
    assert order["discount_cents"] == 0
    assert order["total_cents"] == order["subtotal_cents"]


def test_code_promo_reduit_le_prix(client, new_order):
    without = new_order(quantity=2)
    with_promo = new_order(promo_code="BIENVENUE10", quantity=2)
    assert with_promo["subtotal_cents"] == without["total_cents"]
    assert with_promo["discount_cents"] == without["total_cents"] * 10 // 100
    assert with_promo["total_cents"] == without["total_cents"] - with_promo["discount_cents"]


def test_code_promo_inconnu_ou_expire_refuse(client, sql):
    item = menu_item_of(sql, 1)
    for code in ("NIMPORTEQUOI", "NOEL2025"):
        r = client.post(
            "/v1/restaurants/1/orders",
            json={"user_id": 1, "items": [{"menu_item_id": item, "quantity": 1}], "promo_code": code},
        )
        assert_error(r, 422, "INVALID_PROMO_CODE")


# ------------------------------------------------------------ Bonus étape 9 : le téléphone du livreur
def test_livreur_trop_bavard_429_sans_ralentir_les_autres(client, frozen_clock):
    pos = {"lat": 48.85, "lng": 2.35}
    codes = [client.put("/v1/couriers/1/position", json=pos).status_code for _ in range(50)]
    assert codes.count(200) == config.COURIER_LIMIT_REQUESTS
    assert codes.count(429) == 50 - config.COURIER_LIMIT_REQUESTS

    r = client.put("/v1/couriers/2/position", json={"lat": 45.76, "lng": 4.83})
    assert r.status_code == 200
    got = client.get("/v1/couriers/2/position").json()
    assert (got["lat"], got["lng"]) == (45.76, 4.83)
