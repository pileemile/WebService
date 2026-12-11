import os
import secrets
import sqlite3

# Bloc 2 : les tests ont LEUR clé de signature et LEUR mot de passe de démo, tirés au hasard à chaque
# lancement. Ils sont posés AVANT d'importer l'app : le .env du développeur n'est jamais utilisé.
os.environ["MIAMZY_JWT_SECRET"] = secrets.token_urlsafe(48)
DEMO_PASSWORD = "demo-" + secrets.token_urlsafe(12)

import pytest  # noqa: E402
from argon2 import PasswordHasher  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, ratelimit, security, seed  # noqa: E402
from app.main import app  # noqa: E402

# Argon2 avec des paramètres minimaux dans les tests : même algorithme, mais 1 ms au lieu de 50 ms.
security.password_hasher = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)

# Comptes de démo créés par le seed : nom -> (id, rôle, id livreur)
ACCOUNTS = {
    "alice": (1, "client", None),
    "bilal": (2, "client", None),
    "chloe": (3, "courier", 1),
    "admin": (4, "admin", None),
}
EMAILS = {"alice": "alice@miamzy.test", "bilal": "bilal@miamzy.test", "chloe": "chloe@miamzy.test",
          "admin": "admin@miamzy.test"}


def token_for(name: str) -> str:
    """Jeton signé avec la clé de l'API, comme l'émettrait POST /v1/auth/login."""
    user_id, role, courier_id = ACCOUNTS[name]
    return security.create_user_token(user_id, role, courier_id)[0]


def auth(name: str) -> dict:
    return {"Authorization": f"Bearer {token_for(name)}"}


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Chaque test a sa propre base, toute neuve (pas d'effet de bord entre tests)."""
    path = str(tmp_path / "test.db")
    monkeypatch.setattr(config, "DB_PATH", path)
    # 250 commandes : plus que PAGE_MAX (100), pour pouvoir tester le plafond.
    seed.seed(path, n_restaurants=3, n_users=5, n_orders=250, n_couriers=3, demo_password=DEMO_PASSWORD)
    return path


@pytest.fixture
def anonymous(db_path):
    """Client HTTP SANS jeton : pour vérifier les 401."""
    ratelimit.reset_all()
    with TestClient(app) as c:
        yield c
    ratelimit.reset_all()


@pytest.fixture
def client(anonymous):
    """Client HTTP connecté en tant qu'Alice (cliente, id 1) : les tests du TP 1 tournent avec elle."""
    anonymous.headers.update(auth("alice"))
    yield anonymous
    anonymous.headers.pop("Authorization", None)


@pytest.fixture
def sql(db_path):
    """Accès direct à la base pour vérifier ce qui y est VRAIMENT écrit."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()


def menu_item_of(sql, restaurant_id: int) -> int:
    return sql.execute(
        "SELECT id FROM menu_items WHERE restaurant_id = ? ORDER BY id LIMIT 1", (restaurant_id,)
    ).fetchone()["id"]


@pytest.fixture
def new_order(client, sql):
    """Fabrique une commande neuve (non payée) pour Alice et renvoie son JSON."""

    def _make(promo_code: str | None = None, quantity: int = 2, headers: dict | None = None):
        body = {"items": [{"menu_item_id": menu_item_of(sql, 1), "quantity": quantity}]}
        if promo_code is not None:
            body["promo_code"] = promo_code
        r = client.post("/v1/restaurants/1/orders", json=body, headers=headers)
        assert r.status_code == 201, r.text
        return r.json()

    return _make
