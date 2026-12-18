from __future__ import annotations

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Shipped default — only acceptable in development; see validator below.
DEFAULT_SECRET_KEY = "changeme-replace-in-production-env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    # App
    app_name: str = "MyApp"
    app_url: str = "http://localhost:8000"
    environment: str = "development"
    debug: bool = False
    secret_key: str = Field(default=DEFAULT_SECRET_KEY, min_length=32)

    @model_validator(mode="after")
    def _reject_default_secret_outside_development(self) -> Settings:
        """Tokens signed with the shipped default key could be forged by anyone."""
        if self.environment != "development" and self.secret_key == DEFAULT_SECRET_KEY:
            raise ValueError(
                "SECRET_KEY must be set to a strong unique value when "
                f"ENVIRONMENT={self.environment!r} — the shipped default is only "
                "allowed in development"
            )
        return self

    # Database
    database_url: str = "postgresql+asyncpg://omar:omar@localhost:5432/myapp_dev"

    # Einzelkaufpreis (EUR) für neu generierte Bücher — nie 0, sonst ist
    # jedes Buch gratis und der Billing-Flow ins Leere gebaut
    book_price_single_eur: float = 2.99

    # Abo-Endpreise inkl. MwSt (EUR) + Testphase
    subscription_price_monthly_eur: float = 14.99
    subscription_price_yearly_eur: float = 99.0
    subscription_trial_days: int = 14

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_host: str = "localhost"
    redis_port: int = 6379

    # Auth
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    cors_origins: list[str] = ["http://localhost:5173"]
    google_client_id: str = ""
    google_client_secret: str = ""

    # Email
    smtp_host: str = "smtp.example.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = "noreply@example.com"

    # AI
    openai_api_key: str = ""
    google_tts_credentials_json: str = ""
    ai_cost_limit_usd_per_day: float = 10.0

    # Text-LLM (OpenAI-kompatibel). Leere llm_base_url = OpenAI; für das
    # selbst gehostete Modell z. B. http://ollama:11434/v1 setzen.
    # Moderation, Sicherheitsurteil, Bilder und TTS bleiben immer bei OpenAI.
    llm_base_url: str = ""
    #: Nur für den lokalen Endpunkt; der OpenAI-Key wird nie an ihn gesendet.
    llm_api_key: str = ""
    llm_chat_model: str = Field(
        default="gpt-4.1-mini",
        validation_alias=AliasChoices("llm_chat_model", "default_chat_model"),
    )
    #: Story und Übersetzungen der Bücher.
    llm_story_model: str = "gpt-4.1"
    llm_embedding_model: str = Field(
        default="text-embedding-3-small",
        validation_alias=AliasChoices("llm_embedding_model", "embedding_model"),
    )
    #: Muss zur pgvector-Spalte document_chunks.embedding passen
    #: (Neuindizierung: docs/architecture/decisions/ADR-007-self-hosted-text-llm.md).
    llm_embedding_dimensions: int = 1536
    #: Für lokale Denk-Modelle (Qwen3.5, Gemma 4) "none" setzen — sonst geht
    #: das Token-Budget ans Nachdenken. Leer = Parameter wird nicht gesendet
    #: (gpt-4.1 lehnt ihn ab).
    llm_reasoning_effort: str = ""
    #: CPU-Inferenz ohne GPU braucht für eine Geschichte Minuten, nicht Sekunden.
    llm_timeout_seconds: float = 120.0
    #: Zweites, unabhängiges Urteil "kindgerecht?" — immer ein OpenAI-Modell.
    #: gpt-4.1-mini schaltet OpenAI am 14.01.2027 ab. Live geprüft am 18.12.2026.
    safety_model: str = "gpt-6-luna"
    #: Denk-Modelle sonst ohne Antwort (Token gehen ans Nachdenken). Leer = nicht senden.
    safety_reasoning_effort: str = "none"
    #: Illustrationen und Cover — immer OpenAI. OpenAI schaltet Modelle ab
    #: (gpt-image-1 am 23.10.2026): https://developers.openai.com/api/docs/deprecations
    image_model: str = "gpt-image-2.6-flare"

    @property
    def llm_is_local(self) -> bool:
        """True, wenn Text-KI nicht bei OpenAI läuft (z. B. Ollama)."""
        return bool(self.llm_base_url) and "api.openai.com" not in self.llm_base_url

    # Storage (S3-compatible)
    s3_bucket: str = "kibuka-books"
    s3_region: str = "eu-central-1"
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_endpoint_url: str = ""
    # Externe Basis-URL für öffentliche Asset-Links, wenn Uploads über einen
    # internen Endpoint laufen (z. B. SeaweedFS im Compose-Netz)
    s3_public_url_base: str = ""  # Non-empty for S3-compatible services (e.g. MinIO)

    # Billing
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""

    # GitHub
    github_token: str = ""
    github_org: str = ""
    github_repo: str = ""

    # Observability
    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""

    # Feature Flags
    enable_ai: bool = True
    enable_rag: bool = True
    enable_agents: bool = True
    enable_billing: bool = False
    enable_multi_tenant: bool = True
    enable_websockets: bool = True
    enable_ai_code_editor: bool = True


settings = Settings()
