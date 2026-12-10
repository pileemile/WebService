# Journal des décisions — API Miamzy

> Règle du TP : pas de réponse sans « parce que ».
> L'IA a exécuté. Chaque décision ci-dessous doit être relue, comprise et assumée par le groupe : modifiez celles avec lesquelles vous n'êtes pas d'accord, et le code avec.

## Étape 0 : choisir et décrire

| Décision | Choix | Parce que… |
|---|---|---|
| Langage | Python 3.11+ | c'est le langage que le groupe maîtrise le mieux : chaque ligne doit pouvoir être expliquée à la démo. |
| Framework | FastAPI | il valide les entrées à partir de types Python (Pydantic), il filtre les sorties avec `response_model` (utile pour l'étape 5) et il génère tout seul un contrat OpenAPI et une doc `/docs` qui suivent le code. |
| Base | SQLite, via le module `sqlite3` de la bibliothèque standard, **sans ORM** | rien à installer. Comme chaque requête SQL est écrite à la main, on peut montrer exactement ce qui est envoyé à la base (étape 3). SQLite suffit pour 5 000 commandes et un seul serveur ; l'étape 6 explique ce qui change avec plusieurs serveurs. |
| Prix | entiers en **centimes d'euro** (`*_cents`) | les flottants arrondissent mal (`0.1 + 0.2 != 0.3`) : une erreur d'un centime sur un paiement, c'est un litige. |
| Dates | ISO 8601 en **UTC** (`2026-11-20T10:15:00Z`) | format standard que tous les langages savent lire, et sans ambiguïté de fuseau. Le client convertit en heure locale. |
| Contrat | `CONTRAT.md` (lisible par un humain) + `openapi.json` (exporté depuis le code) | le Markdown sert à la discussion avec le front ; l'OpenAPI ne peut pas dériver du code puisqu'il est généré à partir de lui. |
| Données | `python -m app.seed` : 20 restaurants, 8 plats par restaurant, 50 utilisateurs, 5 000 commandes (≈ 80 % payées), 10 livreurs, 3 codes promo | graine aléatoire fixe : tout le groupe a la même base, donc les mêmes ids pendant la démo. |

## Étape 1 : les cinq routes

| Décision | Choix | Parce que… |
|---|---|---|
| Version | préfixe `/v1` sur toutes les routes | on pourra publier une `/v2` sans casser les applications déjà installées. |
| Pas de verbe dans l'URL | `POST /v1/orders/{id}/payments` et non `/payOrder` | l'action est portée par la méthode HTTP ; l'URL désigne une ressource (ici, un paiement de la commande). |
| Création de commande | `POST /v1/restaurants/{id}/orders` | le besoin est « créer une commande **dans un restaurant** » : la commande est rattachée à ce restaurant. |
| Code de création | `201 Created` + en-tête `Location: /v1/orders/{id}` | `201` dit qu'une ressource a été créée et `Location` dit où la trouver. Un `200` ne distingue pas une création d'une simple lecture. |
| Prix | calculé par le serveur à partir du menu en base, jamais envoyé par le client | sinon n'importe qui pourrait commander un burger à 1 centime. |
| Corps de la commande | l'utilisateur est désigné par `user_id` | il n'y a pas encore d'authentification (bloc 2). Ensuite, l'utilisateur viendra du jeton et ce champ disparaîtra… dans une `/v2`. |

## Étape 2 : des erreurs qui disent la vérité

| Décision | Choix | Parce que… |
|---|---|---|
| Forme unique | `{"error": {"code", "message", "details"}}` pour **toutes** les erreurs : les nôtres, celles de validation de FastAPI, les 404/405 du routeur et les 500 | le front écrit un seul code de gestion d'erreur. `code` est stable pour un programme, `message` dit à un humain quoi corriger, `details` pointe le champ en cause. |
| Panier vide | `422 EMPTY_CART` | le JSON est lisible et bien formé, c'est son **contenu** qui viole une règle métier : c'est le sens de 422. |
| JSON illisible | `400 INVALID_JSON` (gestionnaire de `RequestValidationError` qui repère `json_invalid`) | la requête elle-même est mal formée. C'est la faute du client, donc jamais 500. |
| Champs inconnus | refusés (`extra="forbid"`) | un champ mal nommé côté front (`qty` au lieu de `quantity`, cas 8 de la partie 1) donne une erreur claire au lieu d'être ignoré sans bruit. |
| 500 | message générique ; le détail ne va que dans les logs serveur | une trace d'erreur renvoyée au client donne des informations à un attaquant. |

## Étape 3 : une liste qui ne déborde jamais

| Décision | Choix | Parce que… |
|---|---|---|
| Taille par défaut | 20 | c'est ce qu'un écran de téléphone affiche, plus un peu de marge pour le défilement. |
| Maximum | 100, **plafonné en silence** (`limit=100000` donne 100 éléments, et `pagination.limit` vaut 100) | le client obtient une réponse utile au lieu d'une erreur, et il voit dans la réponse la taille réellement appliquée. |
| Technique | pagination **par curseur** (`WHERE id < :cursor ORDER BY id DESC LIMIT :n`) plutôt que `OFFSET` | avec `OFFSET 4900`, la base lit puis jette 4 900 lignes, et c'est de plus en plus lent à mesure qu'on avance. Avec le curseur, elle descend dans l'index de la clé primaire et ne lit que la page. Autre avantage : une commande créée pendant la lecture ne décale pas les pages (pas de doublon). |
| `LIMIT n+1` | on demande une ligne de plus que la page | c'est la façon la moins chère de savoir s'il existe une page suivante (`has_more`), sans faire de `COUNT(*)`. |

**Requête réellement envoyée à la base** (log du serveur lancé avec `MIAMZY_SQL_LOG=1`, pour `GET /v1/orders?limit=100000`) :

```sql
SELECT id, restaurant_id, user_id, status, subtotal_cents, discount_cents, total_cents, promo_code, created_at
FROM orders ORDER BY id DESC LIMIT 101
```

Page suivante (`?cursor=4901`) :

```sql
SELECT ... FROM orders WHERE id < 4901 ORDER BY id DESC LIMIT 101
-- EXPLAIN QUERY PLAN : SEARCH orders USING INTEGER PRIMARY KEY (rowid<?)
```

## Étape 4 : un paiement rejouable (étape la plus importante)

| Question | Choix | Parce que… |
|---|---|---|
| Qui crée la clé ? | **le client** (UUID v4), envoyée dans l'en-tête `Idempotency-Key` | seul le client sait que deux envois sont le **même** essai. Si le serveur générait la clé, une réponse perdue en route ferait générer une nouvelle clé au renvoi, et donc un second paiement. |
| Où est-elle stockée ? | dans la table `payments`, colonne `idempotency_key` **UNIQUE**, à côté d'une empreinte de la requête (`sha256(order_id|method)`) | la clé est écrite dans la **même transaction** que le paiement : soit les deux existent, soit aucun. La contrainte UNIQUE est le dernier rempart : même si deux requêtes passaient le contrôle en même temps, la base refuserait la deuxième ligne. |
| Combien de temps ? | aussi longtemps que le paiement, c'est-à-dire indéfiniment | un paiement est conservé de toute façon (comptabilité). Une durée de 24 h, comme chez Stripe, demanderait une table à part et une tâche de nettoyage, pour peu de gain ici. |
| Concurrence | transaction `BEGIN IMMEDIATE` | elle prend le verrou d'écriture dès le début : deux envois simultanés de la même clé sont traités l'un **après** l'autre, et le second voit le paiement créé par le premier. |
| Que renvoie le 2e envoi ? | le même `201` et le même corps que le 1er, sans en-tête spécifique au rejeu | le client obtient le reçu qu'il aurait dû recevoir la première fois. Les en-têtes de limitation de débit restent des métadonnées par requête et peuvent donc varier. |
| Et sans clé ? | `400 IDEMPOTENCY_KEY_MISSING`, avec un message qui explique comment faire | accepter un paiement sans clé, c'est accepter qu'il puisse être doublé. Mieux vaut refuser clairement. |
| Même clé, autre requête | `422 IDEMPOTENCY_KEY_REUSED` | la clé ne doit pas servir à rejouer une requête **différente** (autre commande) ; c'est un bug du client, et on le lui dit. |
| Nouvelle clé, commande déjà payée | `409 ORDER_ALREADY_PAID` | « une clé différente crée un nouveau paiement », oui, mais seulement s'il reste quelque chose à payer : une commande ne se paie pas deux fois. À la démo, on montre « nouvelle clé → nouveau paiement » sur une **autre** commande. |
| Montant | lu dans la commande (`total_cents`), jamais envoyé par le client | le client ne choisit pas combien il paie. |

## Étape 5 : un profil sans fuite

| Décision | Choix | Parce que… |
|---|---|---|
| Champs du profil | `id`, `display_name`, `created_at` | c'est le minimum utile à l'affichage. L'email, le téléphone et le hash du mot de passe ne servent à rien à un autre utilisateur, et un hash qui fuit peut être cassé hors ligne. |
| 1re barrière | `SELECT id, display_name, created_at` : jamais de `SELECT *` | si la donnée n'est pas lue, elle ne peut pas fuiter, même si quelqu'un modifie la réponse plus tard. |
| 2e barrière | `response_model=UserProfile` | FastAPI filtre la sortie : un champ en trop est retiré automatiquement. |
| Autres routes | les commandes ne contiennent que `user_id` | aucune route ne renvoie un utilisateur complet (vérifié par un test). |
| Mot de passe | PBKDF2-SHA256 salé, 100 000 itérations (`hashlib`, bibliothèque standard) | un hash lent et salé ; on ne stocke jamais le mot de passe en clair. |

## Étape 6 : un compteur à l'entrée

| Question | Choix | Parce que… |
|---|---|---|
| Que compte-t-on ? | la **clé d'API** (`X-API-Key`) si elle est présente, sinon l'**IP** | sans authentification, on n'a pas d'utilisateur. L'IP seule bloquerait tout un réseau d'entreprise ou un NAT d'opérateur mobile derrière une même adresse. Limite assumée : la clé n'est pas encore vérifiée, donc un abuseur peut en changer ; au bloc 2, ce sera l'utilisateur authentifié. |
| Limite | **100 requêtes / 60 s** par client | usage normal : ouvrir l'app, voir ses commandes, commander et payer, soit environ 10 à 20 requêtes par minute. 100, c'est 5× l'usage normal : un humain ne l'atteint jamais, une boucle folle l'atteint en moins d'une seconde. |
| Algorithme | fenêtre fixe (un compteur par client et par minute) | c'est le plus simple à expliquer et il se transpose directement en Redis (`INCR` + `EXPIRE`). Défaut connu : jusqu'à 2× la limite à cheval sur deux fenêtres ; acceptable ici. |
| Avant ou après la base ? | **avant** : middleware exécuté avant le routage, donc avant `get_db` | le but est de protéger la base. Une requête refusée n'ouvre aucune connexion (vérifié par un test). |
| Réponse | `429 RATE_LIMITED` + `Retry-After` (secondes avant la prochaine fenêtre) + `X-RateLimit-*` | un client correct sait combien de temps attendre au lieu de réessayer en boucle. |
| Résultat de la boucle de 200 requêtes | **100 × 200, 100 × 429** ; un client B reçoit 200 pendant ce temps | voir `preuves/etape6_rate_limit.txt`. |

**Et avec 3 serveurs ?** Les compteurs sont en mémoire **de chaque processus**. Derrière un répartiteur de charge, chaque serveur compte de son côté : un client peut faire 3 × 100 = 300 requêtes par minute, et sa limite change selon le serveur sur lequel il tombe. (C'est la même chose avec `uvicorn --workers 3` sur une seule machine.) La solution est un **compteur partagé** : Redis, avec `INCR rl:{client}:{fenêtre}` puis `EXPIRE` à 60 s. `INCR` est atomique, donc les 3 serveurs voient le même total, et Redis répond en moins d'une milliseconde, bien avant la base. Autre option : limiter dans le répartiteur ou l'API gateway (nginx `limit_req`, Kong…), avant même d'atteindre nos serveurs. Mauvaise idée : stocker le compteur dans la base principale, puisqu'on la solliciterait justement pour la protéger.

## Étape 7 : évolution sans casse (codes promo)

| Question | Choix | Parce que… |
|---|---|---|
| Faut-il une v2 ? | **Non**, on reste en `/v1` (contrat 1.0 → 1.1) | le changement est uniquement **additif** : un champ d'entrée **optionnel** (`promo_code`) et trois champs de sortie **ajoutés** (`subtotal_cents`, `discount_cents`, `promo_code`). Une application v1.0 n'envoie pas le nouveau champ, et elle ignore les champs qu'elle ne connaît pas. Aucun champ n'est renommé ou supprimé, et `total_cents` garde son sens : le montant à payer. |
| Que devient la v1 ? | elle **est** la version courante, donc rien à déprécier | une v2 n'est justifiée que par un changement cassant (renommer `total_cents`, rendre `promo_code` obligatoire…). Dans ce cas, on servirait `/v1` et `/v2` en parallèle et on annoncerait une date de fin pour `/v1` (en-têtes `Deprecation` / `Sunset`), sans couper les 40 000 applications installées. |
| Code invalide ou expiré | `422 INVALID_PROMO_CODE`, sans créer la commande | appliquer le prix plein en silence surprendrait le client au moment de payer. On lui dit et il choisit. Une ancienne application n'est pas concernée, puisqu'elle n'envoie jamais de code. |
| Calcul | `réduction = sous-total × % // 100` (arrondi au centime inférieur), `total = sous-total − réduction` | des entiers uniquement, et un arrondi déterministe. |
| Sans code | `discount_cents = 0`, `total_cents == subtotal_cents`, même prix qu'avant | vérifié par `test_commande_sans_code_promo_identique_a_avant`. |

## Étape 8 : le filet de sécurité

- 20 tests `pytest`, lancés avec **une seule commande** : `pytest`. Chaque test démarre sur une base neuve (base temporaire de 250 commandes), parce qu'un test qui dépend d'un autre finit par mentir.
- Le temps est figé dans les tests de limite de débit, parce qu'une fenêtre qui change pendant le test rendrait le test instable.
- Vérifié par sabotage (voir README) : retirer le plafond, l'idempotence, le 404 ou le compteur fait virer au rouge les tests correspondants.

## Étape 9 (bonus) : le téléphone du livreur

| Question | Choix | Parce que… |
|---|---|---|
| Ressource et méthode | `PUT /v1/couriers/{id}/position` (remplacement) | le livreur a **une** position courante qu'il remplace. `PUT` est idempotent : un renvoi réseau ne crée rien de plus. Un `POST` créerait une nouvelle ressource toutes les 5 s. |
| Garde-t-on tout ? | **non**, seulement la dernière position (une ligne par livreur, `INSERT ... ON CONFLICT DO UPDATE`) | le client veut savoir où est le livreur **maintenant**. 1 position / 5 s × 1 000 livreurs, c'est 17 millions de lignes par jour pour rien. Un historique (litiges, statistiques) irait dans un autre stockage. |
| Limite | **2 envois / seconde / livreur**, avec un compteur **par livreur** | l'usage normal est de 0,2 par seconde ; 2 par seconde laisse de la marge pour un rattrapage réseau. Le compteur est propre à chaque livreur, et la route est exclue du compteur par client : un téléphone détraqué (50 par seconde) reçoit des 429 sans ralentir les autres livreurs, même s'ils partagent la même IP d'opérateur. |
