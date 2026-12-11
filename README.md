# Miamzy API (TP Web Services)

API de livraison de repas en **FastAPI + SQLite**, sécurisée au bloc 2 : comptes et rôles, jetons JWT, contrôle d'accès fermé par défaut.

Tous les livrables sont à la racine du dépôt, et toutes les commandes ci-dessous se lancent depuis cette racine.

| Fichier | Rôle |
|---|---|
| [`REPONSES.md`](REPONSES.md) | TP 1, partie 1 : réponses aux études de cas |
| `REPONSES-BLOC2.md` | bloc 2, partie 1 : études de cas (à rédiger par le groupe, **sans IA**) |
| [`CONTRAT.md`](CONTRAT.md) / [`openapi.json`](openapi.json) | **le contrat** : routes, entrées, sorties, erreurs (Markdown lisible + OpenAPI généré depuis le code) |
| [`DECISIONS.md`](DECISIONS.md) | journal des décisions (TP 1 puis bloc 2), chacune avec son « parce que » ; tableau rôles / droits |
| [`PROMPTS.md`](PROMPTS.md) | journal des prompts (IA utilisée) |
| [`preuves/`](preuves/) | preuves du TP 1 ; [`preuves/bloc2/`](preuves/bloc2/) : preuves des étapes 1 à 11 du bloc 2 |
| [`.env.example`](.env.example) | modèle du fichier de secrets `.env` (sans valeurs) |
| `app/` | le code : `main.py` (app + middleware de limite), `security.py` (mots de passe, jetons), `policy.py` (qui a le droit de quoi), `routers/`, `errors.py`, `ratelimit.py`, `db.py`, `seed.py`, `create_admin.py` |
| `tests/` | les tests automatisés |
| `scripts/` | génération des preuves, boucle de 200 requêtes, simulation de livreurs |

## Configurer les secrets (obligatoire, une fois par machine)

L'API refuse de démarrer sans clé de signature. Les secrets vivent dans `.env`, ignoré par Git :

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"   # à coller dans MIAMZY_JWT_SECRET
# puis choisir MIAMZY_DEMO_PASSWORD (12 caractères minimum) : le mot de passe des comptes de démo
```

Chaque membre du groupe génère ses propres valeurs : il n'y a rien à se transmettre.

## Comptes de démo

Créés par `python -m app.seed`, tous avec le mot de passe `MIAMZY_DEMO_PASSWORD` de votre `.env` :

| Rôle | E-mail | Remarque |
|---|---|---|
| client | `alice@miamzy.test` | utilisateur n°1 |
| client | `bilal@miamzy.test` | utilisateur n°2 |
| livreur | `chloe@miamzy.test` | fiche livreur n°1 |
| admin | `admin@miamzy.test` | |

Les 46 autres utilisateurs n'ont pas de mot de passe utilisable. Pour créer un autre administrateur (aucune route de l'API ne le permet) : `python -m app.create_admin <email> "<nom>"`.

## Lancer avec Docker (le plus simple)

```bash
docker compose up --build          # http://127.0.0.1:8000/docs  (lit .env)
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
python -m app.seed                 # (re)crée miamzy.db : 20 restaurants, 5 000 commandes, 50 utilisateurs…
uvicorn app.main:app --reload      # http://127.0.0.1:8000
```

Une base créée avant le bloc 2 n'a pas les nouvelles colonnes (rôles, livreurs…) : relancez `python -m app.seed`.

- Doc interactive (Swagger) : http://127.0.0.1:8000/docs — bouton **Authorize** pour coller un jeton
- Pour voir les requêtes SQL envoyées à la base (étape 3) : `MIAMZY_SQL_LOG=1 uvicorn app.main:app`

## Lancer les tests

```bash
pytest
```

Une seule commande lance les 95 tests : ceux du TP 1 (`tests/test_api.py`), les tests d'attaque du bloc 2 (`tests/test_securite.py`) et ceux du bonus (`tests/test_bonus_oauth.py`). Ils utilisent une base temporaire, une clé de signature et un mot de passe de démo tirés au hasard : ils ne touchent ni `miamzy.db` ni votre `.env`.

## Exemples curl

```bash
API=http://127.0.0.1:8000
# 0. Se connecter (le jeton est valable 15 min) — remplacez <mot de passe> par MIAMZY_DEMO_PASSWORD
TOKEN=$(curl -s -X POST $API/v1/auth/login -H "Content-Type: application/json" \
  -d '{"email": "alice@miamzy.test", "password": "<mot de passe>"}' | python -c "import json,sys; print(json.load(sys.stdin)['access_token'])")
AUTH="Authorization: Bearer $TOKEN"

