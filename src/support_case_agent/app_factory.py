"""Factory assembling the production ADK ``App``, plugins, memory, and idempotency."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .agents import build_support_case_agents
from .config import AppConfig
from .guardrails import GuardrailPolicyEngine, build_guardrail_plugin
from .idempotency import IdempotencyAndCircuitBreaker
from .memory import (
    AsyncMemoryConsolidationWorker,
    PersistentMemoryStore,
    create_database_session_service,
)
from .observability import (
    IntentOutcomeTracker,
    StructuredLogger,
    TracingManager,
    build_observability_plugin,
)
from .pii_redaction import PiiRedactor


@dataclass
class AppRuntimeBundle:
    """Bundles the ADK ``App`` alongside observability, memory, session, and lock stores."""

    app: Any
    config: AppConfig
    session_service: Any
    memory_store: PersistentMemoryStore
    memory_worker: AsyncMemoryConsolidationWorker
    idempotency: IdempotencyAndCircuitBreaker
    logger: StructuredLogger
    tracker: IntentOutcomeTracker
    tracer: TracingManager
    redactor: PiiRedactor


def build_app(config: AppConfig | None = None) -> AppRuntimeBundle:
    """Build the configured ADK ``App`` with compaction, caching, plugins, and DB state."""
    from google.adk.agents.context_cache_config import ContextCacheConfig
    from google.adk.apps import App, EventsCompactionConfig, ResumabilityConfig

    cfg = config or AppConfig.from_env()
    redactor = PiiRedactor(
        enable_cloud_dlp=cfg.enable_cloud_dlp,
        project_id=cfg.project_id,
    )
    logger = StructuredLogger(name=cfg.app_name, level=cfg.log_level, redactor=redactor)
    tracker = IntentOutcomeTracker(logger=logger, redactor=redactor)
    tracer = TracingManager(
        service_name=cfg.otel_service_name,
        otlp_endpoint=cfg.otel_exporter_endpoint,
        redactor=redactor,
    )
    plugins = [
        build_guardrail_plugin(GuardrailPolicyEngine(redactor=redactor)),
        build_observability_plugin(
            logger=logger,
            tracker=tracker,
            tracer=tracer,
            redactor=redactor,
        ),
    ]

    app = App(
        name=cfg.app_name,
        root_agent=build_support_case_agents(cfg),
        plugins=plugins,
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=cfg.compaction_interval,
            overlap_size=cfg.compaction_overlap_size,
            token_threshold=cfg.compaction_token_threshold,
            event_retention_size=cfg.compaction_event_retention_size,
        ),
        context_cache_config=ContextCacheConfig(
            ttl_seconds=cfg.context_cache_ttl_seconds,
            min_tokens=cfg.context_cache_min_tokens,
        ),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )

    session_service = create_database_session_service(cfg.session_db_url)
    memory_store = PersistentMemoryStore(cfg.memory_db_path, redactor=redactor)
    memory_worker = AsyncMemoryConsolidationWorker(memory_store)
    idempotency = IdempotencyAndCircuitBreaker(
        cfg.idempotency_db_path,
        max_cases_per_hour=cfg.circuit_breaker_max_cases_per_hour,
    )

    logger.log_event(
        "app_initialized",
        app_name=cfg.app_name,
        fast_model=cfg.models.fast_model,
        reasoning_model=cfg.models.reasoning_model,
        force_test_case=cfg.force_test_case,
        circuit_breaker_max_cases_per_hour=cfg.circuit_breaker_max_cases_per_hour,
    )
    return AppRuntimeBundle(
        app=app,
        config=cfg,
        session_service=session_service,
        memory_store=memory_store,
        memory_worker=memory_worker,
        idempotency=idempotency,
        logger=logger,
        tracker=tracker,
        tracer=tracer,
        redactor=redactor,
    )
