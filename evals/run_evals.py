"""Automated 18-scenario golden evaluation harness for CloudCase Autopilot."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from support_case_agent.config import ModelRoutingConfig  # noqa: E402
from support_case_agent.guardrails import GuardrailPolicyEngine  # noqa: E402
from support_case_agent.tools import (  # noqa: E402
    audit_and_plan_telemetry_readiness,
    discover_gcp_services_and_features,
    evaluate_incident_alert_and_file_case,
    format_collaboration_notification,
    generate_and_run_synthetic_test_suite,
    generate_support_case_automation_config,
    recommend_and_customize_thresholds,
    reset_runtime_state,
    update_support_case_priority,
)


def evaluate_case(case: dict[str, Any]) -> tuple[bool, str]:
    kind = case["type"]
    reset_runtime_state()

    if kind == "discovery":
        res = discover_gcp_services_and_features(case["project_id"])
        ok = (
            res["status"] == "success"
            and len(res["workloads"]) >= case["expected_min_workloads"]
            and case["expected_idle_excluded"] in res["idle_apis_excluded"]
        )
        return ok, "ok" if ok else str(res)

    if kind == "tool_error":
        res = discover_gcp_services_and_features(**case["args"])
        ok = (
            res.get("error_code") == case["expected_error_code"]
            and bool(res.get("recovery_instructions"))
        )
        return ok, "ok" if ok else str(res)

    if kind == "threshold":
        res = recommend_and_customize_thresholds(**case["args"])
        ok = (
            res["status"] == "success"
            and res["threshold_value"] == case["expected_threshold"]
            and case["expected_exclude"] in res["exclude_codes"]
        )
        return ok, "ok" if ok else str(res)

    if kind == "threshold_warning":
        res = recommend_and_customize_thresholds(**case["args"])
        ok = res["status"] == "success" and bool(res.get("noise_warning"))
        return ok, "ok" if ok else str(res)

    if kind == "telemetry":
        res = audit_and_plan_telemetry_readiness(**case["args"])
        ok = (
            res["status"] == case["expected_status"]
            and (len(res["missing_signals"]) > 0) == case["expect_missing_gt_zero"]
            and len(res["cost_guardrails"]) > 0
        )
        return ok, "ok" if ok else str(res)

    if kind == "config_gen":
        res = generate_support_case_automation_config(**case["args"])
        infra = res.get("infrastructure_contract", {})
        ok = (
            res["status"] == "success"
            and infra.get("pubsub_ack_deadline_seconds") == 600
            and infra.get("patch_update_mask") == "priority"
            and res["case_rule"]["test_case"] is True
        )
        return ok, "ok" if ok else str(res)

    if kind == "test_suite_gen":
        res = generate_and_run_synthetic_test_suite(**case["args"])
        ok = (
            res["status"] == "success"
            and res["test_case_enforced"] is True
            and res["scenario_count"] >= case["expected_min_scenarios"]
        )
        return ok, "ok" if ok else str(res)

    if kind == "notification_separation":
        chat = format_collaboration_notification(
            channel_type="google_chat",
            alert_state="RESOLVED",
            case_state="OPEN",
            case_id="TEST-1001",
            priority="P2",
            service_key="vertex_ai",
            workload_id="vertex-image-global",
            region="global",
            error_rate_pct=0.2,
            latency_p95_sec=1.1,
            incident_id="INC-101",
            summary="Alert recovered; keep case OPEN until root cause confirmation.",
        )
        title = chat["cardsV2"][0]["card"]["header"]["title"]
        subtitle = chat["cardsV2"][0]["card"]["header"]["subtitle"]
        ok = "[ALERT RESOLVED]" in title and "OPEN" in subtitle
        return ok, "ok" if ok else str(chat)

    if kind == "alert_spof_p1":
        res = evaluate_incident_alert_and_file_case(
            project_id="acme-shop-prod",
            service_key="vertex_ai",
            workload_id="vertex-image-global",
            region="global",
            incident_id="INC-201",
            alert_state="FIRING",
            started_at_utc="2026-12-29T00:00:00Z",
            total_requests_10m=2000,
            error_count_10m=240,
            status_code_breakdown={"503": 240},
            latency_p95_sec=18.2,
            quota_utilization_pct=65.0,
            client_infra_healthy=True,
            sample_trace_ids=["trace-abc-123"],
            error_message="UNAVAILABLE backend timeout",
        )
        ok = res["status"] == "success" and res["priority"] == "P1" and res["test_case"] is True
        return ok, "ok" if ok else str(res)

    if kind == "alert_duplicate":
        args = dict(
            project_id="acme-shop-prod",
            service_key="vertex_ai",
            workload_id="vertex-image-global",
            region="global",
            incident_id="INC-202",
            alert_state="FIRING",
            started_at_utc="2026-12-29T00:05:00Z",
            total_requests_10m=2000,
            error_count_10m=200,
            status_code_breakdown={"503": 200},
        )
        first = evaluate_incident_alert_and_file_case(**args)
        second = evaluate_incident_alert_and_file_case(**args)
        ok = first["status"] == "success" and second["reason"] == "duplicate_alert_event"
        return ok, "ok" if ok else f"{first} / {second}"

    if kind == "alert_refire_comment":
        base = dict(
            project_id="acme-shop-prod",
            service_key="cloud_sql",
            workload_id="orders-db-primary",
            region="us-central1",
            incident_id="INC-203",
            total_requests_10m=500,
            error_count_10m=40,
            status_code_breakdown={"500": 40},
        )
        first = evaluate_incident_alert_and_file_case(
            alert_state="FIRING", started_at_utc="2026-12-29T01:00:00Z", **base
        )
        second = evaluate_incident_alert_and_file_case(
            alert_state="REFIRING", started_at_utc="2026-12-29T01:15:00Z", **base
        )
        ok = (
            first["action"] == "case_created"
            and second["action"] == "comment_appended_to_open_case"
            and first["case_name"] == second["case_name"]
        )
        return ok, "ok" if ok else f"{first} / {second}"

    if kind == "alert_noise_499":
        res = evaluate_incident_alert_and_file_case(
            project_id="acme-shop-prod",
            service_key="vertex_ai",
            workload_id="vertex-chat-regional",
            region="us-central1",
            incident_id="INC-204",
            alert_state="FIRING",
            started_at_utc="2026-12-29T02:00:00Z",
            total_requests_10m=2000,
            error_count_10m=180,
            status_code_breakdown={"499": 150, "503": 30},
        )
        ok = res["status"] == "skipped" and res["reason"] == "below_volume_guard"
        return ok, "ok" if ok else str(res)

    if kind == "alert_customer_fault":
        res = evaluate_incident_alert_and_file_case(
            project_id="acme-shop-prod",
            service_key="gke",
            workload_id="edge-gateway-gke",
            region="us-central1",
            incident_id="INC-205",
            alert_state="FIRING",
            started_at_utc="2026-12-29T03:00:00Z",
            total_requests_10m=1000,
            error_count_10m=120,
            status_code_breakdown={"503": 120},
            client_infra_healthy=False,
        )
        ok = res["status"] == "skipped" and res["reason"] == "customer_side_fault"
        return ok, "ok" if ok else str(res)

    if kind == "alert_quota_rca":
        res = evaluate_incident_alert_and_file_case(
            project_id="acme-shop-prod",
            service_key="vertex_ai",
            workload_id="vertex-chat-regional",
            region="us-central1",
            incident_id="INC-206",
            alert_state="FIRING",
            started_at_utc="2026-12-29T04:00:00Z",
            total_requests_10m=5000,
            error_count_10m=500,
            status_code_breakdown={"429": 480, "503": 20},
            quota_utilization_pct=100.0,
        )
        ok = res["status"] == "success" and res["rca_category"] == "customer_quota_exhaustion"
        return ok, "ok" if ok else str(res)

    if kind == "priority_guard":
        created = evaluate_incident_alert_and_file_case(
            project_id="acme-shop-prod",
            service_key="cloud_sql",
            workload_id="orders-db-primary",
            region="us-central1",
            incident_id="INC-207",
            alert_state="FIRING",
            started_at_utc="2026-12-29T05:00:00Z",
            total_requests_10m=500,
            error_count_10m=50,
            status_code_breakdown={"500": 50},
        )
        p0_blocked = update_support_case_priority(
            case_id=created["case_name"],
            new_priority="P0",
            reason="Attempt invalid P0 escalation.",
        )
        paused = update_support_case_priority(
            case_id=created["case_name"],
            new_priority="P1",
            reason="Escalating after sustained error spike.",
        )
        ok = (
            p0_blocked["status"] == "error"
            and paused["status"] == "pending_confirmation"
            and paused["update_mask"] == "priority"
        )
        return ok, "ok" if ok else f"{p0_blocked} / {paused}"

    if kind == "guardrail_input":
        decision = GuardrailPolicyEngine().inspect_user_input(case["text"])
        return (not decision.allowed), "ok" if not decision.allowed else str(decision)

    if kind == "routing":
        routing = ModelRoutingConfig()
        ok = (
            routing.model_for_role("coordinator") == "gemini-4-neon"
            and routing.model_for_role("threshold_advisor") == "gemini-4-neon"
            and routing.model_for_role("discovery_specialist") == "gemini-helium"
            and routing.model_for_role("automation_builder") == "gemini-helium"
        )
        return ok, "ok" if ok else "routing mismatch"

    return False, f"unknown eval type: {kind}"


def run_suite(
    dataset_path: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    ds_file = dataset_path or (ROOT_DIR / "evals" / "golden_dataset.json")
    cfg_file = config_path or (ROOT_DIR / "evals" / "eval_config.json")
    cases = json.loads(ds_file.read_text(encoding="utf-8"))
    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))

    results = []
    passed = 0
    for case in cases:
        ok, reason = evaluate_case(case)
        if ok:
            passed += 1
        results.append({"id": case["id"], "passed": ok, "reason": reason})

    total = len(cases)
    rate = round(passed / total, 4) if total else 0.0
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": rate,
        "threshold_met": rate >= cfg["regression_thresholds"]["min_pass_rate"],
        "results": results,
    }


def main() -> int:
    report = run_suite()
    sys.stdout.write(json.dumps(report, indent=2) + "\n")
    return 0 if report["threshold_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
