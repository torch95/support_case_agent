"""Strict Pydantic v2 JSON schemas for onboarding, telemetry, and case lifecycle tools."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictSchema(BaseModel):
    """Base schema rejecting unknown fields so LLM tool calls remain tightly bounded."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ActionStatus(str, Enum):
    """Normalized outcome statuses across all agent tools."""

    SUCCESS = "success"
    NOT_FOUND = "not_found"
    ERROR = "error"
    SKIPPED = "skipped"
    PENDING_CONFIRMATION = "pending_confirmation"
    CANCELLED = "cancelled"


class CasePriority(str, Enum):
    """Google Cloud Support API v2 allowed priorities (P0 is intentionally disallowed)."""

    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class AlertLifecycleState(str, Enum):
    """Monitoring alert state kept strictly distinct from Support Case state."""

    FIRING = "FIRING"
    REFIRING = "REFIRING"
    RESOLVED = "RESOLVED"


class SupportCaseState(str, Enum):
    """Cloud Support API v2 case state."""

    OPEN = "OPEN"
    IN_PROGRESS_GOOGLE_SUPPORT = "IN_PROGRESS_GOOGLE_SUPPORT"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    CLOSED = "CLOSED"


class RcaCategory(str, Enum):
    """3-way root cause classification preventing false-positive support tickets."""

    GCP_SERVICE_INCIDENT = "gcp_service_incident"
    CUSTOMER_QUOTA_EXHAUSTION = "customer_quota_exhaustion"
    CUSTOMER_APP_OR_NETWORK_ERROR = "customer_app_or_network_error"


class GuidedErrorResponse(StrictSchema):
    """Actionable error response guiding LLM recovery without unhandled crashes."""

    status: Literal[ActionStatus.ERROR, ActionStatus.NOT_FOUND] = ActionStatus.ERROR
    error_code: str
    message: str
    recovery_instructions: str
    suggested_alternatives: list[str] = Field(default_factory=list)


class DiscoverServicesInput(StrictSchema):
    """Input schema for read-only discovery of active GCP services and features."""

    project_id: str = Field(..., min_length=4, max_length=64)
    include_idle: bool = Field(
        default=False,
        description="Whether to include enabled APIs that have zero active resources or traffic.",
    )


class DiscoveredWorkload(StrictSchema):
    """Single discovered workload/feature with topology and SPOF risk signals."""

    workload_id: str
    service_key: str
    api_name: str
    resource_type: str
    location: str
    topology: str
    features: list[str] = Field(default_factory=list)
    active_30d: bool
    monthly_requests_est: int = Field(..., ge=0)
    is_spof: bool = False
    risk_tier: Literal["critical", "high", "medium", "low"]
    recommended_for_auto_case: bool


class DiscoverServicesOutput(StrictSchema):
    """Output schema for cross-checked GCP discovery (Service Usage + CAI + telemetry)."""

    status: Literal[ActionStatus.SUCCESS] = ActionStatus.SUCCESS
    project_id: str
    read_only_verified: bool = True
    workloads: list[DiscoveredWorkload]
    idle_apis_excluded: list[str] = Field(default_factory=list)


class ThresholdRecommendationInput(StrictSchema):
    """Input schema for service-specific threshold recommendation and customization."""

    service_key: str
    workload_id: str
    preset: Literal["conservative", "standard", "sensitive"] = "standard"
    custom_error_rate_pct: float | None = Field(default=None, gt=0.0, le=100.0)
    custom_min_requests_10m: int | None = Field(default=None, ge=1)
    custom_min_errors_10m: int | None = Field(default=None, ge=1)
    custom_exclude_codes: list[str] | None = None


class ThresholdPolicy(StrictSchema):
    """Recommended (or customized) alert threshold policy with noise guards and backtest."""

    status: Literal[ActionStatus.SUCCESS] = ActionStatus.SUCCESS
    service_key: str
    workload_id: str
    preset_used: str
    primary_metric: str
    threshold_value: float
    unit: str
    volume_guard_window_minutes: int
    min_requests: int
    min_errors: int
    sustained_duration_minutes: int
    exclude_codes: list[str]
    p1_immediate_trigger: str
    p2_to_p1_escalation_minutes: int
    p1_to_p2_stabilization_minutes: int
    backtest_30d_estimated_alerts: int
    noise_warning: str | None = None


