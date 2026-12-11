## Prompt 1 — cadrage (à envoyer une seule fois, au début)

Contexte : TP Web Services, bloc 1. On construit l'API de livraison de repas
« Miamzy ». Pas d'authentification dans ce bloc. Règle du TP : le groupe décide,
l'IA exécute. Chaque ligne livrée doit pouvoir être expliquée à l'oral par
n'importe quel membre du groupe.

Nos décisions (ne les change pas ; si l'une te paraît fausse, dis-le et
attends notre réponse) :
- Stack : Python 3.11, FastAPI, SQLite via le module sqlite3, SANS ORM
  (on veut montrer le SQL exact envoyé à la base). Aucune autre dépendance
  que fastapi, uvicorn, pytest, httpx.
- Prix en centimes entiers (*_cents), dates ISO 8601 UTC, routes préfixées /v1,
  pas de verbe dans les URL.
- Erreurs : une seule forme {"error": {"code", "message", "details"}} pour
  TOUTES les erreurs, y compris validation FastAPI, 404/405 du routeur et 500
  (500 sans détail technique). Champs inconnus refusés.
- Liste des commandes : pagination par curseur (WHERE id < :cursor ORDER BY
  id DESC LIMIT n+1), 20 par défaut, plafonnée en silence à 100.
- Paiement : en-tête Idempotency-Key obligatoire, générée par le client.
  Même clé + même requête -> réponse d'origine à l'identique ;
  même clé + requête différente -> 422 ; nouvelle clé sur commande payée -> 409.
  Montant calculé par le serveur, jamais envoyé par le client.
- Profil : uniquement id, display_name, created_at. Email, téléphone et mot de
  passe ne sortent jamais (SELECT explicite + response_model).
- Limite de débit : 100 requêtes / 60 s par client (X-API-Key sinon IP),
  vérifiée AVANT tout accès à la base, 429 + Retry-After.

Façon de travailler :
1. Une étape à la fois, dans l'ordre : 0 (structure + seed), 1 (5 routes),
   2 (erreurs), 3 (pagination), 4 (paiement), 5 (profil), 6 (limite).
2. Pour chaque étape, donne : le code, au moins un test qui échoue si on retire
   la protection, et 3 lignes maximum expliquant le « parce que » technique.
3. Si une décision n'est pas couverte ci-dessus (nom de champ, code d'erreur,
   comportement limite), NE CHOISIS PAS : pose-nous la question avec 2 options
   et leurs conséquences.
4. Arrête-toi à la fin de chaque étape et attends notre « OK étape suivante ».

Commence par l'étape 0.

## Prompt 2

Étape 4 : on a lancé 3 fois le même paiement avec la même clé et le 2e envoi
renvoie un corps différent (created_at change). On veut une réponse
strictement identique, octet pour octet. Corrige en stockant la réponse
d'origine, ajoute un test qui compare les 3 corps, et explique pourquoi le
problème existait.

## Prompt 3 — cadrage bloc 2 (à envoyer une seule fois, au début)

Contexte : TP Web Services, bloc 2. On sécurise l'API Miamzy du bloc 1 (code
actuel dans le dépôt). Elle passe en production : vrais clients, vrais
paiements, et quelqu'un qui va essayer de l'attaquer. Même règle qu'au bloc 1 :
le groupe décide, l'IA exécute, chaque ligne doit pouvoir être expliquée à
l'oral par n'importe quel membre du groupe. Toutes les décisions du bloc 1
restent valables, et tous les tests du bloc 1 doivent toujours passer
(adapte-les pour qu'ils envoient un jeton, sans affaiblir ce qu'ils vérifient).

Nos décisions (ne les change pas ; si l'une te paraît fausse, dis-le et
attends notre réponse) :
- Dépendances ajoutées : argon2-cffi et PyJWT, rien d'autre.
- Rôles : client, courier, admin. L'inscription (POST /v1/users) crée
  TOUJOURS un client, quoi qu'on envoie. Un admin ne se crée que par le seed.
- Mots de passe : Argon2id (argon2-cffi), jamais SHA-256. Le hash ne sort
  jamais de l'API (SELECT explicite + response_model, comme le profil).
