import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import config, ratelimit, seed
from app.main import app


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Chaque test a sa propre base, toute neuve (pas d'effet de bord entre tests)."""
    path = str(tmp_path / "test.db")
    monkeypatch.setattr(config, "DB_PATH", path)
    # 250 commandes : plus que PAGE_MAX (100), pour pouvoir tester le plafond.
    seed.seed(path, n_restaurants=3, n_users=5, n_orders=250, n_couriers=3, hash_iterations=1_000)
    return path


@pytest.fixture
def client(db_path):
    ratelimit.reset_all()
    with TestClient(app) as c:
        yield c
    ratelimit.reset_all()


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
    """Fabrique une commande neuve (non payée) et renvoie son JSON."""

    def _make(promo_code: str | None = None, quantity: int = 2):
        body = {"user_id": 1, "items": [{"menu_item_id": menu_item_of(sql, 1), "quantity": quantity}]}
        if promo_code is not None:
            body["promo_code"] = promo_code
        r = client.post("/v1/restaurants/1/orders", json=body)
        assert r.status_code == 201, r.text
        return r.json()

    return _make
