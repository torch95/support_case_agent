# CloudCase Autopilot — Multi-Service GCP Support Case Automation Agent

**CloudCase Autopilot** is a **100% synthetic** multi-agent system built with **Google Agent Development Kit (ADK) for Python** that automates both **onboarding any GCP service** into proactive Cloud Support API v2 case automation (Stages 1–7) and **operating the runtime incident lifecycle** safely with idempotency, 3-way RCA, deduplication, and Human-in-the-Loop (HITL) approvals.

> **Synthetic Data Notice:** All project IDs (`acme-shop-prod`), workloads, metrics, classification placeholders, and test case IDs (`TEST-*`) in this repository are strictly fictional mock data for learning and demonstration.

## What It Automates (Stages 1–7 + Runtime Lifecycle)

1. **Service & Feature Discovery** (`discover_gcp_services_and_features`): Read-only inventory cross-checking Service Usage, Cloud Asset Inventory, and 30-day traffic to exclude idle APIs and flag SPOF topologies.
2. **Target Selection (HITL)**: Ranks workloads by risk tier and SPOF exposure so humans choose exact monitored targets.
3. **Threshold Recommendation & Customization** (`recommend_and_customize_thresholds`): Combines declarative `service_packs/*.json` (`vertex_ai`, `cloud_sql`, `gke`, `cloud_run`, `bigquery`) with minimum volume guards, excluded client codes (for example HTTP `499`), custom overrides, and a 30-day backtest alert estimate.
4. **Telemetry Readiness Audit** (`audit_and_plan_telemetry_readiness`): Identifies missing logs/metrics/traces with **log-ingestion cost guardrails** (defaults to safe `guide` mode; `apply` mode requires HITL confirmation).
5. **Config-as-Code Generation** (`generate_support_case_automation_config`): Outputs validated `case_rule` JSON, Pub/Sub (`ackDeadline=600s` + DLQ), and Cloud Tasks delayed re-check contracts.
6. **Synthetic Test Suite Generation** (`generate_and_run_synthetic_test_suite`): Generates 6+ test scenarios covering firing, duplicate Pub/Sub retries, low-volume noise, `499` exclusion, quota exhaustion, and `CLOSED` case patch blocking (`testCase=true` enforced).
7. **Collaboration Integrations** (`format_collaboration_notification`): Renders **Google Chat Card v2** (`threadKey` single-thread) and **Slack Block Kit** (`3s ack -> Cloud Tasks -> Agent` async receiver pattern) clearly separating **Alert state** (`FIRING` / `REFIRING` / `RESOLVED`) from **Support Case state** (`OPEN` / `CLOSED`).
8. **Data Plane Case Lifecycle** (`evaluate_incident_alert_and_file_case`, `update_support_case_priority`): Atomic idempotency locking, hourly circuit breaker, 3-way RCA (`gcp_service_incident` vs `customer_quota_exhaustion` vs `customer_app_or_network_error`), single-thread `OPEN` case comment merging, structured Diagnostic Package, and HITL-gated `updateMask=priority` updates blocking `P0` and `CLOSED` cases.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the Mermaid two-plane diagram.

## AgentOps Rubric Coverage Matrix

| Category | Requirement | Implementation |
| --- | --- | --- |
| **Tool & Interface Design** | Comprehensive Docstrings | 8 tools in `src/support_case_agent/tools.py` |
| | Descriptive Naming | `discover_gcp_services_and_features`, `recommend_and_customize_thresholds`, `evaluate_incident_alert_and_file_case`, `update_support_case_priority`, etc. |
| | Explicit JSON Schemas | Strict Pydantic v2 models (`extra="forbid"`) in `src/support_case_agent/schemas.py` |
| | Guided Error Handling | `GuidedErrorResponse` with `recovery_instructions` & `suggested_alternatives` |
| **Context & Memory** | Robust System Instructions | Constitution prompts in `src/support_case_agent/prompts.py` |
| | History Compaction | `EventsCompactionConfig` + `ContextCacheConfig` in `src/support_case_agent/app_factory.py` |
| | Persistent Session State | ADK `DatabaseSessionService` + SQLite `PersistentMemoryStore` + `IdempotencyAndCircuitBreaker` |
| | Async Memory Operations | `AsyncMemoryConsolidationWorker` (`asyncio.Queue` + `asyncio.to_thread`) |
| **Orchestration & Logic** | Multi-Agent Patterns | Coordinator + `SequentialAgent` + `ParallelAgent` in `src/support_case_agent/agents.py` |
| | Strategic Model Routing | Pinned `gemini-2.5-flash` (discovery, config, self-eval) vs `gemini-2.5-pro` (coordinator, thresholds, lifecycle) |
| | Guardrails & Policy Plugins | `GuardrailPolicyPlugin` (injection, `P0` block, `testCase` bypass block, PII scrub) + `policy_self_eval_reviewer` |
| | Human-in-the-Loop Hooks | `require_confirmation=True` + `tool_context.request_confirmation(...)` on telemetry `apply` and priority patches |
| **Observability & Tracing** | Structured JSON Logging | `JsonLogFormatter` & `StructuredLogger` in `src/support_case_agent/observability.py` |
| | Intent vs. Outcome Capture | `IntentOutcomeTracker` & `ObservabilityAuditPlugin` paired audit events |
| | Distributed Tracing | OpenTelemetry `TracingManager` with optional OTLP export |
| | PII Redaction | `PiiRedactor` (Cloud DLP adapter + regex safety net) |
| **Infrastructure & CI/CD** | Automated Evaluation Suites | 18-scenario `evals/golden_dataset.json` + `evals/run_evals.py` |
| | Infrastructure as Code | `terraform/` (Cloud Run v2, Pub/Sub + DLQ, Cloud Tasks, Secret Manager, least-privilege IAM) + `.github/workflows/ci.yml` |
| | Secure Secret Management | `SecretManagerProvider` in `src/support_case_agent/config.py`, zero hardcoded keys |

## Quickstart

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env

# Inspect agent topology and registered GCP service packs (no LLM call)
python3 main.py --describe

# Preview synthetic onboarding discovery + threshold recommendation
python3 main.py --demo-onboarding

# Run unit tests and 18-scenario golden evaluation gate
python3 -m unittest discover -s tests -v
python3 evals/run_evals.py

# Launch interactive ADK web UI
adk web .
```

## Extending to New GCP Services

Add a new declarative JSON file under `service_packs/<service_key>.json` defining `primary_metrics`, `volume_guard`, `exclude_codes`, `required_telemetry`, `cost_guardrails`, and `diagnostic_fields`. No core orchestration code changes are required.

## License

Apache 2.0
