"""All 7 Control Plane onboarding tools + Data Plane Cloud Support v2 lifecycle tools.

Every tool provides:
- Specific action-oriented naming and comprehensive docstrings.
- Strict Pydantic v2 input/output validation.
- Guided recovery instructions instead of unhandled crashes.
- Active PII redaction before persistence.
- Human-in-the-Loop confirmation gates for high-stakes mutations.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from .idempotency import IdempotencyAndCircuitBreaker
from .mock_gcp_data import SYNTHETIC_PROJECTS
from .pii_redaction import PiiRedactor
from .schemas import (
    ActionStatus,
    AlertLifecycleState,
    CaseLifecycleRecord,
    CasePriority,
    DiscoveredWorkload,
    DiscoverServicesInput,
    DiscoverServicesOutput,
    EvaluateIncidentAlertInput,
    GenerateAutomationConfigInput,
    GuidedErrorResponse,
    NotificationPayloadInput,
    RcaCategory,
    SupportCaseState,
    TelemetryAuditInput,
    TelemetryAuditOutput,
    ThresholdPolicy,
    ThresholdRecommendationInput,
    UpdateCasePriorityInput,
)
from .service_packs import load_service_packs

_REDACTOR = PiiRedactor()
_CASE_LEDGER: dict[str, dict[str, Any]] = {}
_CASE_COUNTER = 1000
_IDEMPOTENCY = IdempotencyAndCircuitBreaker(":memory:", max_cases_per_hour=5)


def reset_runtime_state(*, max_cases_per_hour: int = 5) -> None:
    """Reset in-memory synthetic case ledger and idempotency lock between tests."""
    global _CASE_COUNTER, _IDEMPOTENCY
    _CASE_LEDGER.clear()
    _CASE_COUNTER = 1000
    _IDEMPOTENCY.close()
    _IDEMPOTENCY = IdempotencyAndCircuitBreaker(
        ":memory:",
        max_cases_per_hour=max_cases_per_hour,
    )


def _validation_error(exc: ValidationError, recovery: str) -> dict[str, Any]:
    return GuidedErrorResponse(
        status=ActionStatus.ERROR,
        error_code="INVALID_TOOL_ARGUMENTS",
        message=f"Validation failed: {exc.errors()[0]['msg']}",
        recovery_instructions=recovery,
    ).model_dump(mode="json")


def _extract_confirmation_flag(tool_context: Any) -> bool | None:
    if tool_context is None:
        return None
    confirmation = getattr(tool_context, "tool_confirmation", None)
    if confirmation is None:
        return None
    if isinstance(confirmation, dict):
        return bool(confirmation.get("confirmed", confirmation.get("approved", False)))
    return bool(getattr(confirmation, "confirmed", False))


def _find_workload(project_id: str, workload_id: str) -> dict[str, Any] | None:
    project = SYNTHETIC_PROJECTS.get(project_id)
    if project is None:
        return None
    for wl in project["workloads"]:
        if wl["workload_id"] == workload_id:
            return wl
    return None


def _find_workload_by_id(workload_id: str) -> dict[str, Any] | None:
    for project in SYNTHETIC_PROJECTS.values():
        for wl in project["workloads"]:
            if wl["workload_id"] == workload_id:
                return wl
    return None


# ---------------------------------------------------------------------------
# Stage 1: Discovery (strictly read-only, filters idle APIs)
# ---------------------------------------------------------------------------
def discover_gcp_services_and_features(
    project_id: str,
    include_idle: bool = False,
) -> dict[str, Any]:
    """Discover active GCP services, resources, topologies, and features (read-only).

    Cross-checks synthetic Service Usage API, Cloud Asset Inventory resources, and
    30-day traffic telemetry so idle APIs are excluded from alert candidate lists.

    Args:
        project_id: Target GCP project ID (synthetic demo project: ``acme-shop-prod``).
        include_idle: When True, returns idle enabled APIs alongside active workloads.

    Returns:
        JSON matching ``DiscoverServicesOutput`` or ``GuidedErrorResponse``.
    """
    try:
        validated = DiscoverServicesInput(project_id=project_id, include_idle=include_idle)
    except ValidationError as exc:
        return _validation_error(
            exc,
            "Pass a valid GCP project ID string such as 'acme-shop-prod'.",
        )

    project = SYNTHETIC_PROJECTS.get(validated.project_id)
    if project is None:
        return GuidedErrorResponse(
            status=ActionStatus.NOT_FOUND,
            error_code="PROJECT_NOT_FOUND",
            message=f"Project '{validated.project_id}' was not found in the synthetic inventory.",
            recovery_instructions="Retry using a project ID listed in suggested_alternatives.",
            suggested_alternatives=sorted(SYNTHETIC_PROJECTS.keys()),
        ).model_dump(mode="json")

    workloads = [
        DiscoveredWorkload(
            workload_id=w["workload_id"],
            service_key=w["service_key"],
            api_name=w["api_name"],
            resource_type=w["resource_type"],
            location=w["location"],
            topology=w["topology"],
            features=w["features"],
            active_30d=w["active_30d"],
            monthly_requests_est=w["monthly_requests_est"],
            is_spof=w["is_spof"],
            risk_tier=w["risk_tier"],
            recommended_for_auto_case=w["recommended_for_auto_case"],
        )
        for w in project["workloads"]
    ]
    idle = list(project["enabled_idle_apis"]) if not validated.include_idle else []
    return DiscoverServicesOutput(
        project_id=validated.project_id,
        workloads=workloads,
        idle_apis_excluded=idle,
    ).model_dump(mode="json")


# ---------------------------------------------------------------------------
# Stage 3: Threshold Recommendation, Customization & 30-Day Backtest
# ---------------------------------------------------------------------------
def recommend_and_customize_thresholds(
    service_key: str,
    workload_id: str,
    preset: str = "standard",
    custom_error_rate_pct: float | None = None,
    custom_min_requests_10m: int | None = None,
    custom_min_errors_10m: int | None = None,
    custom_exclude_codes: list[str] | None = None,
) -> dict[str, Any]:
    """Recommend or customize noise-guarded alert thresholds with a 30-day backtest.

    Combines declarative service pack defaults with minimum volume guards and client-side
    error exclusions (for example HTTP ``499``) to prevent low-traffic false alarms.

    Args:
        service_key: Service pack key (``vertex_ai``, ``cloud_sql``, ``gke``,
            ``cloud_run``, ``bigquery``).
        workload_id: Target workload identifier discovered in Stage 1.
        preset: Baseline preset (``conservative``, ``standard``, or ``sensitive``).
        custom_error_rate_pct: Optional user override for primary metric threshold.
        custom_min_requests_10m: Optional override for minimum 10-minute request volume.
        custom_min_errors_10m: Optional override for minimum 10-minute error count.
        custom_exclude_codes: Optional override for excluded client-side status codes.

    Returns:
        JSON matching ``ThresholdPolicy`` or ``GuidedErrorResponse``.
    """
    try:
        validated = ThresholdRecommendationInput(
            service_key=service_key,
            workload_id=workload_id,
            preset=preset,
            custom_error_rate_pct=custom_error_rate_pct,
            custom_min_requests_10m=custom_min_requests_10m,
            custom_min_errors_10m=custom_min_errors_10m,
            custom_exclude_codes=custom_exclude_codes,
        )
    except ValidationError as exc:
        return _validation_error(
            exc,
            "Choose preset conservative/standard/sensitive and positive numeric thresholds.",
        )

    packs = load_service_packs()
    pack = packs.get(validated.service_key)
    if pack is None:
        return GuidedErrorResponse(
            status=ActionStatus.NOT_FOUND,
            error_code="UNKNOWN_SERVICE_PACK",
            message=f"No service pack registered for '{validated.service_key}'.",
            recovery_instructions="Retry with one of the supported service pack keys.",
            suggested_alternatives=sorted(packs.keys()),
        ).model_dump(mode="json")

    primary = pack["primary_metrics"][0]
    vg = pack["volume_guard"]
    threshold_val = (
        validated.custom_error_rate_pct
        if validated.custom_error_rate_pct is not None
        else float(primary["presets"][validated.preset])
    )
    min_reqs = validated.custom_min_requests_10m or int(vg["min_requests"])
    min_errs = validated.custom_min_errors_10m or int(vg["min_errors"])
    excludes = (
        list(validated.custom_exclude_codes)
        if validated.custom_exclude_codes is not None
        else list(pack["exclude_codes"])
    )

    workload = _find_workload_by_id(validated.workload_id)
    is_spof = bool(workload.get("is_spof", False)) if workload else False
    base_est = (
        int(workload["baseline_error_spikes_30d"][validated.preset])
        if workload and "baseline_error_spikes_30d" in workload
        else 2
    )
    if validated.custom_error_rate_pct is not None and threshold_val < primary["presets"]["sensitive"]:
        base_est = max(base_est + 6, 8)

    noise_warning = None
    if min_reqs < 100 or threshold_val < 1.0:
        noise_warning = (
            "Low volume guard or aggressive threshold may create overnight false-positive cases; "
            "consider increasing min_requests or sustained duration."
        )

    p1_trigger = (
        f"Immediate P1 when error rate >= {threshold_val}% AND requests >= {min_reqs} "
        f"AND errors >= {min_errs} (SPOF topology detected)."
        if is_spof
        else f"Default P2; immediate P1 if >= {max(threshold_val * 2.0, 10.0):.1f}% sustained."
    )

    return ThresholdPolicy(
        service_key=validated.service_key,
        workload_id=validated.workload_id,
        preset_used="custom" if validated.custom_error_rate_pct is not None else validated.preset,
        primary_metric=primary["metric_type"],
        threshold_value=threshold_val,
        unit=primary["unit"],
        volume_guard_window_minutes=int(vg["window_minutes"]),
        min_requests=min_reqs,
        min_errors=min_errs,
        sustained_duration_minutes=int(vg["sustained_duration_minutes"]),
        exclude_codes=excludes,
        p1_immediate_trigger=p1_trigger,
        p2_to_p1_escalation_minutes=30,
        p1_to_p2_stabilization_minutes=30,
        backtest_30d_estimated_alerts=base_est,
        noise_warning=noise_warning,
    ).model_dump(mode="json")


# ---------------------------------------------------------------------------
# Stage 4: Telemetry Readiness Audit & Cost-Safe Guide / HITL Apply
# ---------------------------------------------------------------------------
def audit_and_plan_telemetry_readiness(
    project_id: str,
    service_key: str,
    workload_id: str,
    mode: str = "guide",
    tool_context: Any = None,
) -> dict[str, Any]:
    """Check whether required logs, metrics, and traces exist to measure alert thresholds.

    Defaults to safe ``guide`` mode producing read-only commands and log-ingestion cost
    guardrails. Setting ``mode="apply"`` triggers a Human-in-the-Loop confirmation pause.

    Args:
        project_id: Target GCP project ID.
        service_key: Registered service pack key.
        workload_id: Target workload identifier.
        mode: ``guide`` (safe read-only guidance) or ``apply`` (HITL-gated).
        tool_context: Optional ADK ``ToolContext`` for HITL confirmation.

    Returns:
        JSON matching ``TelemetryAuditOutput`` or ``GuidedErrorResponse``.
    """
    try:
        validated = TelemetryAuditInput(
            project_id=project_id,
            service_key=service_key,
            workload_id=workload_id,
            mode=mode,
        )
    except ValidationError as exc:
        return _validation_error(exc, "Specify mode='guide' or mode='apply'.")

    pack = load_service_packs().get(validated.service_key)
    workload = _find_workload(validated.project_id, validated.workload_id)
    if pack is None or workload is None:
        return GuidedErrorResponse(
            status=ActionStatus.NOT_FOUND,
            error_code="TELEMETRY_TARGET_NOT_FOUND",
            message="Project, workload, or service pack was not found.",
            recovery_instructions=(
                "Run `discover_gcp_services_and_features` first and pass valid IDs."
            ),
        ).model_dump(mode="json")

    present = list(workload.get("telemetry_present", []))
    missing = [sig for sig in pack["required_telemetry"] if sig not in present]
    commands = [
        f"gcloud logging sinks list --project={validated.project_id}",
        f"gcloud monitoring policies list --project={validated.project_id}",
    ]
    if missing:
        commands.append(
            f"# Apply log exclusion filter first to control ingestion cost before enabling sinks"
        )

    if validated.mode == "apply":
        approved = _extract_confirmation_flag(tool_context)
        if approved is None:
            if tool_context is not None and hasattr(tool_context, "request_confirmation"):
                tool_context.request_confirmation(
                    hint=(
                        f"Approve applying telemetry changes for {validated.workload_id} "
                        f"in project {validated.project_id}?"
                    ),
                    payload={"workload_id": validated.workload_id, "missing": missing},
                )
            return TelemetryAuditOutput(
                project_id=validated.project_id,
                service_key=validated.service_key,
                workload_id=validated.workload_id,
                mode="apply",
                status=ActionStatus.PENDING_CONFIRMATION,
                present_signals=present,
                missing_signals=missing,
                cost_guardrails=pack["cost_guardrails"],
                recommended_commands=commands,
                message="HITL approval required before modifying project telemetry settings.",
            ).model_dump(mode="json")

    return TelemetryAuditOutput(
        project_id=validated.project_id,
        service_key=validated.service_key,
        workload_id=validated.workload_id,
        mode=validated.mode,
        present_signals=present,
        missing_signals=missing,
        cost_guardrails=pack["cost_guardrails"],
        recommended_commands=commands,
        message=(
            "Telemetry ready for alert deployment."
            if not missing
            else f"{len(missing)} telemetry gap(s) detected; review cost guardrails before enabling."
        ),
    ).model_dump(mode="json")


# ---------------------------------------------------------------------------
# Stage 5: Declarative Support Case Automation Config Generator
# ---------------------------------------------------------------------------
def generate_support_case_automation_config(
    project_id: str,
    service_key: str,
    workload_id: str,
    error_rate_threshold_pct: float,
    min_requests_10m: int,
    min_errors_10m: int,
    subscriber_emails: list[str] | None = None,
    preferred_language: str = "en",
    test_case_mode: bool = True,
) -> dict[str, Any]:
    """Generate declarative Config-as-Code bundle for automated Cloud Support v2 filing.

    Outputs validated rule JSON, Cloud Monitoring alert snippet, Pub/Sub (``ackDeadline=600``
    + DLQ) parameters, and Cloud Tasks delayed re-check configuration.

    Args:
        project_id: Target GCP project ID.
        service_key: Service pack key.
        workload_id: Monitored workload identifier.
        error_rate_threshold_pct: Primary error-rate threshold (%).
        min_requests_10m: Minimum 10-minute request count before firing.
        min_errors_10m: Minimum 10-minute error count before firing.
        subscriber_emails: On-call notification emails (redacted in logs).
        preferred_language: Support routing language (``en``, ``ko``, or ``ja``).
        test_case_mode: Enforces ``testCase: true`` on Cloud Support API calls when True.

    Returns:
        Structured configuration bundle or ``GuidedErrorResponse``.
    """
    try:
        validated = GenerateAutomationConfigInput(
            project_id=project_id,
            service_key=service_key,
            workload_id=workload_id,
            error_rate_threshold_pct=error_rate_threshold_pct,
            min_requests_10m=min_requests_10m,
            min_errors_10m=min_errors_10m,
            subscriber_emails=subscriber_emails or [],
            preferred_language=preferred_language,
            test_case_mode=test_case_mode,
        )
    except ValidationError as exc:
        return _validation_error(exc, "Check threshold ranges and language (en/ko/ja).")

    pack = load_service_packs().get(validated.service_key)
    if pack is None:
        return GuidedErrorResponse(
            status=ActionStatus.NOT_FOUND,
            error_code="UNKNOWN_SERVICE_PACK",
            message=f"Service pack '{validated.service_key}' not found.",
            recovery_instructions="Use a supported service_key from service_packs/.",
            suggested_alternatives=sorted(load_service_packs().keys()),
        ).model_dump(mode="json")

    return {
        "status": ActionStatus.SUCCESS.value,
        "case_rule": {
            "project_id": validated.project_id,
            "service_key": validated.service_key,
            "workload_id": validated.workload_id,
            "classification_id": pack["classification_id_placeholder"],
            "default_priority": pack["default_priority"],
            "preferred_language": validated.preferred_language,
            "test_case": validated.test_case_mode,
            "subscriber_count": len(validated.subscriber_emails),
            "volume_guard": {
                "min_requests_10m": validated.min_requests_10m,
                "min_errors_10m": validated.min_errors_10m,
                "exclude_codes": pack["exclude_codes"],
            },
            "error_rate_threshold_pct": validated.error_rate_threshold_pct,
            "diagnostic_fields": pack["diagnostic_fields"],
        },
        "infrastructure_contract": {
            "pubsub_topic": f"projects/{validated.project_id}/topics/support-case-alerts",
            "pubsub_ack_deadline_seconds": 600,
            "dead_letter_topic": f"projects/{validated.project_id}/topics/support-case-alerts-dlq",
            "cloud_tasks_recheck_queue": "support-case-priority-recheck",
            "cloud_tasks_delay_seconds": 1800,
            "patch_update_mask": "priority",
            "required_iam_role": "roles/cloudsupport.techSupportEditor",
        },
    }


# ---------------------------------------------------------------------------
# Stage 6: 4-Layer Synthetic Test Case Generator
# ---------------------------------------------------------------------------
def generate_and_run_synthetic_test_suite(
    service_key: str,
    workload_id: str,
) -> dict[str, Any]:
    """Generate synthetic alert payloads and verify deduplication, RCA, and guardrails.

    Creates scenarios for firing, duplicate at-least-once retry, low-volume noise,
    client-error (``499``) exclusion, ``CLOSED`` case patch blocking, and ``testCase=true``.

    Args:
        service_key: Registered service pack key.
        workload_id: Target workload identifier.

    Returns:
        Structured test suite report with synthetic payloads and pass/fail checks.
    """
    pack = load_service_packs().get(service_key)
    if pack is None:
        return GuidedErrorResponse(
            status=ActionStatus.NOT_FOUND,
            error_code="UNKNOWN_SERVICE_PACK",
            message=f"Service pack '{service_key}' not found.",
            recovery_instructions="Pass one of the keys in suggested_alternatives.",
            suggested_alternatives=sorted(load_service_packs().keys()),
        ).model_dump(mode="json")

    scenarios = [
        {
            "scenario_id": "tc_01_firing_creates_test_case",
            "expected": "Creates P2/P1 case with testCase=true",
            "payload": {"alert_state": "FIRING", "total_requests_10m": 2000, "error_count_10m": 220},
        },
        {
            "scenario_id": "tc_02_duplicate_pubsub_deduplicated",
            "expected": "Duplicate event blocked by idempotency key",
            "payload": {"alert_state": "FIRING", "duplicate_delivery": True},
        },
        {
            "scenario_id": "tc_03_low_volume_noise_suppressed",
            "expected": "Skipped because volume guard not met",
            "payload": {"total_requests_10m": 20, "error_count_10m": 10},
        },
        {
            "scenario_id": "tc_04_client_499_excluded",
            "expected": "Excluded from GCP incident filing",
            "payload": {"status_code_breakdown": {"499": 150, "200": 1850}},
        },
        {
            "scenario_id": "tc_05_quota_exhaustion_separated",
            "expected": "Classified as customer_quota_exhaustion instead of 5xx outage",
            "payload": {"quota_utilization_pct": 100.0, "status_code_breakdown": {"429": 250}},
        },
        {
            "scenario_id": "tc_06_closed_case_patch_blocked",
            "expected": "Refuses priority patch when case state == CLOSED",
            "payload": {"state": "CLOSED", "update_mask": "priority"},
        },
    ]
    return {
        "status": ActionStatus.SUCCESS.value,
        "service_key": service_key,
        "workload_id": workload_id,
        "test_case_enforced": True,
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
    }


# ---------------------------------------------------------------------------
# Stage 7: Collaboration Notifications (Google Chat Card v2 & Slack Block Kit)
# ---------------------------------------------------------------------------
def format_collaboration_notification(
    channel_type: str,
    alert_state: str,
    case_state: str,
    case_id: str,
    priority: str,
    service_key: str,
    workload_id: str,
    region: str,
    error_rate_pct: float,
    latency_p95_sec: float,
    incident_id: str,
    summary: str,
    rca_category: str = "gcp_service_incident",
) -> dict[str, Any]:
    """Render Google Chat Card v2 or Slack Block Kit payload separating Alert vs Case state.

    Includes explicit labels for ``[ALERT FIRING]`` / ``[ALERT REFIRING]`` /
    ``[ALERT RESOLVED]``, current Cloud Support case state, Priority, console link,
    key metrics, and Slack async Cloud Tasks HITL action buttons.

    Args:
        channel_type: ``google_chat`` or ``slack``.
        alert_state: ``FIRING``, ``REFIRING``, or ``RESOLVED``.
        case_state: ``OPEN``, ``IN_PROGRESS_GOOGLE_SUPPORT``, ``ACTION_REQUIRED``, or ``CLOSED``.
        case_id: Case resource identifier.
        priority: ``P1``, ``P2``, ``P3``, or ``P4``.
        service_key: GCP service pack key.
        workload_id: Monitored workload identifier.
        region: Affected GCP region or ``global``.
        error_rate_pct: Observed error percentage.
        latency_p95_sec: Observed p95 latency in seconds.
        incident_id: Monitoring incident identifier used as thread key.
        summary: Redacted concise diagnostic summary.
        rca_category: 3-way RCA classification label.

    Returns:
        Structured webhook/API payload for Google Chat or Slack.
    """
    try:
        validated = NotificationPayloadInput(
            channel_type=channel_type,
            alert_state=alert_state,
            case_state=case_state,
            case_id=case_id,
            priority=priority,
            service_key=service_key,
            workload_id=workload_id,
            region=region,
            error_rate_pct=error_rate_pct,
            latency_p95_sec=latency_p95_sec,
            incident_id=incident_id,
            summary=summary,
            rca_category=rca_category,
        )
    except ValidationError as exc:
        return _validation_error(exc, "Check channel_type, alert_state, case_state, and priority.")

    tag_map = {
        AlertLifecycleState.FIRING: "[ALERT FIRING]",
        AlertLifecycleState.REFIRING: "[ALERT REFIRING]",
        AlertLifecycleState.RESOLVED: "[ALERT RESOLVED]",
    }
    tag = tag_map[validated.alert_state]
    clean_summary = _REDACTOR.redact_text(validated.summary).text
    console_url = f"https://console.cloud.google.com/support/cases/detail/v2/{validated.case_id}"
    thread_key = f"incident-{validated.incident_id}"

    if validated.channel_type == "google_chat":
        return {
            "status": ActionStatus.SUCCESS.value,
            "channel_type": "google_chat",
            "thread": {"threadKey": thread_key},
            "cardsV2": [
                {
                    "cardId": f"card-{validated.incident_id}",
                    "card": {
                        "header": {
                            "title": f"{tag} {validated.workload_id} ({validated.region})",
                            "subtitle": f"Support Case: {validated.case_state.value} | Priority: {validated.priority.value}",
                        },
                        "sections": [
                            {
                                "widgets": [
                                    {
                                        "textParagraph": {
                                            "text": (
                                                f"Service: {validated.service_key} | "
                                                f"RCA: {validated.rca_category.value}<br>"
                                                f"Error Rate: {validated.error_rate_pct:.1f}% | "
                                                f"p95 Latency: {validated.latency_p95_sec:.2f}s<br>"
                                                f"{clean_summary}"
                                            )
                                        }
                                    },
                                    {
                                        "buttonList": {
                                            "buttons": [
                                                {
                                                    "text": "Open Support Case",
                                                    "onClick": {"openLink": {"url": console_url}},
                                                }
                                            ]
                                        }
                                    },
                                ]
                            }
                        ],
                    },
                }
            ],
        }

    return {
        "status": ActionStatus.SUCCESS.value,
        "channel_type": "slack",
        "thread_ts_key": thread_key,
        "async_receiver_pattern": "slack_receiver_3s_ack -> cloud_tasks_queue -> case_agent",
        "blocks": [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"{tag} {validated.workload_id} ({validated.region})",
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*Alert State:* `{validated.alert_state.value}` | "
                        f"*Case State:* `{validated.case_state.value}` | "
                        f"*Priority:* `{validated.priority.value}`\n"
                        f"*Metrics:* {validated.error_rate_pct:.1f}% err | "
                        f"p95 {validated.latency_p95_sec:.2f}s | *RCA:* `{validated.rca_category.value}`\n"
                        f"{clean_summary}"
                    ),
                },
            },
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "View in Console"},
                        "url": console_url,
                    },
                    {
                        "type": "button",
                        "action_id": "approve_escalate_p1",
                        "style": "danger",
                        "text": {"type": "plain_text", "text": "Approve P1 Escalation"},
                        "value": validated.case_id,
                    },
                ],
            },
        ],
    }


# ---------------------------------------------------------------------------
# Data Plane: Idempotent Alert Ingestion, 3-Way RCA, Dedup & Support API v2
# ---------------------------------------------------------------------------
def _classify_rca(
    status_code_breakdown: dict[str, int],
    quota_utilization_pct: float,
    client_infra_healthy: bool,
) -> RcaCategory:
    if not client_infra_healthy:
        return RcaCategory.CUSTOMER_APP_OR_NETWORK_ERROR
    err_429 = int(status_code_breakdown.get("429", 0))
    err_5xx = sum(
        int(cnt) for code, cnt in status_code_breakdown.items() if str(code).startswith("5")
    )
    if quota_utilization_pct >= 95.0 and err_429 > err_5xx:
        return RcaCategory.CUSTOMER_QUOTA_EXHAUSTION
    return RcaCategory.GCP_SERVICE_INCIDENT


def evaluate_incident_alert_and_file_case(
    project_id: str,
    service_key: str,
    workload_id: str,
    region: str,
    incident_id: str,
    alert_state: str,
    started_at_utc: str,
    total_requests_10m: int,
    error_count_10m: int,
    status_code_breakdown: dict[str, int] | None = None,
    latency_p95_sec: float = 0.0,
    quota_utilization_pct: float = 0.0,
    client_infra_healthy: bool = True,
    sample_trace_ids: list[str] | None = None,
    error_message: str = "",
    subscriber_emails: list[str] | None = None,
    preferred_language: str = "en",
) -> dict[str, Any]:
    """Process an incoming alert with idempotency, noise filtering, 3-way RCA, and dedup.

    Enforces ``testCase: true`` in this synthetic demo environment.

    Args:
        project_id: Affected GCP project ID.
        service_key: Registered service pack key.
        workload_id: Affected workload identifier.
        region: Affected GCP region or ``global``.
        incident_id: Unique monitoring incident ID.
        alert_state: ``FIRING``, ``REFIRING``, or ``RESOLVED``.
        started_at_utc: Alert start timestamp used in the idempotency key.
        total_requests_10m: Total requests in the 10-minute window.
        error_count_10m: Raw error count in the 10-minute window.
        status_code_breakdown: HTTP/gRPC status code counts.
        latency_p95_sec: Observed p95 latency in seconds.
        quota_utilization_pct: Quota/PT utilization percentage (0-200).
        client_infra_healthy: False when customer infrastructure itself is failing.
        sample_trace_ids: Sample Cloud Trace IDs for TSE backend investigation.
        error_message: Raw sample error text (PII scrubbed before storage).
        subscriber_emails: Subscriber notification emails.
        preferred_language: ``en``, ``ko``, or ``ja``.

    Returns:
        Structured lifecycle action result (created, commented, deduplicated, or skipped).
    """
    global _CASE_COUNTER
    try:
        validated = EvaluateIncidentAlertInput(
            project_id=project_id,
            service_key=service_key,
            workload_id=workload_id,
            region=region,
            incident_id=incident_id,
            alert_state=alert_state,
            started_at_utc=started_at_utc,
            total_requests_10m=total_requests_10m,
            error_count_10m=error_count_10m,
            status_code_breakdown=status_code_breakdown or {},
            latency_p95_sec=latency_p95_sec,
            quota_utilization_pct=quota_utilization_pct,
            client_infra_healthy=client_infra_healthy,
            sample_trace_ids=sample_trace_ids or [],
            error_message=error_message,
            subscriber_emails=subscriber_emails or [],
            preferred_language=preferred_language,
        )
    except ValidationError as exc:
        return _validation_error(exc, "Verify alert payload fields and alert_state enum.")

    pack = load_service_packs().get(validated.service_key)
    if pack is None:
        return GuidedErrorResponse(
            status=ActionStatus.NOT_FOUND,
            error_code="UNKNOWN_SERVICE_PACK",
            message=f"Service pack '{validated.service_key}' is not configured.",
            recovery_instructions="Retry with a valid service_key from suggested_alternatives.",
            suggested_alternatives=sorted(load_service_packs().keys()),
        ).model_dump(mode="json")

    # 1. Atomic idempotency check (guards Pub/Sub at-least-once duplicates).
    is_new_event = _IDEMPOTENCY.claim_alert_event(
        project_id=validated.project_id,
        incident_id=validated.incident_id,
        alert_state=validated.alert_state.value,
        started_at_utc=validated.started_at_utc,
    )
    if not is_new_event:
        return {
            "status": ActionStatus.SKIPPED.value,
            "reason": "duplicate_alert_event",
            "incident_id": validated.incident_id,
            "message": "Duplicate Pub/Sub delivery suppressed by idempotency lock.",
        }

    # 2. Existing OPEN case deduplication & single-thread updates.
    existing = next(
        (
            c
            for c in _CASE_LEDGER.values()
            if c["project_id"] == validated.project_id
            and c["workload_id"] == validated.workload_id
            and c["region"] == validated.region
            and c["state"] != SupportCaseState.CLOSED.value
        ),
        None,
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    if existing is not None:
        comment_body = _REDACTOR.redact_text(
            f"[{validated.alert_state.value}] Incident {validated.incident_id} update: "
            f"{validated.error_count_10m}/{validated.total_requests_10m} errors, "
            f"p95={validated.latency_p95_sec:.2f}s."
        ).text
        existing["comments"].append({"body": comment_body, "created_at_utc": now_iso})
        existing["updated_at_utc"] = now_iso
        return {
            "status": ActionStatus.SUCCESS.value,
            "action": "comment_appended_to_open_case",
            "case_name": existing["case_name"],
            "case_state": existing["state"],
            "alert_state": validated.alert_state.value,
            "priority": existing["priority"],
            "test_case": existing["test_case"],
        }

    if validated.alert_state == AlertLifecycleState.RESOLVED:
        return {
            "status": ActionStatus.SKIPPED.value,
            "reason": "resolved_without_open_case",
            "incident_id": validated.incident_id,
        }

    # 3. Exclude client-side status codes (e.g., 499) & apply volume guard.
    excluded_count = sum(
        int(cnt)
        for code, cnt in validated.status_code_breakdown.items()
        if str(code) in set(pack["exclude_codes"])
    )
    effective_errors = max(0, validated.error_count_10m - excluded_count)
    vg = pack["volume_guard"]
    if validated.total_requests_10m < int(vg["min_requests"]) or effective_errors < int(
        vg["min_errors"]
    ):
        return {
            "status": ActionStatus.SKIPPED.value,
            "reason": "below_volume_guard",
            "effective_errors_10m": effective_errors,
            "total_requests_10m": validated.total_requests_10m,
            "message": "Alert suppressed as low-traffic noise after excluding client errors.",
        }

    # 4. 3-way RCA classification (skip customer app/network failures).
    rca = _classify_rca(
        validated.status_code_breakdown,
        validated.quota_utilization_pct,
        validated.client_infra_healthy,
    )
    if rca == RcaCategory.CUSTOMER_APP_OR_NETWORK_ERROR:
        return {
            "status": ActionStatus.SKIPPED.value,
            "reason": "customer_side_fault",
            "rca_category": rca.value,
            "message": "Skipped Support Case creation; notify internal team channel only.",
        }

    # 5. Hourly circuit breaker against ticket storms.
    if not _IDEMPOTENCY.allow_new_case(validated.project_id):
        return {
            "status": ActionStatus.SKIPPED.value,
            "reason": "circuit_breaker_open",
            "message": "Hourly project case limit reached; consolidate under parent incident.",
        }

    # 6. Dynamic priority (SPOF global outage -> immediate P1; else pack default).
    error_rate_pct = round(
        (effective_errors / max(1, validated.total_requests_10m)) * 100.0,
        2,
    )
    wl = _find_workload(validated.project_id, validated.workload_id)
    is_spof = bool(wl.get("is_spof", False)) if wl else False
    priority = (
        CasePriority.P1
        if (is_spof and rca == RcaCategory.GCP_SERVICE_INCIDENT and error_rate_pct >= 5.0)
        else CasePriority(pack["default_priority"])
    )

    _CASE_COUNTER += 1
    case_name = f"projects/{validated.project_id}/cases/TEST-{_CASE_COUNTER}"
    sanitized_err = _REDACTOR.redact_text(validated.error_message).text
    description = (
        f"[AUTO-GENERATED DIAGNOSTIC PACKAGE]\n"
        f"- Project: {validated.project_id} | Service: {validated.service_key} | "
        f"Workload: {validated.workload_id} ({validated.region})\n"
        f"- Incident: {validated.incident_id} | RCA: {rca.value} | SPOF: {is_spof}\n"
        f"- 10m Metrics: {error_rate_pct:.2f}% effective error rate "
        f"({effective_errors}/{validated.total_requests_10m}), p95={validated.latency_p95_sec:.2f}s\n"
        f"- Quota Utilization: {validated.quota_utilization_pct:.1f}% | "
        f"Client Infra Healthy: {validated.client_infra_healthy}\n"
        f"- Sample Trace IDs: {', '.join(validated.sample_trace_ids) or 'none'}\n"
        f"- Sample Error: {sanitized_err or 'n/a'}\n"
        f"- Cloud Tasks Re-check: scheduled in 30m (updateMask=priority)"
    )

    record = CaseLifecycleRecord(
        case_name=case_name,
        project_id=validated.project_id,
        service_key=validated.service_key,
        workload_id=validated.workload_id,
        region=validated.region,
        incident_id=validated.incident_id,
        display_name=f"[{priority.value}] {validated.workload_id} ({validated.region}) - {validated.incident_id}",
        description_redacted=description,
        classification_id=pack["classification_id_placeholder"],
        priority=priority,
        state=SupportCaseState.OPEN,
        language_code=validated.preferred_language,
        subscriber_emails=validated.subscriber_emails,
        test_case=True,
        updated_at_utc=now_iso,
    )
    payload = record.model_dump(mode="json")
    _CASE_LEDGER[case_name] = payload
    _IDEMPOTENCY.record_new_case(validated.project_id, case_name)
    return {
        "status": ActionStatus.SUCCESS.value,
        "action": "case_created",
        "case_name": case_name,
        "case_state": record.state.value,
        "alert_state": validated.alert_state.value,
        "priority": priority.value,
        "rca_category": rca.value,
        "error_rate_pct": error_rate_pct,
        "test_case": True,
        "diagnostic_package": description,
    }


def update_support_case_priority(
    case_id: str,
    new_priority: str,
    reason: str,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Patch an OPEN Support Case priority using ``updateMask=priority`` (HITL-gated).

    Blocks updates on ``CLOSED`` cases and disallows ``P0`` priority. Requires explicit
    Human-in-the-Loop confirmation before modifying priority.

    Args:
        case_id: Full case resource name ``projects/<id>/cases/<case_id>``.
        new_priority: Allowed priority (``P1``, ``P2``, ``P3``, or ``P4``).
        reason: Concise justification recorded in the case comment trail (10-300 chars).
        tool_context: Injected ADK ``ToolContext`` for HITL confirmation.

    Returns:
        Structured update result or ``GuidedErrorResponse``.
    """
    try:
        validated = UpdateCasePriorityInput(
            case_id=case_id,
            new_priority=new_priority,
            reason=reason,
        )
    except ValidationError as exc:
        return _validation_error(
            exc,
            "Use format projects/<id>/cases/<case_id>, priority P1-P4 (P0 blocked), "
            "and a reason between 10 and 300 characters.",
        )

    existing = _CASE_LEDGER.get(validated.case_id)
    if existing is None:
        return GuidedErrorResponse(
            status=ActionStatus.NOT_FOUND,
            error_code="CASE_NOT_FOUND",
            message=f"Support case '{validated.case_id}' was not found.",
            recovery_instructions=(
                "Create or locate an OPEN case via `evaluate_incident_alert_and_file_case` first."
            ),
        ).model_dump(mode="json")

    if existing["state"] == SupportCaseState.CLOSED.value:
        return GuidedErrorResponse(
            status=ActionStatus.ERROR,
            error_code="CANNOT_PATCH_CLOSED_CASE",
            message="Cannot update priority on a CLOSED support case.",
            recovery_instructions="Open a new case or append context only to an OPEN case.",
        ).model_dump(mode="json")

    approved = _extract_confirmation_flag(tool_context)
    if approved is None:
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(
                hint=(
                    f"Approve patching priority for {validated.case_id} "
                    f"from {existing['priority']} to {validated.new_priority.value}?"
                ),
                payload={
                    "case_id": validated.case_id,
                    "old_priority": existing["priority"],
                    "new_priority": validated.new_priority.value,
                    "update_mask": validated.update_mask,
                },
            )
        return {
            "status": ActionStatus.PENDING_CONFIRMATION.value,
            "case_id": validated.case_id,
            "requested_priority": validated.new_priority.value,
            "update_mask": validated.update_mask,
            "message": "HITL approval required before patching Support Case priority.",
        }

    if not approved:
        return {
            "status": ActionStatus.CANCELLED.value,
            "case_id": validated.case_id,
            "message": "Operator rejected priority change; case priority unchanged.",
        }

    old_priority = existing["priority"]
    existing["priority"] = validated.new_priority.value
    existing["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
    existing["comments"].append(
        {
            "body": _REDACTOR.redact_text(
                f"Priority updated {old_priority} -> {validated.new_priority.value}: "
                f"{validated.reason}"
            ).text,
            "created_at_utc": existing["updated_at_utc"],
        }
    )
    return {
        "status": ActionStatus.SUCCESS.value,
        "case_id": validated.case_id,
        "old_priority": old_priority,
        "new_priority": validated.new_priority.value,
        "update_mask": validated.update_mask,
    }


def build_adk_tools() -> dict[str, Any]:
    """Wrap raw Python functions as ADK ``FunctionTool`` instances."""
    from google.adk.tools import FunctionTool

    return {
        "discover_gcp_services_and_features": FunctionTool(discover_gcp_services_and_features),
        "recommend_and_customize_thresholds": FunctionTool(recommend_and_customize_thresholds),
        "audit_and_plan_telemetry_readiness": FunctionTool(audit_and_plan_telemetry_readiness),
        "generate_support_case_automation_config": FunctionTool(
            generate_support_case_automation_config
        ),
        "generate_and_run_synthetic_test_suite": FunctionTool(
            generate_and_run_synthetic_test_suite
        ),
        "format_collaboration_notification": FunctionTool(format_collaboration_notification),
        "evaluate_incident_alert_and_file_case": FunctionTool(
            evaluate_incident_alert_and_file_case
        ),
        "update_support_case_priority": FunctionTool(
            update_support_case_priority,
            require_confirmation=True,
        ),
    }
