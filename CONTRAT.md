# Contrat de l'API Miamzy — v1

> Version du contrat : **2.1.0** (bloc 2 : authentification et rôles) (voir le [journal des versions](#journal-des-versions)).
> Contrat lisible par une machine : [`openapi.json`](openapi.json), généré depuis le code (`python scripts/export_openapi.py`), et la doc interactive sur `http://127.0.0.1:8000/docs`.

## Conventions

| Sujet | Règle |
|---|---|
| Base URL | `http://<hôte>/v1` : toutes les routes sont versionnées |
| Format | JSON (`Content-Type: application/json`), UTF-8 |
| Prix | **centimes d'euro, entiers** (`1250` = 12,50 €). Champs suffixés `_cents`, devise dans `currency` (`"EUR"`) |
| Dates | **ISO 8601 en UTC**, à la seconde : `2026-11-20T10:15:00Z` |
| Identifiants | entiers positifs |
| URL | des noms, pas de verbes : l'action est portée par la méthode HTTP |
| Authentification | **obligatoire** sauf `POST /v1/auth/register` et `POST /v1/auth/login`. En-tête `Authorization: Bearer <jeton>` ; jeton JWT HS256 valable **15 min** (voir [Authentification](#authentification-bloc-2)) |
| Limite de débit | 100 requêtes / 60 s / client. Client = utilisateur du jeton **vérifié**, sinon l'adresse IP (`X-API-Key` n'est plus utilisé). Réponses : `X-RateLimit-Limit`, `X-RateLimit-Remaining` ; en cas de dépassement : `429` + `Retry-After` |

## Forme unique des erreurs

Toutes les erreurs (4xx et 5xx) ont exactement cette forme :

```json
{
  "error": {
    "code": "EMPTY_CART",
    "message": "Le panier est vide : ajoutez au moins un article dans 'items', ...",
    "details": [{ "field": "body.items", "message": "doit contenir au moins 1 article" }]
  }
}
```

`code` est stable : un programme peut s'appuyer dessus. `message` est destiné à un humain. `details` peut être vide.

| HTTP | `code` | Quand |
|---|---|---|
| 400 | `INVALID_JSON` | corps JSON illisible |
| 400 | `IDEMPOTENCY_KEY_MISSING` / `IDEMPOTENCY_KEY_INVALID` | paiement sans en-tête `Idempotency-Key`, ou clé de plus de 255 caractères |
| 401 | `AUTH_REQUIRED` | aucun jeton (en-tête `WWW-Authenticate: Bearer`) |
| 401 | `TOKEN_INVALID` / `TOKEN_EXPIRED` / `TOKEN_REVOKED` | jeton falsifié, mal signé, expiré, ou jeton partenaire révoqué |
| 400 | `INVALID_GRANT`, `INVALID_REQUEST`, `UNSUPPORTED_GRANT_TYPE` | (bonus) échange de code refusé : code inconnu, expiré, déjà utilisé, mauvais `code_verifier`, autre appli |
| 401 | `INVALID_CREDENTIALS` | connexion : e-mail ou mot de passe incorrect (même réponse que le compte existe ou non) |
| 403 | `FORBIDDEN` | jeton valide, mais rôle ou droit insuffisant (ex. un client sur une route admin) |
| 404 | `ORDER_NOT_FOUND`, `RESTAURANT_NOT_FOUND`, `USER_NOT_FOUND`, `COURIER_NOT_FOUND`, `POSITION_NOT_FOUND`, `PARTNER_TOKEN_NOT_FOUND`, `AUTHORIZATION_NOT_FOUND`, `NOT_FOUND` | ressource (ou route) inconnue, **ou qui ne vous appartient pas** |
| 405 | `METHOD_NOT_ALLOWED` | méthode non prévue sur la route |
| 409 | `ORDER_ALREADY_PAID` | paiement d'une commande déjà payée avec une **nouvelle** clé |
| 409 | `EMAIL_ALREADY_USED` | inscription avec un e-mail déjà pris |
| 409 | `INVALID_STATUS_TRANSITION` | `PATCH /v1/orders/{id}` : seule une commande `paid` peut passer à `delivered` |
| 422 | `VALIDATION_ERROR` | champ manquant, de mauvais type, hors bornes, ou inconnu |
| 422 | `EMPTY_CART`, `MENU_ITEM_NOT_FOUND`, `INVALID_PROMO_CODE`, `IDEMPOTENCY_KEY_REUSED` | règle métier non respectée |
| 429 | `RATE_LIMITED` | trop de requêtes, voir `Retry-After` (secondes) |
| 429 | `TOO_MANY_LOGIN_ATTEMPTS` | 5 échecs de connexion sur un compte (ou 20 depuis une IP) en 15 min : blocage 15 min, voir `Retry-After` |
| 500 | `INTERNAL_ERROR` | bug serveur, sans détail technique dans la réponse |

## Routes

Colonne « Qui » : rôles autorisés (voir [le tableau des droits](DECISIONS.md#étape-1--comptes-et-rôles)). Toutes les routes non publiques peuvent aussi répondre `401` (sans jeton ou jeton invalide), `403` (rôle insuffisant) et `429`.

| # | Besoin | Méthode et route | Qui | Entrée | Succès | Erreurs propres |
|---|---|---|---|---|---|---|
| — | S'inscrire | `POST /v1/auth/register` | public | body `Register` | `201` `MyProfile` (rôle `client`) | 409, 422 |
| — | Se connecter | `POST /v1/auth/login` | public | body `{email, password}` | `200` `Token` | 401, 422, 429 |
| 1 | Lister les commandes | `GET /v1/orders` | client (les siennes), livreur (celles qu'il livre), admin (toutes), appli autorisée par un client (celles de ce client) | query `limit` (défaut 20, **plafonné à 100**), `cursor` | `200` `OrderPage` | 422 |
| 2 | Consulter une commande | `GET /v1/orders/{order_id}` | idem | — | `200` `OrderDetail` | 404 |
| 3 | Créer une commande dans un restaurant | `POST /v1/restaurants/{restaurant_id}/orders` | client | body `OrderCreate` | `201` `OrderDetail` + en-tête `Location: /v1/orders/{id}` | 400, 404, 422 |
| 4 | Payer une commande | `POST /v1/orders/{order_id}/payments` | client (sa commande) | en-tête **`Idempotency-Key`** (obligatoire) + body `PaymentCreate` | `201` `Payment` (rejeu : même statut et même corps) | 400, 404, 409, 422 |
| — | Passer une commande à « livrée » | `PATCH /v1/orders/{order_id}` | livreur (ses commandes), admin | body `{"status": "delivered"}` | `200` `OrderDetail` | 404, 409, 422 |
| 5 | Profil utilisateur | `GET /v1/users/{user_id}` | le sien ; admin : tous | — | `200` `UserProfile` | 404 |
| — | Mon profil | `GET /v1/users/me` | tous les rôles | — | `200` `MyProfile` | — |
| — | Modifier mon profil | `PATCH /v1/users/me` | tous les rôles | body `ProfileUpdate` | `200` `MyProfile` | 422 |
| — | Chercher un restaurant | `GET /v1/restaurants` | tous les rôles | query `q` (1 à 50 caractères, facultatif) | `200` `{data: [Restaurant]}` (20 au plus) | 422 |
| — | Commandes d'un restaurant | `GET /v1/restaurants/{restaurant_id}/orders` | admin, partenaire `orders:read` de **ce** restaurant | `limit`, `cursor` | `200` `OrderPage` | 403, 404 |
| — | Toutes les commandes | `GET /v1/admin/orders` | admin | `limit`, `cursor`, `status` (facultatif) | `200` `OrderPage` | 422 |
| — | Émettre un jeton partenaire | `POST /v1/admin/partner-tokens` | admin | body `{partner_name, restaurant_id}` | `201` `PartnerToken` + `access_token` (montré une seule fois) | 404, 422 |
| — | Lister les jetons partenaires | `GET /v1/admin/partner-tokens` | admin | — | `200` liste de `PartnerToken` | — |
| — | Révoquer un jeton partenaire | `DELETE /v1/admin/partner-tokens/{id}` | admin | — | `204` | 404 |
| — | (bonus 12) Page d'autorisation | `GET /v1/oauth/authorize` | public (page HTML) | query `client_id`, `redirect_uri`, `response_type=code`, `scope=orders:read`, `state`, `code_challenge`, `code_challenge_method=S256` | `200` page « Refuser / Autoriser » | 400 (page) |
| — | (bonus 12) Décision du client | `POST /v1/oauth/authorize` | public (formulaire : identifiants Miamzy) | mêmes champs + `email`, `password`, `decision=allow\|deny` | `303` vers `redirect_uri?code=…&state=…` (ou `?error=access_denied`) | 400, 401, 403, 429 (pages) |
| — | (bonus 12) Échanger le code | `POST /v1/oauth/token` | l'appli (PKCE) | formulaire `grant_type=authorization_code`, `code`, `redirect_uri`, `client_id`, `code_verifier` | `200` `{access_token, token_type, expires_in: 3600, scope}` | 400 `INVALID_GRANT`, `INVALID_REQUEST`, `UNSUPPORTED_GRANT_TYPE` |
| — | (bonus 12) Mes applis autorisées | `GET /v1/users/me/authorizations` | client | — | `200` liste `{id, client_id, client_name, scope, created_at, revoked_at}` | — |
| — | (bonus 12) Retirer l'accès d'une appli | `DELETE /v1/users/me/authorizations/{id}` | client (ses accords) | — | `204` ; les jetons de l'appli → `401 TOKEN_REVOKED` | 404 `AUTHORIZATION_NOT_FOUND` |
| 9 | (bonus) Envoyer sa position de livreur | `PUT /v1/couriers/{courier_id}/position` | livreur (**sa** position) | body `CourierPosition` | `200` `CourierPosition` | 404, 422, 429 (2 envois / s / livreur) |
| 9 | (bonus) Lire la position d'un livreur | `GET /v1/couriers/{courier_id}/position` | admin, le livreur, un client dont il livre une commande | — | `200` `CourierPosition` | 404 |

## Authentification (bloc 2)

```http
POST /v1/auth/login
{ "email": "alice@miamzy.test", "password": "..." }

200
{ "access_token": "eyJhbGciOiJIUzI1NiIs...", "token_type": "bearer", "expires_in": 900 }
```

Puis, à chaque requête : `Authorization: Bearer eyJhbGciOiJIUzI1NiIs...`

- Contenu du jeton (lisible par tous, mais signé) : `sub` (id utilisateur), `typ` (`user`), `role` (`client` | `courier` | `admin`), `courier_id` (livreurs), `iss`, `aud`, `iat`, `exp`, `jti`. Jamais d'e-mail ni de mot de passe.
- À l'expiration (15 min) : `401 TOKEN_EXPIRED`, il faut se reconnecter.
- Jeton partenaire (`typ: partner`) : `scope: "orders:read"` et `restaurant_id`. Valable 30 jours, révocable par l'admin.
- Jeton délégué (`typ: delegated`, bonus) : obtenu par une appli après l'accord d'un client sur la page `/v1/oauth/authorize`. `sub` = le client, `scope: "orders:read"`, `grant_id`. Valable 1 h, révocable par le client ; ne lit que **ses** commandes.

## Modèles

### `OrderCreate` (entrée)
| Champ | Type | Obligatoire | Règles |
|---|---|---|---|
| `user_id` | int | **non (obsolète depuis 2.0)** | déduit du jeton. S'il est envoyé, il doit valoir l'id du jeton, sinon `403` |
| `items` | liste de `{menu_item_id: int, quantity: int}` | oui | 1 à 50 lignes, `quantity` 1..50, articles du menu **de ce restaurant** |
| `promo_code` | string \| null | non (**v1.1**) | code actif ; insensible à la casse |

Les champs inconnus sont refusés (`422`), y compris tout champ de prix, de total, de remise ou de statut : le prix est **toujours calculé par le serveur** à partir du menu en base.

### `OrderSummary` (élément de liste) / `OrderDetail` (= Summary + `items`)
| Champ | Type | Depuis |
|---|---|---|
| `id` | int | 1.0 |
| `restaurant_id` | int | 1.0 |
| `user_id` | int (jamais l'utilisateur complet) | 1.0 |
| `status` | `"pending"` \| `"paid"` \| `"delivered"` (**2.0**) | 1.0 |
| `total_cents` | int : montant à payer | 1.0 |
| `currency` | `"EUR"` | 1.0 |
| `created_at` | date ISO 8601 UTC | 1.0 |
| `subtotal_cents` | int : avant réduction | **1.1** |
| `discount_cents` | int : `0` sans code promo | **1.1** |
| `promo_code` | string \| null | **1.1** |
| `courier_id` | int \| null : livreur chargé de la commande (une fois payée) | **2.0** |
| `delivered_at` | date ISO 8601 UTC \| null | **2.0** |
| `items` *(détail seulement)* | liste de `{menu_item_id, name, unit_price_cents, quantity, line_total_cents}` | 1.0 |

### `OrderPage`
```json
{
  "data": [ OrderSummary, ... ],
  "pagination": { "limit": 20, "next_cursor": 4981, "has_more": true }
}
```
Page suivante : `GET /v1/orders?cursor=<next_cursor>` (et le même `limit`). Les commandes sont triées de la plus récente à la plus ancienne. `next_cursor` vaut `null` sur la dernière page.

### `PaymentCreate` (entrée) / `Payment` (sortie)
```json
// POST /v1/orders/5003/payments   +   Idempotency-Key: 47d1ed1d-b009-4fc6-bb70-4904c292f244
{ "method": "card" }                      // "card" | "paypal"

// 201
{ "id": 4012, "order_id": 5003, "amount_cents": 2080, "currency": "EUR",
  "method": "card", "status": "succeeded", "created_at": "2026-11-20T11:05:12Z" }
```
Le montant n'est pas envoyé par le client : c'est le `total_cents` de la commande.

Règles d'idempotence :
- la clé est générée par le **client** (UUID v4 recommandé), une par tentative de paiement, et **réutilisée telle quelle** pour chaque nouvel essai ;
- même clé et même requête → aucun nouveau paiement, la réponse d'origine est renvoyée à l'identique ;
- même clé mais requête différente (autre commande ou autre `method`) → `422 IDEMPOTENCY_KEY_REUSED` ;
- pas de clé → `400 IDEMPOTENCY_KEY_MISSING` ;
- nouvelle clé sur une commande déjà payée → `409 ORDER_ALREADY_PAID`.

### `UserProfile`
```json
{ "id": 1, "display_name": "Paul D.", "created_at": "2024-05-17T08:00:00Z" }
```
L'email, le téléphone et le mot de passe ne sont **jamais** renvoyés aux autres utilisateurs.

### `MyProfile` (mon profil uniquement) / `ProfileUpdate`
```json
{ "id": 1, "display_name": "Alice M.", "created_at": "...", "email": "alice@miamzy.test", "phone": "+33 6 ...", "role": "client" }
```
`PATCH /v1/users/me` n'accepte que `display_name` et `phone`. Tout autre champ (`role`, `email`...) → `422`, rien n'est modifié. Le mot de passe et son empreinte ne sont renvoyés par aucune route.

### `Register` (entrée)
`email` (valide, unique), `password` (12 à 128 caractères), `display_name` (1 à 50), `phone` (facultatif). Pas de champ `role` : un compte créé par inscription est **toujours** un client.

### `CourierPosition` (bonus)
Entrée `{ "lat": 48.8566, "lng": 2.3522 }` (lat −90..90, lng −180..180). Sortie : `{ "courier_id", "lat", "lng", "recorded_at" }`.

## Journal des versions

| Version | Date | Changement | Cassant ? |
|---|---|---|---|
| 1.0.0 | 2026-11-20 | Les 5 besoins, erreurs uniformes, pagination, paiement idempotent, limite de débit | — |
| 1.1.0 | 2026-11-20 | Codes promo : champ **optionnel** `promo_code` en entrée de `POST /v1/restaurants/{id}/orders` ; champs **ajoutés** `subtotal_cents`, `discount_cents`, `promo_code` en sortie. Aucun champ renommé ni supprimé, `total_cents` garde son sens (montant à payer). | **Non** → reste en `/v1` |
| 1.1.0 (bonus) | 2026-11-20 | Routes livreurs `PUT`/`GET /v1/couriers/{id}/position` | Non (ajout) |
| 2.0.0 | 2026-12-11 | Bloc 2 : jeton **obligatoire** sur toutes les routes du TP 1 ; chacun ne voit que ses données (404 sinon) ; rôles client / livreur / admin ; `user_id` du corps de commande obsolète ; nouvelles routes `auth`, `users/me`, `restaurants`, `admin`, `PATCH /orders/{id}` ; statut `delivered`, champs `courier_id` et `delivered_at` | **Oui** (401 sans jeton) — imposé par le passage en production |
| 2.1.0 | 2026-12-11 | Bonus : écran d'autorisation OAuth 2 (`/v1/oauth/authorize`, `/v1/oauth/token`), jetons délégués acceptés en lecture sur `GET /v1/orders` et `GET /v1/orders/{id}`, routes `/v1/users/me/authorizations` | Non (ajout) |