class TelemetryAuditInput(StrictSchema):
    """Input schema for auditing logging, metrics, and tracing readiness."""

    project_id: str
    service_key: str
    workload_id: str
    mode: Literal["guide", "apply"] = "guide"


class TelemetryAuditOutput(StrictSchema):
    """Readiness audit with cost-safe logging guidance and optional apply gating."""

    status: Literal[ActionStatus.SUCCESS, ActionStatus.PENDING_CONFIRMATION] = (
        ActionStatus.SUCCESS
    )
    project_id: str
    service_key: str
    workload_id: str
    mode: str
    present_signals: list[str]
    missing_signals: list[str]
    cost_guardrails: list[str]
    recommended_commands: list[str]
    message: str


class GenerateAutomationConfigInput(StrictSchema):
    """Input schema for generating declarative config-as-code for auto case creation."""

    project_id: str
    service_key: str
    workload_id: str
    error_rate_threshold_pct: float = Field(..., gt=0.0, le=100.0)
    min_requests_10m: int = Field(..., ge=1)
    min_errors_10m: int = Field(..., ge=1)
    subscriber_emails: list[str] = Field(default_factory=list)
    preferred_language: Literal["en", "ko", "ja"] = "en"
    test_case_mode: bool = True


class NotificationPayloadInput(StrictSchema):
    """Input schema for generating Google Chat Card v2 or Slack Block Kit messages."""

    channel_type: Literal["google_chat", "slack"]
    alert_state: AlertLifecycleState
    case_state: SupportCaseState
    case_id: str
    priority: CasePriority
    service_key: str
    workload_id: str
    region: str
    error_rate_pct: float = Field(..., ge=0.0, le=100.0)
    latency_p95_sec: float = Field(..., ge=0.0)
    incident_id: str
    summary: str
    rca_category: RcaCategory = RcaCategory.GCP_SERVICE_INCIDENT


class EvaluateIncidentAlertInput(StrictSchema):
    """Input schema for Data Plane alert ingestion, 3-way RCA, dedup, and case filing."""

    project_id: str
    service_key: str
    workload_id: str
    region: str
    incident_id: str
    alert_state: AlertLifecycleState
    started_at_utc: str
    total_requests_10m: int = Field(..., ge=0)
    error_count_10m: int = Field(..., ge=0)
    status_code_breakdown: dict[str, int] = Field(default_factory=dict)
    latency_p95_sec: float = Field(..., ge=0.0)
    quota_utilization_pct: float = Field(default=0.0, ge=0.0, le=200.0)
    client_infra_healthy: bool = True
    sample_trace_ids: list[str] = Field(default_factory=list)
    error_message: str = ""
    subscriber_emails: list[str] = Field(default_factory=list)
    preferred_language: Literal["en", "ko", "ja"] = "en"


class UpdateCasePriorityInput(StrictSchema):
    """Input schema for HITL/Cloud-Tasks gated priority updates (`updateMask=priority`)."""

    case_id: str = Field(..., pattern=r"^projects/.+/cases/.+$")
    new_priority: CasePriority
    reason: str = Field(..., min_length=10, max_length=300)
    update_mask: Literal["priority"] = "priority"


class OnboardingPlanOutput(StrictSchema):
    """Structured output emitted by the Discovery & Policy Planner agents."""

    project_id: str
    selected_workloads: list[str]
    summary: str
    next_actions: list[str] = Field(default_factory=list)


class SelfEvalVerdict(StrictSchema):
    """Structured verdict emitted by the Policy & Self-Eval Reviewer agent."""

    passed: bool
    policy_violations: list[str] = Field(default_factory=list)
    pii_detected: bool = False
    test_case_enforced: bool = True
    revision_guidance: str = ""


class CaseLifecycleRecord(StrictSchema):
    """Represents a synthetic Cloud Support API v2 case stored in the demo ledger."""

    case_name: str
    project_id: str
    service_key: str
    workload_id: str
    region: str
    incident_id: str
    display_name: str
    description_redacted: str
    classification_id: str
    priority: CasePriority
    state: SupportCaseState
    language_code: str
    subscriber_emails: list[str] = Field(default_factory=list)
    test_case: bool = True
    comments: list[dict[str, Any]] = Field(default_factory=list)
    updated_at_utc: str
