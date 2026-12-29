"""Structured JSON logging, OpenTelemetry tracing, and Intent-vs-Outcome audit plugin.

Every audit log passes through ``PiiRedactor`` before emission so sensitive fields are
never written to stdout, Cloud Logging, or trace attributes.
"""

from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator

from .pii_redaction import PiiRedactor


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JsonLogFormatter(logging.Formatter):
    """Formats standard Python log records as single-line structured JSON."""

    def __init__(self, redactor: PiiRedactor | None = None) -> None:
        super().__init__()
        self._redactor = redactor or PiiRedactor()

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": _utc_now_iso(),
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra_fields = getattr(record, "structured_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        sanitized = self._redactor.redact_payload(payload)
        return json.dumps(sanitized, default=str, ensure_ascii=False)


class StructuredLogger:
    """Thin structured JSON logger emitting PII-scrubbed audit events."""

    def __init__(
        self,
        name: str = "support_case_agent",
        *,
        level: str = "INFO",
        redactor: PiiRedactor | None = None,
        stream: Any = None,
    ) -> None:
        self._redactor = redactor or PiiRedactor()
        self._logger = logging.getLogger(name)
        self._logger.setLevel(getattr(logging, level.upper(), logging.INFO))
        if not self._logger.handlers:
            handler = logging.StreamHandler(stream or sys.stdout)
            handler.setFormatter(JsonLogFormatter(self._redactor))
            self._logger.addHandler(handler)
            self._logger.propagate = False

    def log_event(self, event: str, *, level: str = "INFO", **fields: Any) -> dict[str, Any]:
        """Emit a structured JSON log record and return the sanitized record payload."""
        sanitized = self._redactor.redact_payload({"event": event, **fields})
        log_level = getattr(logging, level.upper(), logging.INFO)
        self._logger.log(
            log_level,
            event,
            extra={"structured_fields": sanitized},
        )
        return sanitized


@dataclass
class AuditRecord:
    """Correlates an agent's intended action before execution with its actual outcome."""

    correlation_id: str
    phase: str
    component: str
    intent: dict[str, Any]
    started_at_utc: str
    started_monotonic: float
    outcome: dict[str, Any] = field(default_factory=dict)
    completed_at_utc: str | None = None
    duration_ms: float | None = None
    status: str = "in_progress"

    def to_dict(self) -> dict[str, Any]:
        return {
            "correlation_id": self.correlation_id,
            "phase": self.phase,
            "component": self.component,
            "intent": self.intent,
            "outcome": self.outcome,
            "status": self.status,
            "started_at_utc": self.started_at_utc,
            "completed_at_utc": self.completed_at_utc,
            "duration_ms": self.duration_ms,
        }


class IntentOutcomeTracker:
    """Captures paired intent-before and outcome-after records for audit compliance."""

    def __init__(
        self,
        logger: StructuredLogger,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self._logger = logger
        self._redactor = redactor or PiiRedactor()
        self._inflight: dict[str, AuditRecord] = {}
        self.history: list[AuditRecord] = []

    def record_intent(
        self,
        *,
        component: str,
        action: str,
        arguments: dict[str, Any] | None = None,
        correlation_id: str | None = None,
    ) -> str:
        """Log the agent's intended action *before* execution."""
        cid = correlation_id or uuid.uuid4().hex[:12]
        intent_payload = self._redactor.redact_payload(
            {"action": action, "arguments": arguments or {}}
        )
        record = AuditRecord(
            correlation_id=cid,
            phase="intent",
            component=component,
            intent=intent_payload,
            started_at_utc=_utc_now_iso(),
            started_monotonic=time.monotonic(),
        )
        self._inflight[cid] = record
        self._logger.log_event(
            "agent_intent",
            correlation_id=cid,
            component=component,
            intent=intent_payload,
        )
        return cid

    def record_outcome(
        self,
        correlation_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> AuditRecord:
        """Log the actual outcome *after* execution and pair it with its intent record."""
        record = self._inflight.pop(correlation_id, None)
        if record is None:
            record = AuditRecord(
                correlation_id=correlation_id,
                phase="outcome",
                component="unknown",
                intent={},
                started_at_utc=_utc_now_iso(),
                started_monotonic=time.monotonic(),
            )
        record.phase = "completed"
        record.status = status
        record.completed_at_utc = _utc_now_iso()
        record.duration_ms = round((time.monotonic() - record.started_monotonic) * 1000, 2)
        outcome_payload: dict[str, Any] = {"status": status}
        if result is not None:
            outcome_payload["result"] = result
        if error is not None:
            outcome_payload["error"] = error
        record.outcome = self._redactor.redact_payload(outcome_payload)
        self.history.append(record)
        self._logger.log_event(
            "agent_outcome",
            level="ERROR" if status == "error" else "INFO",
            **record.to_dict(),
        )
        return record


class _NoOpSpan:
    """Lightweight fallback span when OpenTelemetry packages are not installed."""

    def set_attribute(self, key: str, value: Any) -> None:
        del key, value

    def record_exception(self, exc: BaseException) -> None:
        del exc


class TracingManager:
    """Configures OpenTelemetry tracing with optional OTLP export and span helpers."""

    def __init__(
        self,
        service_name: str = "gcp-support-case-agent",
        otlp_endpoint: str = "",
        redactor: PiiRedactor | None = None,
    ) -> None:
        self.service_name = service_name
        self.otlp_endpoint = otlp_endpoint
        self._redactor = redactor or PiiRedactor()
        self._tracer = self._build_tracer()

    def _build_tracer(self):
        try:
            from opentelemetry import trace
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

            resource = Resource.create({"service.name": self.service_name})
            provider = TracerProvider(resource=resource)
            if self.otlp_endpoint:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                    OTLPSpanExporter,
                )

                exporter = OTLPSpanExporter(endpoint=self.otlp_endpoint)
                provider.add_span_processor(BatchSpanProcessor(exporter))
            else:
                # Default to safe non-blocking local exporter only when explicitly enabled.
                provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
            trace.set_tracer_provider(provider)
            return trace.get_tracer(self.service_name)
        except Exception:  # noqa: BLE001
            return None

    @contextmanager
    def start_span(self, name: str, attributes: dict[str, Any] | None = None) -> Iterator[Any]:
        """Open a trace span with PII-scrubbed attributes linked to the parent context."""
        safe_attrs = self._redactor.redact_payload(attributes or {})
        if self._tracer is None:
            yield _NoOpSpan()
            return
        with self._tracer.start_as_current_span(name) as span:
            for key, value in safe_attrs.items():
                if isinstance(value, (str, bool, int, float)):
                    span.set_attribute(key, value)
                else:
                    span.set_attribute(key, json.dumps(value, default=str))
            yield span


def build_observability_plugin(
    logger: StructuredLogger | None = None,
    tracker: IntentOutcomeTracker | None = None,
    tracer: TracingManager | None = None,
    redactor: PiiRedactor | None = None,
):
    """Create an ADK ``BasePlugin`` capturing JSON logs, intent/outcome, and OTel spans."""
    from google.adk.plugins.base_plugin import BasePlugin

    active_redactor = redactor or PiiRedactor()
    active_logger = logger or StructuredLogger(redactor=active_redactor)
    active_tracker = tracker or IntentOutcomeTracker(active_logger, active_redactor)
    active_tracer = tracer or TracingManager(redactor=active_redactor)

    class ObservabilityAuditPlugin(BasePlugin):
        """Global ADK lifecycle plugin emitting traces and paired intent/outcome logs."""

        def __init__(self) -> None:
            super().__init__(name="observability_audit_plugin")
            self.tracker = active_tracker
            self.logger = active_logger
            self.tracer = active_tracer
            self._tool_cids: dict[str, str] = {}
            self._agent_cids: dict[str, str] = {}

        async def before_agent_callback(self, *, agent, callback_context):
            key = f"{callback_context.invocation_id}:{agent.name}"
            cid = self.tracker.record_intent(
                component=agent.name,
                action="run_agent",
                arguments={"invocation_id": callback_context.invocation_id},
            )
            self._agent_cids[key] = cid
            return None

        async def after_agent_callback(self, *, agent, callback_context):
            key = f"{callback_context.invocation_id}:{agent.name}"
            cid = self._agent_cids.pop(key, f"missing-{agent.name}")
            self.tracker.record_outcome(
                cid,
                status="success",
                result={"agent": agent.name},
            )
            return None

        async def before_tool_callback(self, *, tool, tool_args, tool_context):
            call_key = tool_context.function_call_id or f"{tool.name}-{uuid.uuid4().hex[:6]}"
            with self.tracer.start_span(
                f"tool.{tool.name}.intent",
                {"tool.name": tool.name, "invocation_id": tool_context.invocation_id},
            ):
                cid = self.tracker.record_intent(
                    component=f"tool:{tool.name}",
                    action=tool.name,
                    arguments=dict(tool_args),
                )
            self._tool_cids[call_key] = cid
            return None

        async def after_tool_callback(self, *, tool, tool_args, tool_context, result):
            del tool_args
            call_key = tool_context.function_call_id or tool.name
            cid = self._tool_cids.pop(call_key, f"missing-{tool.name}")
            status = str(result.get("status", "success")) if isinstance(result, dict) else "success"
            with self.tracer.start_span(
                f"tool.{tool.name}.outcome",
                {"tool.name": tool.name, "tool.status": status},
            ):
                self.tracker.record_outcome(
                    cid,
                    status=status,
                    result=result if isinstance(result, dict) else {"value": result},
                )
            return None

        async def on_tool_error_callback(self, *, tool, tool_args, tool_context, error):
            del tool_args
            call_key = tool_context.function_call_id or tool.name
            cid = self._tool_cids.pop(call_key, f"missing-{tool.name}")
            self.tracker.record_outcome(
                cid,
                status="error",
                error=f"{type(error).__name__}: {error}",
            )
            return {
                "status": "error",
                "error_code": type(error).__name__,
                "message": "Tool execution failed unexpectedly.",
                "recovery_instructions": (
                    "Validate the tool arguments against the schema and retry once, "
                    "or escalate to an on-call SRE engineer."
                ),
            }

    return ObservabilityAuditPlugin()
