# Miamzy API (TP Web Services)

API de livraison de repas en **FastAPI + SQLite**.

Tous les livrables sont à la racine du dépôt, et toutes les commandes ci-dessous se lancent depuis cette racine.

| Fichier | Rôle |
|---|---|
| [`REPONSES.md`](REPONSES.md) | partie 1 : réponses aux études de cas |
| [`CONTRAT.md`](CONTRAT.md) / [`openapi.json`](openapi.json) | **le contrat** : routes, entrées, sorties, erreurs (Markdown lisible + OpenAPI généré depuis le code) |
| [`DECISIONS.md`](DECISIONS.md) | journal des décisions, chacune avec son « parce que » |
| [`PROMPTS.md`](PROMPTS.md) | journal des prompts (IA utilisée) |
| [`preuves/`](preuves/) | preuves de chaque étape (sorties curl, table `payments`, tests) |
| `app/` | le code : `main.py` (app + middleware de limite), `routers/`, `errors.py`, `ratelimit.py`, `db.py`, `seed.py` |
| `tests/` | les tests automatisés |
| `scripts/` | génération des preuves, boucle de 200 requêtes, simulation de livreurs |

## Lancer avec Docker (le plus simple)

```bash
docker compose up --build          # http://127.0.0.1:8000/docs
```

Au premier lancement, la base est remplie automatiquement (20 restaurants, 5 000 commandes…). Elle est conservée dans le volume `miamzy-data` entre deux lancements.

| Besoin | Commande |
|---|---|
| Lancer en arrière-plan / arrêter | `docker compose up -d --build` / `docker compose down` |
| Repartir d'une base neuve (avant une démo) | `RESEED=1 docker compose up --build` |
| Voir les requêtes SQL (étape 3) | `MIAMZY_SQL_LOG=1 docker compose up`, puis `docker compose logs -f` |
| Lancer les tests dans le conteneur | `docker compose run --rm api pytest` |

Le conteneur fait tourner un seul processus uvicorn : les compteurs de limite de débit sont en mémoire (voir DECISIONS.md, étape 6).

## Installation sans Docker

Python 3.11 ou plus récent.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows : .venv\Scripts\activate
pip install -r requirements.txt
```

## Lancer l'API

```bash
python -m app.seed                 # crée miamzy.db : 20 restaurants, 5 000 commandes, 50 utilisateurs…
uvicorn app.main:app --reload      # http://127.0.0.1:8000
```

- Doc interactive (Swagger) : http://127.0.0.1:8000/docs
- Pour voir les requêtes SQL envoyées à la base (étape 3) : `MIAMZY_SQL_LOG=1 uvicorn app.main:app`

## Lancer les tests

```bash
pytest
```

Les tests utilisent une base temporaire : ils ne touchent pas `miamzy.db`.

## Exemples curl

```bash
# 1. Lister (page suivante : ?cursor=<next_cursor>)
curl "http://127.0.0.1:8000/v1/orders?limit=5"
# 2. Consulter
curl http://127.0.0.1:8000/v1/orders/42
# 3. Créer (201 + Location), avec un code promo facultatif
curl -i -X POST http://127.0.0.1:8000/v1/restaurants/1/orders \
  -H "Content-Type: application/json" \
  -d '{"user_id": 1, "items": [{"menu_item_id": 1, "quantity": 2}], "promo_code": "BIENVENUE10"}'
# 4. Payer la commande créée juste avant (remplacez 5001 par son id) : 3 envois avec la même clé = 1 seul paiement
curl -i -X POST http://127.0.0.1:8000/v1/orders/5001/payments \
  -H "Content-Type: application/json" -H "Idempotency-Key: 6f1c2b7e-1111-4c4c-9e9e-123456789abc" \
  -d '{"method": "card"}'
# 5. Profil
curl http://127.0.0.1:8000/v1/users/1
# Bonus : position d'un livreur
curl -X PUT http://127.0.0.1:8000/v1/couriers/1/position -H "Content-Type: application/json" -d '{"lat": 48.85, "lng": 2.35}'
curl http://127.0.0.1:8000/v1/couriers/1/position
```

Codes promo de démo : `BIENVENUE10` (−10 %), `MIAMZY20` (−20 %), `NOEL2025` (expiré).

## Régénérer les preuves

API lancée dans un autre terminal (sur une base fraîche) :

```bash
./scripts/preuves.sh                       # écrit preuves/etape1..9_*.txt
./scripts/rafale.sh                        # étape 6 : 200 requêtes, comptage des 200 et 429
python scripts/simuler_livreurs.py         # bonus : 2 livreurs simulés
python scripts/export_openapi.py           # met à jour openapi.json
```

Relancez `python -m app.seed` avant une démo : la limite de débit est remise à zéro au redémarrage de l'API, mais la base garde les commandes et paiements de l'essai précédent.

## Sabotage (preuve que les tests protègent vraiment)

Retirez une protection, lancez `pytest`, constatez le rouge, puis annulez la modification (`git checkout app/`).

| Sabotage | Fichier | Test(s) qui passent au rouge |
|---|---|---|
| Supprimer `limit = min(limit, config.PAGE_MAX)` | `app/routers/orders.py` | `test_liste_plafonnee_meme_si_on_demande_100000`, `test_liste_ne_lit_que_la_page_demandee` |
| Remplacer `if existing is not None:` par `if False:` | `app/routers/orders.py` | `test_meme_paiement_envoye_3_fois_cree_un_seul_paiement` (la contrainte UNIQUE déclenche une erreur) |
| Supprimer le `raise _order_not_found(order_id)` de `get_order` | `app/routers/orders.py` | `test_commande_inconnue_renvoie_404`… |
| Remplacer `allowed=count <= self.limit` par `allowed=True` | `app/ratelimit.py` | `test_au_dela_de_la_limite_429_avec_delai`, `test_requete_refusee_ne_touche_pas_la_base`, test livreurs |
| `SELECT *`, `return dict(row)` **et** retirer `response_model` | `app/routers/users.py` | `test_profil_ne_contient_ni_email_ni_telephone_ni_mot_de_passe` |

Dans le dernier cas, un seul des trois changements ne suffit pas : la protection est faite de plusieurs barrières (voir DECISIONS.md, étape 5).
