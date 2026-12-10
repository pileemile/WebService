"""Réglages de l'API. Tout est ici pour pouvoir le justifier dans DECISIONS.md."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Base SQLite (fichier). Surchargeable par variable d'environnement (les tests utilisent une base temporaire).
DB_PATH = os.environ.get("MIAMZY_DB", str(BASE_DIR / "miamzy.db"))

# MIAMZY_SQL_LOG=1 affiche chaque requête SQL envoyée à la base (preuve de l'étape 3).
SQL_LOG = os.environ.get("MIAMZY_SQL_LOG") == "1"

# Étape 3 : pagination
PAGE_DEFAULT = 20
PAGE_MAX = 100

# Étape 6 : limitation de débit (par client, fenêtre fixe)
RATE_LIMIT_REQUESTS = 100
RATE_LIMIT_WINDOW_SECONDS = 60

# Étape 9 (bonus) : un livreur envoie normalement 1 position / 5 s.
# On tolère 2 positions par seconde (rattrapage réseau), au-delà -> 429.
COURIER_LIMIT_REQUESTS = 2
COURIER_LIMIT_WINDOW_SECONDS = 1

CURRENCY = "EUR"
