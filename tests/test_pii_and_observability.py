"""Unit tests for PII redaction, structured JSON logging, intent/outcome, and tracing."""

from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

from support_case_agent.observability import (  # noqa: E402
    IntentOutcomeTracker,
    StructuredLogger,
    TracingManager,
)
from support_case_agent.pii_redaction import PiiRedactor  # noqa: E402


class PiiAndObservabilityTest(unittest.TestCase):
    def test_pii_redactor_scrubs_text_and_nested_secrets(self) -> None:
        redactor = PiiRedactor()
        fake_key = "AIza" + "X" * 30
        sample = f"Email ops@example.com phone 415-555-0199 SSN 999-00-1234 key {fake_key}"
        res = redactor.redact_text(sample)
        self.assertTrue(res.had_pii)
        self.assertNotIn("ops@example.com", res.text)
        self.assertNotIn("415-555-0199", res.text)
        self.assertNotIn("999-00-1234", res.text)
        self.assertNotIn(fake_key, res.text)

    def test_structured_logger_emits_valid_redacted_json(self) -> None:
        buf = io.StringIO()
        logger = StructuredLogger(name="test_json_logger", stream=buf)
        logger.log_event("case_created", subscriber="oncall@example.com", priority="P2")
        record = json.loads(buf.getvalue().strip())
        self.assertEqual(record["event"], "case_created")
        self.assertEqual(record["subscriber"], "[REDACTED_EMAIL]")

    def test_intent_outcome_tracker_pairs_records(self) -> None:
        buf = io.StringIO()
        logger = StructuredLogger(name="test_audit_logger", stream=buf)
        tracker = IntentOutcomeTracker(logger=logger)
        cid = tracker.record_intent(
            component="tool:update_support_case_priority",
            action="update_support_case_priority",
            arguments={"case_id": "projects/acme/cases/TEST-1", "api_key": "hide-me"},
        )
        record = tracker.record_outcome(cid, status="success", result={"priority": "P1"})
        self.assertEqual(record.intent["arguments"]["api_key"], "[REDACTED_SECRET]")
        self.assertEqual(record.status, "success")

    def test_tracing_manager_safe_without_otlp(self) -> None:
        tracer = TracingManager(service_name="test-support-agent")
        with tracer.start_span("case.lifecycle", {"user_email": "a@example.com"}) as span:
            self.assertIsNotNone(span)


if __name__ == "__main__":
    unittest.main()