# 1. Lister MES commandes (page suivante : ?cursor=<next_cursor>)
curl -H "$AUTH" "$API/v1/orders?limit=5"
# 2. Consulter une de mes commandes (celle d'un autre : 404)
curl -H "$AUTH" $API/v1/orders/161
# 3. Créer (201 + Location), avec un code promo facultatif. L'utilisateur vient du jeton.
curl -i -X POST $API/v1/restaurants/1/orders -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"items": [{"menu_item_id": 1, "quantity": 2}], "promo_code": "BIENVENUE10"}'
# 4. Payer la commande créée juste avant (remplacez 5001 par son id) : 3 envois avec la même clé = 1 seul paiement
curl -i -X POST $API/v1/orders/5001/payments -H "$AUTH" \
  -H "Content-Type: application/json" -H "Idempotency-Key: 6f1c2b7e-1111-4c4c-9e9e-123456789abc" \
  -d '{"method": "card"}'
# 5. Mon profil
curl -H "$AUTH" $API/v1/users/me
# Recherche de restaurants
curl -H "$AUTH" "$API/v1/restaurants?q=piz"
# Sans jeton : 401
curl -i $API/v1/orders
```

Livreur (`chloe@miamzy.test`) : `PUT /v1/couriers/1/position` et `PATCH /v1/orders/{id}` `{"status": "delivered"}`. Admin : `GET /v1/admin/orders`, `POST /v1/admin/partner-tokens`.

Codes promo de démo : `BIENVENUE10` (−10 %), `MIAMZY20` (−20 %), `NOEL2025` (expiré).

## Bonus : l'écran d'autorisation (démo dans le navigateur)

Trois terminaux, depuis la racine du dépôt :

```bash
uvicorn app.main:app --port 8000                              # 1. l'API Miamzy
python scripts/appli_partenaire.py http://127.0.0.1:8000 8001  # 2. l'appli partenaire « Budget Repas »
```

3. Ouvrez http://127.0.0.1:8001, cliquez **Connecter mon compte Miamzy**. Sur la page Miamzy, saisissez `alice@miamzy.test` et le mot de passe de démo, puis **Autoriser** : Budget Repas affiche les commandes d'Alice.
4. Retirez l'accès (jeton d'Alice obtenu avec `POST /v1/auth/login`) :

```bash
curl -H "$AUTH" $API/v1/users/me/authorizations                 # liste des applis autorisées
curl -X DELETE -H "$AUTH" $API/v1/users/me/authorizations/1      # retire l'accès
```

Cliquez **Actualiser** dans Budget Repas : Miamzy répond `401 TOKEN_REVOKED`.

Captures et échanges HTTP, régénérés automatiquement (les deux serveurs lancés, Firefox installé) : `python scripts/preuves_bonus.py http://127.0.0.1:8000 http://127.0.0.1:8001`.

## Régénérer les preuves

**Bloc 2** (`preuves/bloc2/`) : sur une base neuve, API lancée avec ses journaux dans un fichier :

```bash
python -m app.seed
uvicorn app.main:app --no-access-log 2> api.log      # dans un autre terminal
python scripts/preuves_bloc2.py http://127.0.0.1:8000 api.log
```

Le script envoie de vraies requêtes HTTP et écrit un fichier par étape. Les jetons y sont tronqués et le mot de passe de démo masqué. Il bloque le compte de Bilal pendant 15 min (preuve de l'étape 6) : relancez le seed avant de recommencer.

**TP 1** (les scripts du TP 1 appellent l'API sans jeton : ils datent d'avant le bloc 2) — API lancée dans un autre terminal (sur une base fraîche) :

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
| **Bloc 2** : ajouter `"verify_signature": False` dans les `options` de `jwt.decode` | `app/security.py` | les 5 tests de jetons falsifiés ou expirés |
| **Bloc 2** : dans `visibility()`, renvoyer `"1 = 1", ()` pour un client | `app/routers/orders.py` | `test_la_liste_ne_contient_que_mes_commandes`, `test_attaque_idor_commande_d_un_autre_404` |
| **Bloc 2** : construire la recherche avec `"... LIKE '%" + q + "%'"` | `app/routers/restaurants.py` | les 5 tests d'injection, `test_aucune_requete_construite_avec_du_texte_recu` |
| **Bloc 2** : laisser passer une route sans règle dans `enforce_policy` | `app/policy.py` | `test_route_oubliee_est_fermee_meme_pour_l_admin` |
| **Bloc 2** : remplacer `if retry_after is not None:` par `if False:` | `app/routers/auth.py` | `test_attaque_force_brute_bloquee_apres_5_echecs`, `test_blocage_aussi_pour_un_compte_inexistant` |
| **Bloc 2** : ajouter `role: str \| None = None` à `ProfileUpdate` | `app/schemas.py` | `test_attaque_devenir_admin_en_modifiant_son_profil` |

Dans le dernier cas, un seul des trois changements ne suffit pas : la protection est faite de plusieurs barrières (voir DECISIONS.md, étape 5).
