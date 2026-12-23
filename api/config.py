"""Settings read from environment variables only."""

import json
import os
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    database_url: str = "postgresql+psycopg://retriv:retriv@localhost:5432/retriv"
    # Set only for the one-off migrate step: password of the limited `retriv_app` login the API and worker use.
    runtime_db_password: str = ""
    redis_url: str = "redis://localhost:6379/0"

    # Required in every environment: the app refuses to start without them.
    secret_key: str = ""  # signs CSRF tokens; at least 32 characters
    totp_encryption_key: str = ""  # Fernet key (urlsafe base64 of 32 bytes) for TOTP secrets

    # Admins can read every collection and change every setting: when on, the admin pages and routes need an account
    # with two-step codes turned on (the Account page is still open, so an admin can switch them on).
    require_admin_totp: bool = False

    cookie_secure: bool = True  # set COOKIE_SECURE=false only for plain-http local runs
    allowed_origins: str = ""  # comma-separated extra origins allowed to send state-changing requests
    allowed_hosts: str = ""  # comma-separated Host names this API answers to (a leading *. matches subdomains)
    # Browser analytics (PostHog). Off unless a project key is set. Nothing is loaded until the person accepts.
    posthog_key: str = ""  # the project API key (it is public by design, sent to every browser)
    posthog_host: str = "https://eu.i.posthog.com"
    organisation_name: str = ""  # shown in the cookie policy as who is responsible
    cookie_policy_version: int = 1  # raise it when the policy changes, so everyone is asked again
    cookie_policy_updated: str = ""  # shown on the cookie policy page, for example "12 December 2026"
    cookie_policy_contact: str = ""  # an email address or a sentence about who to ask
    # Spend ceilings in estimated US dollars (0 turns one off). The daily one covers everyone together.
    daily_spend_limit_usd: float = 0.0
    new_collection_budget_usd: float = 0.0  # monthly budget given to a collection created without one
    # Per-user limits (0 turns one off).
    questions_per_minute: int = 20
    questions_per_day: int = 500
    changes_per_minute: int = 6  # uploads, replacements and settings changes together

    session_idle_hours: int = 8
    session_absolute_days: int = 7
    lockout_failures: int = 5
    lockout_minutes: int = 15
    login_attempts_per_minute: int = 10  # per IP address
    link_valid_hours: int = 24

    # Ingestion (milestone 4)
    model_provider: str = (
        "gemini"  # the provider for both jobs below unless they are set: gemini, anthropic, azure_openai, fake
    )
    embedding_provider: str = (
        ""  # embeds passages and questions: gemini, huggingface, azure_openai or fake. Empty = MODEL_PROVIDER
    )
    answer_provider: str = ""  # writes answers: gemini, anthropic, azure_openai or fake. Empty = MODEL_PROVIDER
    anthropic_api_key: str = ""
    embedding_cache_dir: str = ""  # where the local Hugging Face model files are; empty = the library default
    file_store_dir: str = "data/files"  # where uploaded files are kept (local FileStore)
    index_dir: str = "data/index"  # the local search index the worker writes
    max_upload_mb: int = 25
    max_files_per_upload: int = 20
    max_pages: int = 1000  # pages, slides or sheets in one file
    parse_timeout_seconds: int = 60
    parse_memory_mb: int = 1024
    ingest_max_attempts: int = 3
    deleted_retention_days: int = 30
    # Asking (milestone 5)
    fallback_provider: str = ""  # secondary answer provider (azure_openai or gemini); empty turns fallback off
    fallback_model: str = ""  # the model or deployment the secondary uses
    first_token_seconds: float = 10.0  # wait this long for a first word before using the secondary
    azure_openai_endpoint: str = ""
    azure_openai_key: str = ""
    azure_openai_reasoning_effort: str = "low"  # low, medium or high for GPT-5-family deployments; empty sends none
    # Azure (milestone 10). Locally everything stays "local"/"postgres"; production sets these in the environment.
    search_backend: str = "local"  # local (FAISS + BM25 files) or azure_search
    azure_search_endpoint: str = ""
    azure_search_index: str = "retriv-chunks"  # the embedding size is added to the name
    azure_search_key: str = ""  # development only; production signs in with a managed identity
    file_store: str = "local"  # local (a folder) or azure_blob
    azure_storage_account_url: str = ""
    azure_storage_connection_string: str = ""  # for the Azurite emulator
    azure_storage_container: str = "retriv-files"
    job_queue: str = "postgres"  # postgres, or servicebus to wake and scale the worker
    servicebus_namespace: str = ""  # <name>.servicebus.windows.net
    servicebus_connection_string: str = ""  # for an emulator
    servicebus_queue: str = "ingest"
    app_version: str = "dev"
    # Assumptions behind the re-index estimate shown before an admin saves a settings change.
    embedding_usd_per_million_tokens: float = 0.15
    reindex_tokens_per_minute: int = 100_000
    document_intelligence_endpoint: str = ""  # Azure Document Intelligence, for scanned PDFs
    document_intelligence_key: str = ""
    # JSON such as {"my-model": [1.0, 5.0]}: USD per million (input, output) tokens, over core/pricing.py's table.
    model_prices_json: str = ""
    argon2_memory_kib: int = 65536
    argon2_time_cost: int = 3

    @property
    def embedder_name(self) -> str:
        return self.embedding_provider or self.model_provider

    @property
    def answerer_name(self) -> str:
        return self.answer_provider or self.model_provider

    @property
    def model_prices(self) -> dict[str, tuple[float, float]]:
        if not self.model_prices_json.strip():
            return {}
        return {str(k): (float(v[0]), float(v[1])) for k, v in json.loads(self.model_prices_json).items()}

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def stand_in_model(self) -> bool:
        """True when a production deployment answers with the offline stand-in instead of a real model. The web app
        then says so, so nobody mistakes its quoted snippets for model output."""
        return self.is_production and self.answerer_name == "fake"

    @property
    def hosts(self) -> set[str]:
        return {h.strip().lower() for h in self.allowed_hosts.split(",") if h.strip()}

    @property
    def origins(self) -> set[str]:
        return {o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()}

    def check_startup(self) -> None:
        """Refuse to start with missing or unsafe settings."""
        if self.is_production:
            for name in ("database_url", "redis_url"):
                if name.upper() not in os.environ:
                    raise RuntimeError(f"{name.upper()} is required in production")
            if not self.cookie_secure:
                raise RuntimeError("COOKIE_SECURE must be on in production")
            if not self.hosts:
                raise RuntimeError("ALLOWED_HOSTS is required in production")
        if len(self.secret_key) < 32:
            raise RuntimeError("SECRET_KEY is required and must be at least 32 characters")
        if self.fallback_provider and not self.fallback_model:
            raise RuntimeError("FALLBACK_MODEL is required when FALLBACK_PROVIDER is set")
        if self.search_backend not in ("local", "azure_search"):
            raise RuntimeError("SEARCH_BACKEND must be local or azure_search")
        if self.search_backend == "azure_search" and not self.azure_search_endpoint:
            raise RuntimeError("AZURE_SEARCH_ENDPOINT is required when SEARCH_BACKEND is azure_search")
        if self.file_store not in ("local", "azure_blob"):
            raise RuntimeError("FILE_STORE must be local or azure_blob")
        if self.file_store == "azure_blob" and not (
            self.azure_storage_account_url or self.azure_storage_connection_string
        ):
            raise RuntimeError("AZURE_STORAGE_ACCOUNT_URL is required when FILE_STORE is azure_blob")
        if self.job_queue not in ("postgres", "servicebus"):
            raise RuntimeError("JOB_QUEUE must be postgres or servicebus")
        if self.job_queue == "servicebus" and not (self.servicebus_namespace or self.servicebus_connection_string):
            raise RuntimeError("SERVICEBUS_NAMESPACE is required when JOB_QUEUE is servicebus")
        if not self.totp_encryption_key:
            raise RuntimeError("TOTP_ENCRYPTION_KEY is required")
        try:
            _ = self.model_prices
        except (ValueError, TypeError, IndexError, AttributeError):
            raise RuntimeError("MODEL_PRICES_JSON must be a JSON object of model: [input, output]") from None


@lru_cache
def get_settings() -> Settings:
    return Settings()
