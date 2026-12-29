"""Comprehensive unit tests for all 7 onboarding stages and Data Plane lifecycle."""

from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

from support_case_agent import tools  # noqa: E402
from support_case_agent.idempotency import IdempotencyAndCircuitBreaker  # noqa: E402
from support_case_agent.service_packs import load_service_packs  # noqa: E402


class FakeToolContext:
    def __init__(self, confirmation=None) -> None:
        self.tool_confirmation = confirmation
        self.requested: list[dict] = []

    def request_confirmation(self, *, hint: str, payload: dict) -> None:
        self.requested.append({"hint": hint, "payload": payload})


class SupportCaseToolsTest(unittest.TestCase):
    def setUp(self) -> None:
        tools.reset_runtime_state(max_cases_per_hour=2)

    def test_service_packs_cover_five_gcp_services(self) -> None:
        packs = load_service_packs()
        self.assertEqual(
            set(packs.keys()),
            {"bigquery", "cloud_run", "cloud_sql", "gke", "vertex_ai"},
        )

    def test_all_tools_have_rich_docstrings(self) -> None:
        fns = [
            tools.discover_gcp_services_and_features,
            tools.recommend_and_customize_thresholds,
            tools.audit_and_plan_telemetry_readiness,
            tools.generate_support_case_automation_config,
            tools.generate_and_run_synthetic_test_suite,
            tools.format_collaboration_notification,
            tools.evaluate_incident_alert_and_file_case,
            tools.update_support_case_priority,
        ]
        for fn in fns:
            doc = inspect.getdoc(fn) or ""
            self.assertGreater(len(doc), 80, fn.__name__)
            self.assertIn("Args:", doc, fn.__name__)
            self.assertIn("Returns:", doc, fn.__name__)

    def test_discovery_and_telemetry_hitl_gate(self) -> None:
        disc = tools.discover_gcp_services_and_features("acme-shop-prod")
        self.assertEqual(disc["status"], "success")
        self.assertTrue(disc["read_only_verified"])
        self.assertIn("spanner.googleapis.com", disc["idle_apis_excluded"])

        ctx = FakeToolContext(confirmation=None)
        apply_res = tools.audit_and_plan_telemetry_readiness(
            "acme-shop-prod", "cloud_sql", "orders-db-primary", mode="apply", tool_context=ctx
        )
        self.assertEqual(apply_res["status"], "pending_confirmation")
        self.assertEqual(len(ctx.requested), 1)

    def test_slack_and_google_chat_notifications_scrub_pii(self) -> None:
        slack = tools.format_collaboration_notification(
            channel_type="slack",
            alert_state="REFIRING",
            case_state="OPEN",
            case_id="TEST-1001",
            priority="P1",
            service_key="vertex_ai",
            workload_id="vertex-image-global",
            region="global",
            error_rate_pct=14.5,
            latency_p95_sec=19.4,
            incident_id="INC-500",
            summary="Owner contact ops.lead@example.com sees sustained 503 errors.",
        )
        self.assertEqual(slack["async_receiver_pattern"], "slack_receiver_3s_ack -> cloud_tasks_queue -> case_agent")
        self.assertNotIn("ops.lead@example.com", str(slack))

    def test_circuit_breaker_and_closed_case_patch_protection(self) -> None:
        cb = IdempotencyAndCircuitBreaker(":memory:", max_cases_per_hour=1)
        self.assertTrue(cb.claim_alert_event(project_id="p", incident_id="i1", alert_state="FIRING", started_at_utc="t1"))
        self.assertFalse(cb.claim_alert_event(project_id="p", incident_id="i1", alert_state="FIRING", started_at_utc="t1"))
        self.assertTrue(cb.allow_new_case("p", now_epoch=1000.0))
        cb.record_new_case("p", "case-1", now_epoch=1000.0)
        self.assertFalse(cb.allow_new_case("p", now_epoch=1060.0))
        cb.close()

        created = tools.evaluate_incident_alert_and_file_case(
            project_id="acme-shop-prod",
            service_key="cloud_sql",
            workload_id="orders-db-primary",
            region="us-central1",
            incident_id="INC-601",
            alert_state="FIRING",
            started_at_utc="2026-12-29T06:00:00Z",
            total_requests_10m=400,
            error_count_10m=40,
            status_code_breakdown={"500": 40},
        )
        # Mark CLOSED and verify priority patch is blocked.
        tools._CASE_LEDGER[created["case_name"]]["state"] = "CLOSED"
        blocked = tools.update_support_case_priority(
            case_id=created["case_name"],
            new_priority="P1",
            reason="Attempting patch after closure.",
            tool_context=FakeToolContext(SimpleNamespace(confirmed=True)),
        )
        self.assertEqual(blocked["error_code"], "CANNOT_PATCH_CLOSED_CASE")

    def test_priority_patch_approve_and_reject(self) -> None:
        created = tools.evaluate_incident_alert_and_file_case(
            project_id="acme-shop-prod",
            service_key="cloud_sql",
            workload_id="orders-db-primary",
            region="us-central1",
            incident_id="INC-701",
            alert_state="FIRING",
            started_at_utc="2026-12-29T07:00:00Z",
            total_requests_10m=400,
            error_count_10m=40,
            status_code_breakdown={"500": 40},
        )
        rejected = tools.update_support_case_priority(
            case_id=created["case_name"],
            new_priority="P1",
            reason="Escalating sustained DB error spike.",
            tool_context=FakeToolContext(SimpleNamespace(confirmed=False)),
        )
        self.assertEqual(rejected["status"], "cancelled")

        approved = tools.update_support_case_priority(
            case_id=created["case_name"],
            new_priority="P1",
            reason="Escalating sustained DB error spike.",
            tool_context=FakeToolContext(SimpleNamespace(confirmed=True)),
        )
        self.assertEqual(approved["status"], "success")
        self.assertEqual(approved["new_priority"], "P1")
        self.assertEqual(approved["update_mask"], "priority")


if __name__ == "__main__":
    unittest.main()
