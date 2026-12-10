"""Remplit la base : 20 restaurants, 5 000 commandes, 50 utilisateurs, 10 livreurs, codes promo.

Usage : python -m app.seed            (recrée miamzy.db à partir de zéro)
Données déterministes (graine fixe) : tout le monde dans le groupe a la même base.
"""
import hashlib
import os
import random
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, db

RESTAURANTS = [
    ("Chez Lulu", "Paris"), ("Le Petit Wok", "Paris"), ("Pizza Nostra", "Lyon"), ("Sushi Kaze", "Lyon"),
    ("Burger Factory", "Lille"), ("Taj Mahal", "Lille"), ("La Crêperie", "Rennes"), ("Taco Loco", "Nantes"),
    ("Le Bouchon", "Lyon"), ("Pho Saigon", "Paris"), ("Kebab Express", "Marseille"), ("Green Bowl", "Bordeaux"),
    ("Pasta Mia", "Nice"), ("Le Grill", "Toulouse"), ("Bao Bao", "Paris"), ("Couscous Royal", "Marseille"),
    ("Poke Hana", "Bordeaux"), ("La Tartine", "Strasbourg"), ("Ramen Ya", "Toulouse"), ("Falafel & Co", "Nantes"),
]
DISHES = [
    "Plat du jour", "Burger classique", "Pizza margherita", "Salade César", "Pad thaï", "Ramen shoyu",
    "Curry végétarien", "Tacos poulet", "Bowl saumon", "Lasagnes", "Frites maison", "Tiramisu",
    "Cookie", "Limonade", "Thé glacé", "Eau pétillante",
]
FIRST_NAMES = ["Alice", "Bilal", "Chloé", "David", "Emma", "Farid", "Gaëlle", "Hugo", "Inès", "Jules",
               "Karim", "Léa", "Malo", "Nora", "Oscar", "Paul", "Quentin", "Rose", "Sami", "Théo"]
LAST_NAMES = ["Martin", "Bernard", "Dubois", "Durand", "Leroy", "Moreau", "Simon", "Laurent", "Michel", "Garcia"]


def hash_password(password: str, iterations: int) -> str:
    """PBKDF2-SHA256 salé (bibliothèque standard). On stocke : algo$itérations$sel$hash."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def seed(
    db_path: str,
    n_restaurants: int = 20,
    n_users: int = 50,
    n_orders: int = 5000,
    n_couriers: int = 10,
    hash_iterations: int = 100_000,
    rng_seed: int = 42,
) -> None:
    rng = random.Random(rng_seed)
    for suffix in ("", "-wal", "-shm"):
        Path(db_path + suffix).unlink(missing_ok=True)

    conn = db.connect(db_path)
    db.init_schema(conn)
    start = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)

    with db.immediate_transaction(conn):
        conn.executemany(
            "INSERT INTO restaurants (id, name, city) VALUES (?, ?, ?)",
            [(i + 1, *RESTAURANTS[i % len(RESTAURANTS)]) for i in range(n_restaurants)],
        )
        menu: dict[int, list[tuple[int, str, int]]] = {}
        menu_rows = []
        item_id = 1
        for r in range(1, n_restaurants + 1):
            menu[r] = []
            for dish in rng.sample(DISHES, 8):
                price = rng.randrange(250, 2200, 10)
                menu[r].append((item_id, dish, price))
                menu_rows.append((item_id, r, dish, price))
                item_id += 1
        conn.executemany(
            "INSERT INTO menu_items (id, restaurant_id, name, price_cents) VALUES (?, ?, ?, ?)", menu_rows
        )

        users = []
        for u in range(1, n_users + 1):
            first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
            users.append((
                u,
                f"{first} {last[0]}.",
                f"{first.lower()}.{last.lower()}{u}@example.com",
                f"+33 6 {rng.randrange(10, 99)} {rng.randrange(10, 99)} {rng.randrange(10, 99)} {rng.randrange(10, 99)}",
                hash_password(f"motdepasse{u}", hash_iterations),
                _iso(start - timedelta(days=rng.randrange(1, 700))),
            ))
        conn.executemany(
            "INSERT INTO users (id, display_name, email, phone, password_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            users,
        )

        conn.executemany(
            "INSERT INTO promo_codes (code, percent_off, active) VALUES (?, ?, ?)",
            [("BIENVENUE10", 10, 1), ("MIAMZY20", 20, 1), ("NOEL2025", 30, 0)],
        )

        conn.executemany(
            "INSERT INTO couriers (id, display_name) VALUES (?, ?)",
            [(c, f"Livreur {c}") for c in range(1, n_couriers + 1)],
        )

        orders, items, payments = [], [], []
        when = start
        for o in range(1, n_orders + 1):
            when += timedelta(minutes=rng.randrange(1, 90))
            r = rng.randrange(1, n_restaurants + 1)
            chosen = rng.sample(menu[r], rng.randrange(1, 5))
            subtotal = 0
            for mid, name, price in chosen:
                qty = rng.randrange(1, 4)
                subtotal += price * qty
                items.append((o, mid, name, price, qty))
            paid = rng.random() < 0.8
            orders.append((o, rng.randrange(1, n_users + 1), r, "paid" if paid else "pending",
                           subtotal, 0, subtotal, None, _iso(when)))
            if paid:
                key = str(uuid.UUID(int=rng.getrandbits(128), version=4))
                fp = hashlib.sha256(f"{o}|card".encode()).hexdigest()
                payments.append((o, subtotal, config.CURRENCY, "card", "succeeded", key, fp,
                                 _iso(when + timedelta(minutes=1))))
        conn.executemany(
            "INSERT INTO orders (id, user_id, restaurant_id, status, subtotal_cents, discount_cents, total_cents, "
            "promo_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            orders,
        )
        conn.executemany(
            "INSERT INTO order_items (order_id, menu_item_id, name, unit_price_cents, quantity) VALUES (?, ?, ?, ?, ?)",
            items,
        )
        conn.executemany(
            "INSERT INTO payments (order_id, amount_cents, currency, method, status, idempotency_key, "
            "request_fingerprint, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            payments,
        )
    conn.close()


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MIAMZY_DB", config.DB_PATH)
    seed(path)
    print(f"Base créée : {path} (20 restaurants, 50 utilisateurs, 5000 commandes, 10 livreurs)")
