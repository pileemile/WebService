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