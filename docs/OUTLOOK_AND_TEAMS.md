# Outlook & Teams (Microsoft Graph)

Ce document complète la configuration `.env` pour faire fonctionner l’agent sur **Outlook (boîte Microsoft 365)** et les **réunions Teams** via **Microsoft Graph**, sur le même modèle que Gmail / Google Calendar.

## 1. Prérequis Azure AD (Entra ID)

1. [Azure Portal](https://portal.azure.com) → **Microsoft Entra ID** → **Inscriptions d’applications** → **Nouvelle inscription**.
2. **Types de comptes pris en charge** : selon ton cas (comptes dans cet annuaire uniquement, ou Multilocataire + comptes personnels Microsoft).
3. **Application cliente publique** : oui (flux délégué interactif ou device code).
4. **URI de redirection (Desktop)** : par défaut MSAL utilise `https://login.microsoftonline.com/common/oauth2/nativeclient` ou une URI localhost selon la version ; suis l’assistant pour une app **Mobile et applications de bureau**.
5. **Certificats et secrets** : aucun secret obligatoire pour une **application publique** (client secret réservé aux apps confidentielles).
6. **Autorisations Microsoft Graph (déléguées)** — à ajouter puis **consentement administrateur** si besoin :
   - `User.Read`
   - `Mail.ReadWrite`
   - `Mail.Send`
   - `Calendars.ReadWrite`  
   Ces scopes correspondent à ceux demandés dans `src/pfe_agent/tools/graph_auth.py`.

## 2. Variables d’environnement

| Variable | Rôle |
|----------|------|
| `TOOL_OUTLOOK_ENABLED` | `true` pour activer les appels Graph (mail + calendrier si utilisés). |
| `OUTLOOK_POLL_ENABLED` | `true` pour lancer le poller (messages non lus boîte de réception). |
| `GRAPH_CLIENT_ID` | ID d’application (client) Azure. |
| `GRAPH_TENANT_ID` | ID du tenant ou `common` / `organizations`. |
| `GRAPH_TOKEN_CACHE_PATH` | Fichier de cache de jeton (défaut `graph_token.json`). |
| `GRAPH_OAUTH_MODE` | `interactive` (navigateur) ou `device` (code sur un autre appareil). |
| `OUTLOOK_SEND_MODE` | `draft` (défaut) ou `send` (comme `GMAIL_SEND_MODE`). |
| `MEETING_BACKEND` | `google` (défaut) ou `microsoft` pour `POST /meetings/create` (Teams + calendrier Graph). |

## 3. Premier lancement (token)

1. Renseigne `GRAPH_CLIENT_ID` (et `GRAPH_TENANT_ID` si ce n’est pas `common`).
2. Mets `TOOL_OUTLOOK_ENABLED=true` et éventuellement `OUTLOOK_POLL_ENABLED=true`.
3. Lance l’API (`uvicorn`). Au premier appel Graph, une fenêtre de connexion Microsoft s’ouvre (**mode interactive**) ou un **code device** s’affiche (**mode device**).
4. Le fichier `graph_token.json` est créé ; conserve-le comme `token.json` côté Google.

## 4. Réunions Teams

- Définis `MEETING_BACKEND=microsoft` et assure-toi que `GRAPH_CLIENT_ID` est configuré (même compte que pour Outlook).
- Le endpoint `POST /meetings/create` crée un événement avec `isOnlineMeeting` + `onlineMeetingProvider: teamsForBusiness` ; la réponse expose `hangout_link` mappé sur le **joinUrl** Teams (compatibilité avec le front existant).

## 5. Comportement agent mail

- Jobs `outlook_incoming` : même pipeline LLM, règles `GMAIL_RULES_JSON`, scoring, Content Safety, **safe mode Gmail** bloque aussi l’envoi Outlook (draft seulement) pour rester cohérent avec l’UI actuelle.
- Pièces jointes : extraction locale + **Document Intelligence** comme Gmail.

## 6. Limitations connues (MVP)

- Pas de webhook Graph (delta) : uniquement **polling** `OUTLOOK_POLL_INTERVAL_SECONDS`.
- L’historique admin `list_gmail_inbox_history` reste centré Gmail ; les jobs Outlook apparaissent dans **Traces** / **Audit** (`outlook_attachments_processed`, `outlook_send_mode`, etc.).
