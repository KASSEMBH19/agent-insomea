import logging
import os
import sys

from dotenv import load_dotenv

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s [%(name)s] %(message)s",
)

# Charge `.env` à la racine du projet (si présent).
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

# Permet d'importer `pfe_agent` depuis le dossier `src/`.
sys.path.append(os.path.join(os.path.dirname(__file__), "src"))

from pfe_agent.gateway import create_app

app = create_app()

# ---- Application Insights / Azure Monitor (OpenTelemetry) ----
# Safe-by-default: enabled only if APPINSIGHTS_ENABLED=true and a connection string is provided.
try:
    from pfe_agent.settings import get_settings

    _s = get_settings()
    if getattr(_s, "appinsights_enabled", False) and getattr(_s, "applicationinsights_connection_string", None):
        from azure.monitor.opentelemetry import configure_azure_monitor

        configure_azure_monitor(connection_string=_s.applicationinsights_connection_string)
        # Ne pas appeler FastAPIInstrumentor.instrument_app(app) :
        # provoque AttributeError sur OPTIONS (preflight CORS) avec les routers FastAPI inclus.
except Exception:
    # Observability must not block startup.
    pass

