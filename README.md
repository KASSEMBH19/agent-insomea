# PFE Autonomous Agent (MVP)

Ce dépôt contient un MVP “Gateway + Agent Loop + Tools” pour un agent IA autonome auto-hébergé.

## Ce qui est déjà en place
- `FastAPI` gateway
  - Admin API (observability + contrôle)
- Agent Loop en background
  - Lecture d'un job en file (`agent_jobs`)
  - Appel LLM via `Azure OpenAI (gpt-4o)`
  - Policy deterministe (`send` vs fallback ack)
  - Outils contrôlés (Gmail)
- `MongoDB`
  - collections `agent_jobs` + `audit_log` (index + opérations atomiques)

## Variables d'environnement
Copie `.env.example` puis ajuste.

## Démarrage local
1. Installer les dépendances
   - `pip install -r requirements.txt`
2. Configurer `.env`
3. Lancer
   - `uvicorn main:app --reload --port 8000`

### Azure OpenAI : `getaddrinfo failed` / `Connection error`
- Windows ne résout pas le **hostname** de `AZURE_OPENAI_ENDPOINT` (DNS, hors-ligne, faute de frappe, VPN).
- Dans **Azure Portal** → ta ressource → **Keys and Endpoint**, copie l’**Endpoint** tel quel (souvent `https://<nom>.openai.azure.com`).
- Test rapide dans PowerShell : `nslookup ai-kassem.cognitiveservices.azure.com` (remplace par ton hôte). Si « non-existent domain », corrige l’URL ou le réseau.

## Note Gmail
Le support Gmail (lecture + drafts + envoi) est en place pour répondre à tous les emails non lus dans `INBOX`.

Le premier déploiement nécessite une configuration OAuth une fois (création de `credentials.json` côté Google + génération de `token.json`). Une fois fait, l’agent poursuit automatiquement.

### OAuth Gmail (une fois)
1. Dans Google Cloud Console, crée un projet puis un “OAuth Client ID” (type Desktop/Installed).
2. Télécharge le fichier `credentials.json` et place-le à la racine du projet (ou ajuste `GMAIL_CREDENTIALS_FILE`).
3. Lance l’app une première fois: au démarrage, le worker Gmail tentera d’utiliser `token.json` s’il existe, sinon il lancera le consentement OAuth et génèrera `token.json` (à l’endroit `GMAIL_TOKEN_FILE`).

### Sécurité “draft-only”
- Si la réponse LLM est jugée peu fiable (ou contient des mots bloqués), l’agent crée un `draft` de réponse **sans envoyer**.
- Si c’est jugé sûr, l’agent envoie le draft automatiquement.

