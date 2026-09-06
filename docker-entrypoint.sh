#!/bin/sh
set -e

if [ -z "$MONGODB_URL" ]; then
  echo "ERREUR: MONGODB_URL non défini. Utilisez docker compose (pas docker run seul)."
  exit 1
fi

if [ ! -f /app/.env ] && [ -z "$JWT_SECRET" ]; then
  echo "AVERTISSEMENT: JWT_SECRET absent — vérifiez que env_file: .env est monté via docker compose."
fi

if [ "${TOOL_GMAIL_ENABLED:-true}" = "true" ] && [ ! -f /app/credentials.json ]; then
  echo "AVERTISSEMENT: credentials.json manquant — Gmail désactivé ou OAuth non configuré."
  echo "  Placez credentials.json à la racine PFE/ ou définissez TOOL_GMAIL_ENABLED=false"
fi

echo "PFE Agent API — démarrage (MongoDB: $MONGODB_URL)"
exec uvicorn main:app --host 0.0.0.0 --port 8000
