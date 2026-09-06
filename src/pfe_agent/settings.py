import os


class Settings:
    """
    Paramètres lus depuis l'environnement.
    On garde la validation légère au départ pour itérer vite (MVP).
    """

    # Server / behavior
    environment: str = os.getenv("PFE_ENV", "dev")
    send_confidence_threshold: float = float(os.getenv("SEND_CONFIDENCE_THRESHOLD", "0.75"))
    worker_poll_interval_seconds: float = float(os.getenv("WORKER_POLL_INTERVAL_SECONDS", "2.0"))

    # Database (MongoDB)
    mongodb_url: str | None = os.getenv("MONGODB_URL")
    mongodb_db: str = os.getenv("MONGODB_DB", "pfe")

    # Azure OpenAI
    azure_openai_api_key: str | None = os.getenv("AZURE_OPENAI_API_KEY")
    azure_openai_endpoint: str | None = os.getenv("AZURE_OPENAI_ENDPOINT")
    azure_openai_api_version: str | None = os.getenv("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
    # Compat: certains setups utilisent AZURE_OPENAI_DEPLOYMENT, d'autres AZURE_OPENAI_DEPLOYMENT_NAME.
    azure_openai_deployment: str | None = os.getenv("AZURE_OPENAI_DEPLOYMENT") or os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME")

    # LLM provider
    # - "azure" (default): Azure OpenAI
    # - "local_hf": modèle HuggingFace local (transformers)
    llm_provider: str = os.getenv("LLM_PROVIDER", "azure")
    local_hf_model_name: str = os.getenv("LOCAL_HF_MODEL_NAME", "microsoft/Phi-3-mini-4k-instruct")
    local_hf_device: str = os.getenv("LOCAL_HF_DEVICE", "cpu")  # "cpu" ou "cuda"

    # Embeddings (ex. sentence-transformers / futur RAG)
    embedding_model_name: str = os.getenv("EMBEDDING_MODEL_NAME", "all-MiniLM-L6-v2")

    # Gmail (sera implémenté dans une étape suivante)
    gmail_user_id: str | None = os.getenv("GMAIL_USER_ID", "me")
    # Boîte mail surveillée par l'agent (lien employé ↔ emails)
    agent_mailbox_email: str | None = (os.getenv("AGENT_MAILBOX_EMAIL") or "").strip().lower() or None

    # Emails importants : l'agent ne réagit pas automatiquement (pas de LLM)
    important_email_enabled: bool = os.getenv("IMPORTANT_EMAIL_ENABLED", "true").lower() in ("1", "true", "yes")
    important_email_threshold: int = int(os.getenv("IMPORTANT_EMAIL_THRESHOLD", "6"))
    important_email_vip_senders: list[str] = [
        e.strip().lower() for e in (os.getenv("IMPORTANT_EMAIL_VIP_SENDERS", "") or "").split(",") if e.strip()
    ]
    important_email_vip_domains: list[str] = [
        d.strip().lower() for d in (os.getenv("IMPORTANT_EMAIL_VIP_DOMAINS", "") or "").split(",") if d.strip()
    ]
    important_email_subject_patterns: list[str] = [
        p.strip() for p in (os.getenv("IMPORTANT_EMAIL_SUBJECT_PATTERNS", "") or "").split("|") if p.strip()
    ]

    # Gmail polling (MVP: pas de push notifications pour l'instant)
    gmail_poll_interval_seconds: float = float(os.getenv("GMAIL_POLL_INTERVAL_SECONDS", "45.0"))
    gmail_poll_max_results: int = int(os.getenv("GMAIL_POLL_MAX_RESULTS", "10"))
    gmail_processed_label: str = os.getenv("GMAIL_PROCESSED_LABEL", "PFE_PROCESSED")

    # Gmail OAuth
    gmail_credentials_file: str | None = os.getenv("GMAIL_CREDENTIALS_FILE", "credentials.json")
    gmail_token_file: str | None = os.getenv("GMAIL_TOKEN_FILE", "token.json")
    gmail_poll_enabled: bool = os.getenv("GMAIL_POLL_ENABLED", "true").lower() in ("1", "true", "yes")
    # "local_server" (default) ouvre un navigateur ; "console" affiche une URL à copier/coller.
    gmail_oauth_mode: str = os.getenv("GMAIL_OAUTH_MODE", "local_server")
    # Gmail send mode:
    # - "draft" (default): crée un draft uniquement (zéro envoi automatique)
    # - "send": envoie si policy + guardrails autorisent
    gmail_send_mode: str = os.getenv("GMAIL_SEND_MODE", "draft")
    # Gmail rules (JSON). Use to route and restrict auto-send by sender/subject/category.
    # Example:
    # {"deny_from_domains":["ru"],"subject_rules":[{"match":"facture|invoice","action":"needs_review"},{"match":"rdv|meeting","action":"draft","min_confidence":0.7}]}
    gmail_rules_json: str | None = os.getenv("GMAIL_RULES_JSON")
    # Piè jointes: extraction texte (PDF, DOCX, text/*, HTML simple) pour alimenter le LLM
    gmail_attachment_max_bytes: int = int(os.getenv("GMAIL_ATTACHMENT_MAX_BYTES", "5242880"))  # 5 MiB, 0 = illimité (non recommandé)
    gmail_attachment_max_text_per_file: int = int(os.getenv("GMAIL_ATTACHMENT_MAX_TEXT_PER_FILE", "12000"))
    gmail_attachment_max_text_total: int = int(os.getenv("GMAIL_ATTACHMENT_MAX_TEXT_TOTAL", "24000"))

    # Azure AI Document Intelligence (ex-Form Recognizer) — PDF / images pour PJ Gmail
    document_intelligence_enabled: bool = os.getenv("DOCUMENT_INTELLIGENCE_ENABLED", "").lower() in ("1", "true", "yes")
    azure_document_intelligence_endpoint: str | None = os.getenv("AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT")
    azure_document_intelligence_key: str | None = os.getenv("AZURE_DOCUMENT_INTELLIGENCE_KEY")
    document_intelligence_model_id: str = os.getenv("DOCUMENT_INTELLIGENCE_MODEL_ID", "prebuilt-layout")
    document_intelligence_timeout_seconds: float = float(os.getenv("DOCUMENT_INTELLIGENCE_TIMEOUT_SECONDS", "120"))
    # API REST Form Recognizer (ex. 2023-07-31). Ajuster si ta ressource exige une autre version.
    document_intelligence_api_version: str = os.getenv("DOCUMENT_INTELLIGENCE_API_VERSION", "2023-07-31")
    # Allowlist (optionnelle): si non vide, seuls ces expéditeurs seront traités.
    # Ex: "mbenhenda887@gmail.com,other@domain.tld"
    gmail_allowed_from_emails: list[str] = [
        e.strip().lower()
        for e in (os.getenv("GMAIL_ALLOWED_FROM_EMAILS", "") or "").split(",")
        if e.strip()
    ]

    # Security
    admin_api_key: str | None = os.getenv("ADMIN_API_KEY")

    # Auth JWT (frontend employé + admin)
    jwt_secret: str | None = os.getenv("JWT_SECRET")
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))
    auth_seed_admin_email: str | None = os.getenv("AUTH_SEED_ADMIN_EMAIL")
    auth_seed_admin_password: str | None = os.getenv("AUTH_SEED_ADMIN_PASSWORD")
    auth_seed_employee_email: str | None = os.getenv("AUTH_SEED_EMPLOYEE_EMAIL")
    auth_seed_employee_password: str | None = os.getenv("AUTH_SEED_EMPLOYEE_PASSWORD")
    auth_microsoft_enabled: bool = os.getenv("AUTH_MICROSOFT_ENABLED", "true").lower() in ("1", "true", "yes")
    auth_microsoft_client_id: str | None = os.getenv("AUTH_MICROSOFT_CLIENT_ID") or os.getenv("GRAPH_CLIENT_ID")
    auth_microsoft_client_secret: str | None = os.getenv("AUTH_MICROSOFT_CLIENT_SECRET")
    auth_microsoft_tenant_id: str = os.getenv("AUTH_MICROSOFT_TENANT_ID") or os.getenv("GRAPH_TENANT_ID", "common")
    auth_microsoft_redirect_uri: str = os.getenv(
        "AUTH_MICROSOFT_REDIRECT_URI", "http://localhost:3000/auth/callback"
    )
    auth_admin_emails: list[str] = [
        e.strip().lower()
        for e in (os.getenv("AUTH_ADMIN_EMAILS", "") or "").split(",")
        if e.strip()
    ]
    # Inscription publique employés uniquement (les admins ne s'inscrivent pas ici)
    auth_signup_enabled: bool = os.getenv("AUTH_SIGNUP_ENABLED", "true").lower() in ("1", "true", "yes")
    auth_signup_min_password_length: int = int(os.getenv("AUTH_SIGNUP_MIN_PASSWORD_LENGTH", "8"))
    # Azure AI Content Safety (output guardrails)
    content_safety_enabled: bool = os.getenv("CONTENT_SAFETY_ENABLED", "").lower() in ("1", "true", "yes")
    azure_content_safety_endpoint: str | None = os.getenv("AZURE_CONTENT_SAFETY_ENDPOINT")
    azure_content_safety_key: str | None = os.getenv("AZURE_CONTENT_SAFETY_KEY")
    # One of: low, medium, high. Default: medium.
    content_safety_block_threshold: str = os.getenv("CONTENT_SAFETY_BLOCK_THRESHOLD", "medium")

    # Application Insights / Azure Monitor (OpenTelemetry)
    appinsights_enabled: bool = os.getenv("APPINSIGHTS_ENABLED", "").lower() in ("1", "true", "yes")
    applicationinsights_connection_string: str | None = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING")
    # Rate limit (ingress): max jobs per conversation_key per minute
    rate_limit_per_minute: int = int(os.getenv("RATE_LIMIT_PER_MINUTE", "60"))
    # Token cap (soft guardrail): max LLM total tokens per conversation_key per day
    max_tokens_per_user_per_day: int = int(os.getenv("MAX_TOKENS_PER_USER_PER_DAY", "50000"))
    # Backpressure / quotas
    # If 0, quota is disabled.
    max_gmail_per_hour: int = int(os.getenv("MAX_GMAIL_PER_HOUR", "0"))
    # Circuit breaker for Azure LLM (fail fast if repeated failures)
    azure_cb_fail_threshold: int = int(os.getenv("AZURE_CB_FAIL_THRESHOLD", "5"))
    azure_cb_cooldown_seconds: int = int(os.getenv("AZURE_CB_COOLDOWN_SECONDS", "60"))

    # Tool permissions (ops kill-switches)
    tool_gmail_enabled: bool = os.getenv("TOOL_GMAIL_ENABLED", "true").lower() in ("1", "true", "yes")
    # Google Calendar (même OAuth que Gmail — scopes fusionnés dans google_auth)
    tool_calendar_enabled: bool = os.getenv("TOOL_CALENDAR_ENABLED", "true").lower() in ("1", "true", "yes")
    google_calendar_id: str = os.getenv("GOOGLE_CALENDAR_ID", "primary")
    # Invitations Calendar : all | none | externalOnly (voir Calendar API sendUpdates)
    meeting_send_updates: str = os.getenv("MEETING_SEND_UPDATES", "all")
    # Réunions : google (Calendar+Meet) | microsoft (Graph + Teams)
    meeting_backend: str = (os.getenv("MEETING_BACKEND", "google") or "google").strip().lower()

    # Microsoft 365 / Outlook / Graph (MSAL — graph_token.json)
    tool_outlook_enabled: bool = os.getenv("TOOL_OUTLOOK_ENABLED", "false").lower() in ("1", "true", "yes")
    graph_client_id: str | None = os.getenv("GRAPH_CLIENT_ID")
    graph_tenant_id: str = os.getenv("GRAPH_TENANT_ID", "common")
    graph_token_cache_path: str = os.getenv("GRAPH_TOKEN_CACHE_PATH", "graph_token.json")
    # interactive (navigateur) | device (code sur https://microsoft.com/devicelogin)
    graph_oauth_mode: str = os.getenv("GRAPH_OAUTH_MODE", "interactive")
    outlook_poll_enabled: bool = os.getenv("OUTLOOK_POLL_ENABLED", "false").lower() in ("1", "true", "yes")
    outlook_poll_interval_seconds: float = float(os.getenv("OUTLOOK_POLL_INTERVAL_SECONDS", "60.0"))
    outlook_poll_max_results: int = int(os.getenv("OUTLOOK_POLL_MAX_RESULTS", "10"))
    outlook_send_mode: str = os.getenv("OUTLOOK_SEND_MODE", "draft")
    outlook_allowed_from_emails: list[str] = [
        e.strip().lower()
        for e in (os.getenv("OUTLOOK_ALLOWED_FROM_EMAILS", "") or "").split(",")
        if e.strip()
    ]

    # Branding des réponses email (HTML + signature)
    email_branding_enabled: bool = os.getenv("EMAIL_BRANDING_ENABLED", "true").lower() in ("1", "true", "yes")
    email_signature_name: str = os.getenv("EMAIL_SIGNATURE_NAME", "kassem ben henda")
    email_company_name: str = os.getenv("EMAIL_COMPANY_NAME", "INSOMEA")
    email_company_tagline: str = os.getenv("EMAIL_COMPANY_TAGLINE", "Computer Solutions")
    email_logo_path: str = os.getenv("EMAIL_LOGO_PATH", "assets/branding/logo-01.png")
    email_logo_url: str | None = os.getenv("EMAIL_LOGO_URL") or None

    # CORS (frontend admin)
    cors_allow_origins: list[str] = [o.strip() for o in os.getenv("CORS_ALLOW_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
    # Optionnel: regex CORS (utile en dev pour localhost/127.0.0.1 ports variables)
    cors_allow_origin_regex: str | None = os.getenv("CORS_ALLOW_ORIGIN_REGEX") or None

    # URL blocking (basic)
    blocked_url_domains: list[str] = [d.strip().lower() for d in os.getenv("BLOCKED_URL_DOMAINS", "").split(",") if d.strip()]

    # Anti-phishing guardrail (heuristics)
    anti_phishing_enabled: bool = os.getenv("ANTI_PHISHING_ENABLED", "true").lower() in ("1", "true", "yes")
    anti_phishing_block_threshold: str = os.getenv("ANTI_PHISHING_BLOCK_THRESHOLD", "medium")  # low|medium|high

    blocked_send_keywords: list[str] = [
        # On bloque quelques catégories “à risque” pour éviter les bourdes.
        "mot de passe",
        "password",
        "carte bancaire",
        "bank account",
        "iban",
        "swift",
        "cvv",
        "numéro de sécurité sociale",
        "ssn",
    ]


def get_settings() -> Settings:
    return Settings()

