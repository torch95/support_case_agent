"""Configuration and secure secret management for GCP Support Case Automation Agent.

Production deployments read sensitive credentials from Google Cloud Secret Manager
using Workload Identity Federation / Application Default Credentials. Zero secrets
or service account JSON keys are ever hardcoded in source control.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)


class SecretResolver(Protocol):
    """Protocol for secret retrieval backends (Secret Manager or test doubles)."""

    def get_secret(self, secret_id: str, version: str = "latest") -> str:
        """Return the decoded secret payload for ``secret_id``."""
        ...


class SecretManagerProvider:
    """Fetches secrets from Google Cloud Secret Manager."""

    def __init__(self, project_id: str) -> None:
        if not project_id:
            raise ValueError(
                "GOOGLE_CLOUD_PROJECT must be set when SECRET_MANAGER_ENABLED=true."
            )
        self.project_id = project_id
        self._client = None

    def _get_client(self):
        if self._client is None:
            from google.cloud import secretmanager

            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(self, secret_id: str, version: str = "latest") -> str:
        """Access a secret version from Secret Manager."""
        resource_name = (
            f"projects/{self.project_id}/secrets/{secret_id}/versions/{version}"
        )
        response = self._get_client().access_secret_version(
            request={"name": resource_name}
        )
        return response.payload.data.decode("utf-8").strip()


class EnvironmentSecretProvider:
    """Reads secrets exclusively from environment variables for local development."""

    def get_secret(self, secret_id: str, version: str = "latest") -> str:
        del version
        env_key = secret_id.upper().replace("-", "_")
        value = os.environ.get(env_key, "")
        if not value:
            logger.debug("Environment secret %s is not set.", env_key)
        return value


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class ModelRoutingConfig:
    """Strategic model routing assigning tasks to Gemini Helium or Gemini Neon tiers.

    Explicitly pins model versions rather than floating aliases for production stability.
    """

    fast_model: str = "gemini-helium"
    reasoning_model: str = "gemini-4-neon"

    def model_for_role(self, role: str) -> str:
        """Route fast discovery/config/eval roles to Helium and planning/RCA roles to Neon."""
        reasoning_roles = {"coordinator", "threshold_advisor", "case_lifecycle_planner"}
        return self.reasoning_model if role in reasoning_roles else self.fast_model


@dataclass(frozen=True)
class AppConfig:
    """Runtime configuration loaded from environment variables and Secret Manager."""

    app_name: str = "gcp_support_case_agent"
    project_id: str = ""
    location: str = "us-central1"
    use_vertex_ai: bool = True
    secret_manager_enabled: bool = False
    gemini_api_key_secret_id: str = "support-agent-gemini-api-key"
    models: ModelRoutingConfig = field(default_factory=ModelRoutingConfig)
    session_db_url: str = "sqlite+aiosqlite:///./support_agent_sessions.db"
    memory_db_path: str = "./support_agent_memory.db"
    idempotency_db_path: str = "./support_agent_idempotency.db"
    service_packs_dir: str = str(Path(__file__).resolve().parents[2] / "service_packs")
    force_test_case: bool = True
    default_language: str = "en"
    circuit_breaker_max_cases_per_hour: int = 5
    compaction_interval: int = 4
    compaction_overlap_size: int = 1
    compaction_token_threshold: int = 8000
    compaction_event_retention_size: int = 4
    context_cache_min_tokens: int = 2048
    context_cache_ttl_seconds: int = 1800
    log_level: str = "INFO"
    otel_service_name: str = "gcp-support-case-agent"
    otel_exporter_endpoint: str = ""
    enable_cloud_dlp: bool = False

    @classmethod
    def from_env(cls) -> AppConfig:
        """Build configuration from process environment variables."""
        return cls(
            app_name=os.environ.get("APP_NAME", "gcp_support_case_agent"),
            project_id=os.environ.get("GOOGLE_CLOUD_PROJECT", ""),
            location=os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"),
            use_vertex_ai=_parse_bool(os.environ.get("GOOGLE_GENAI_USE_VERTEXAI"), True),
            secret_manager_enabled=_parse_bool(
                os.environ.get("SECRET_MANAGER_ENABLED"), False
            ),
            gemini_api_key_secret_id=os.environ.get(
                "GEMINI_API_KEY_SECRET_ID", "support-agent-gemini-api-key"
            ),
            models=ModelRoutingConfig(
                fast_model=os.environ.get("MODEL_FAST", "gemini-helium"),
                reasoning_model=os.environ.get("MODEL_REASONING", "gemini-4-neon"),
            ),
            session_db_url=os.environ.get(
                "SESSION_DB_URL", "sqlite+aiosqlite:///./support_agent_sessions.db"
            ),
            memory_db_path=os.environ.get("MEMORY_DB_PATH", "./support_agent_memory.db"),
            idempotency_db_path=os.environ.get(
                "IDEMPOTENCY_DB_PATH", "./support_agent_idempotency.db"
            ),
            force_test_case=_parse_bool(os.environ.get("FORCE_TEST_CASE"), True),
            default_language=os.environ.get("DEFAULT_SUPPORT_LANGUAGE", "en"),
            circuit_breaker_max_cases_per_hour=int(
                os.environ.get("CIRCUIT_BREAKER_MAX_CASES_PER_HOUR", "5")
            ),
            compaction_interval=int(os.environ.get("COMPACTION_INTERVAL", "4")),
            compaction_overlap_size=int(os.environ.get("COMPACTION_OVERLAP_SIZE", "1")),
            compaction_token_threshold=int(
                os.environ.get("COMPACTION_TOKEN_THRESHOLD", "8000")
            ),
            compaction_event_retention_size=int(
                os.environ.get("COMPACTION_EVENT_RETENTION_SIZE", "4")
            ),
            context_cache_min_tokens=int(
                os.environ.get("CONTEXT_CACHE_MIN_TOKENS", "2048")
            ),
            context_cache_ttl_seconds=int(
                os.environ.get("CONTEXT_CACHE_TTL_SECONDS", "1800")
            ),
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
            otel_service_name=os.environ.get(
                "OTEL_SERVICE_NAME", "gcp-support-case-agent"
            ),
            otel_exporter_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", ""),
            enable_cloud_dlp=_parse_bool(os.environ.get("ENABLE_CLOUD_DLP"), False),
        )

    def resolve_secret_provider(self) -> SecretResolver:
        """Return Secret Manager in production or environment lookup locally."""
        if self.secret_manager_enabled:
            return SecretManagerProvider(self.project_id)
        return EnvironmentSecretProvider()

    def load_api_key(self, provider: SecretResolver | None = None) -> str | None:
        """Load optional Gemini API key; returns ``None`` when using Vertex AI ADC."""
        if self.use_vertex_ai:
            return None
        resolver = provider or self.resolve_secret_provider()
        key = resolver.get_secret(self.gemini_api_key_secret_id)
        return key or None
