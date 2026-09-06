# Déploiement reproductible — PFE Agent

## Prérequis

- Docker Desktop (Docker Compose v2)
- Fichier `.env` à la racine de `PFE/` (copier depuis `.env.example`)
- Fichiers OAuth Google/Microsoft (si Gmail/Outlook activés) :
  - `credentials.json`
  - `token.json`
  - `graph_token.json` (optionnel, Outlook)

## Démarrage complet (recommandé)

```bash
cd PFE
docker compose up --build -d
```

Services :

| Service   | URL                         |
|-----------|-----------------------------|
| Frontend  | http://localhost:3000       |
| API       | http://localhost:8000       |
| Health    | http://localhost:8000/health|
| MongoDB   | localhost:27017             |

Arrêt :

```bash
docker compose down
```

Logs :

```bash
docker compose logs -f api
docker compose logs -f frontend
```

## Architecture Docker

| Conteneur | Image / build      | Rôle                                      |
|-----------|--------------------|-------------------------------------------|
| mongodb   | mongo:7            | Persistance jobs, audit, users            |
| api       | Dockerfile (PFE)   | FastAPI + worker + pollers Gmail/Outlook  |
| frontend  | Dockerfile (React) | SPA React **build production** (nginx)    |

## Local vs Docker : pourquoi l'affichage diffère ?

| | **En local** (`npm start` + `uvicorn`) | **Docker** (`docker compose up`) |
|---|----------------------------------------|----------------------------------|
| Frontend | Serveur dev React — **code à jour** | Build **figé** dans l'image nginx |
| Données | MongoDB `localhost:27017` (souvent le conteneur) | Volume Docker `pfe_mongo_data` (peut différer) |
| Variables React | Lues depuis `pfe_agent/.env` à chaque démarrage | **Injectées au build** (`docker compose build`) |

### Affichage identique au local avec Docker (recommandé en dev)

```bash
# Terminal 1 — backend + base
cd PFE
docker compose up -d mongodb api

# Terminal 2 — frontend dev (même rendu que npm start)
cd ../WebstormProjects/pfe_agent
npm start
```

Ou tout en Docker avec hot reload :

```bash
cd PFE
docker compose up -d mongodb api
docker compose -f docker-compose.dev.yml up -d
# → http://localhost:3000 (serveur dev React dans Docker)
```

### Mode production Docker (démo / soutenance)

Après **chaque modification** du frontend React :

```bash
cd PFE
docker compose build --no-cache frontend
docker compose up -d
```

Sans `--no-cache frontend`, Docker réutilise une **ancienne version** de l'interface.

Volumes montés dans `api` :

- `credentials.json`, `token.json`, `graph_token.json` (OAuth, lecture/écriture token)

Variables forcées par Compose :

- `MONGODB_URL=mongodb://mongodb:27017`

## Vérification rapide

```bash
curl http://localhost:8000/health
curl http://localhost:8000/
curl -I http://localhost:3000
```

Connexion frontend (comptes seed si collection `users` vide) :

- Admin : `AUTH_SEED_ADMIN_EMAIL` / `AUTH_SEED_ADMIN_PASSWORD`
- Employé : `AUTH_SEED_EMPLOYEE_EMAIL` / `AUTH_SEED_EMPLOYEE_PASSWORD`

## Variables clés

- `AGENT_MAILBOX_EMAIL` — boîte surveillée par l'agent
- `IMPORTANT_EMAIL_THRESHOLD` — score 0–10 au-delà duquel l'agent ne répond pas
- `JWT_SECRET` — authentification frontend
- `CORS_ALLOW_ORIGINS=http://localhost:3000` — autoriser le frontend Docker

## Employé ↔ emails

1. L'admin configure `AGENT_MAILBOX_EMAIL` (ex. `support@insomea.com`)
2. Chaque employé renseigne la même boîte dans **Profil → Boîte mail supervisée**
3. Les jobs sont assignés automatiquement à l'employé correspondant
4. L'employé intervient sur **Mes messages** : approuver, modifier, rejeter

## Tests (hors Docker)

```bash
pip install -r requirements.txt
pytest tests/ -q
```

## Sans Docker (développement)

```bash
# Terminal 1 — MongoDB
docker compose up mongodb

# Terminal 2 — Backend
uvicorn main:app --reload --port 8000

# Terminal 3 — Frontend
cd ../WebstormProjects/pfe_agent && npm start
```

## Dépannage

| Problème | Solution |
|----------|----------|
| **Bouton "Run" Docker Desktop sur une image** | Ne fonctionne pas seul. L'API a besoin de MongoDB + `.env`. Utilisez `docker compose up -d` |
| Images arrêtées (Exited) | `docker compose up -d` dans le dossier `PFE/` |
| `api` unhealthy | `docker compose logs api` — vérifier `MONGODB_URL` et `.env` |
| Gmail ne poll pas | Vérifier montage `credentials.json` / `token.json` |
| CORS frontend | `CORS_ALLOW_ORIGINS=http://localhost:3000` dans `.env` |
| Port déjà utilisé | Arrêter uvicorn/mongo local ou changer les ports |
| Frontend build échoue | Définir `FRONTEND_DIR` vers `pfe_agent` |
| `credentials.json` manquant au mount | Créer le fichier ou lancer `scripts/docker-up.ps1` |

### Docker Desktop vs Docker Compose

```
❌ Mauvais : Images → pfe-api → Run
   (pas de MongoDB, pas de .env, pas de frontend)

✅ Correct : Terminal dans PFE/
   docker compose up --build -d
   ou: .\scripts\docker-up.ps1
```

### Images locales (sans rebuild)

Après un premier `docker compose build` :

```bash
docker compose -f docker-compose.hub.yml up -d
```