- Connexion : POST /v1/tokens (pas de verbe dans l'URL). Réponse 200
  {access_token, token_type: "Bearer", expires_in}. JWT HS256, algorithme
  imposé à la vérification (algorithms=["HS256"]), jamais jwt.decode sans
  vérification. Contenu : sub, role, iat, exp. Jamais d'email ni de mot de
  passe. Durée : 15 min, configurable par MIAMZY_JWT_TTL_SECONDS.
- Mauvais identifiants : 401, même message et même temps de réponse que le
  compte existe ou non (on calcule un hash même si l'email est inconnu).
  Sans jeton, jeton expiré, modifié, non signé (alg none) ou signé avec une
  autre clé : 401 + en-tête WWW-Authenticate: Bearer, dans notre format
  d'erreur.
- Refus par défaut : l'authentification est une dépendance GLOBALE de l'app ;
  les routes publiques sont une liste blanche explicite (inscription,
  connexion, docs, recherche de restaurants). Les rôles sont vérifiés par une
  dépendance require_role(...) déclarée sur la route ou le routeur : 403.
- Identité : l'utilisateur vient UNIQUEMENT du jeton, jamais du corps ni de
  l'URL. user_id disparaît du corps de création de commande (mettre à jour
  CONTRAT.md et openapi.json). Ressource d'un autre client : 404 (on ne
  confirme pas qu'elle existe). Profil : GET /v1/users/me.
- Livreur : voit seulement les commandes qui lui sont assignées et peut les
  passer à "delivered". Admin : GET /v1/admin/orders liste tout.
- Connexion forcée : échecs comptés par compte ET par IP ; après 5 échecs
  sur un compte, blocage 15 min : 429 + Retry-After, même avec le bon mot de
  passe. Chaque échec est journalisé (email, IP, heure), jamais le mot de
  passe tenté. Compteurs en mémoire, comme la limite du bloc 1. La limite
  générale du bloc 1 utilise maintenant l'id du jeton au lieu de X-API-Key.
- Validation : le prix et le statut payé sont toujours calculés par le
  serveur ; quantité <= 0 ou statut inconnu : 422.
- Recherche : GET /v1/restaurants?q=..., requête paramétrée (?), avec % et _
  échappés dans le motif LIKE. Aucune requête du projet construite par
  concaténation ou f-string avec une valeur reçue.
- Secrets : MIAMZY_JWT_SECRET (au moins 32 caractères aléatoires ; l'API
  refuse de démarrer sinon) lu dans l'environnement. Fichier .env ignoré par
  Git, .env.example sans valeurs fourni, env_file dans docker-compose.yml.
- Partenaire : jeton avec scope "orders:read" et restaurant_id, plus un jti
  enregistré dans une table partner_tokens (colonne revoked). Émis et révoqué
  par un admin. Avec ce jeton : lire les commandes de SON restaurant 200,
  toute écriture 403, autre restaurant 404. Révoquer un partenaire ne touche
  pas les autres.

Façon de travailler :
1. Une étape à la fois, dans l'ordre : 1 (comptes et rôles), 2 (connexion et
   jeton), 3 (jeton infalsifiable), 4 (chacun ses commandes), 5 (routes
   réservées), 6 (connexion forcée), 7 (champs et valeurs), 8 (recherche),
   9 (secrets), 10 (jeton partenaire), 11 (tests de sécurité).
2. Pour chaque étape, donne : le code, au moins un test qui rejoue l'attaque
   et vérifie le refus (bon code d'erreur ET rien de modifié en base), et
   3 lignes maximum expliquant le « parce que » technique.
3. Si une décision n'est pas couverte ci-dessus (nom de route, de champ, code
   d'erreur, comportement limite), NE CHOISIS PAS : pose-nous la question
   avec 2 options et leurs conséquences.
4. Arrête-toi à la fin de chaque étape et attends notre « OK étape suivante ».
5. À la fin de chaque étape, rappelle la preuve à ranger dans preuves/bloc2/
   et la commande curl ou pytest qui la produit.
