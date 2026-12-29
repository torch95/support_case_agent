# CloudCase Autopilot Architecture

**CloudCase Autopilot** is a **100% synthetic** multi-service Google Cloud Support Case
Automation & Onboarding Agent built with [Google ADK for Python](https://google.github.io/adk-docs/).
It separates **Control Plane onboarding (Stages 1–7)** from **Data Plane incident lifecycle
execution**, using declarative JSON service packs so new GCP services can be onboarded without
changing core orchestration logic.

## Two-Plane Architecture

```mermaid
flowchart TD
    subgraph CP["Control Plane: Onboarding Pipeline (SequentialAgent)"]
        S1["discovery_specialist (Flash)<br/>Stage 1-2: Service Usage + CAI + Traffic<br/>Idle API filter + SPOF ranking"]
        S2["threshold_advisor (Pro)<br/>Stage 3-4: Thresholds + Volume Guard + Backtest<br/>Telemetry Gap Audit + Cost Guardrails"]
        P["parallel_config_and_tests (ParallelAgent)"]
        A["automation_builder (Flash)<br/>Stage 5-7: Config-as-Code + 4-Layer Tests<br/>Google Chat Card v2 & Slack Block Kit"]
        E["policy_self_eval_reviewer (Flash)<br/>PII Safety + testCase Enforcement + State Clarity"]
        S1 --> S2 --> P
        P --> A
        P --> E
    end

    subgraph DP["Data Plane: case_lifecycle_planner (Pro)"]
        AL["Monitoring Alert (Pub/Sub ack=600s + DLQ)"] --> ID["Idempotency Lock + Circuit Breaker"]
        ID --> VG["Exclude Client Errors (499) + Volume Guard"]
        VG --> RCA["3-Way RCA Classifier<br/>GCP vs Quota vs Customer Fault"]
        RCA --> DD["OPEN Case Deduplication<br/>Single-Thread Comments"]
        DD --> CS["Cloud Support API v2<br/>testCase=true / updateMask=priority"]
        CS --> CT["Cloud Tasks Delayed Re-check<br/>P2->P1 Escalation / P1->P2 Downgrade"]
    end

    A -. generates rules .-> AL
    A -. chat/slack threadKey .-> CS
```

## Key Reliability & Security Guardrails
- **Strict Read-Only Discovery**: Stage 1 uses viewer roles only (`cloudasset.viewer`, `monitoring.viewer`, `serviceusage.serviceUsageViewer`).
- **Noise & Ticket-Storm Prevention**: Minimum 10-minute volume guard, client-side error exclusion (`499`), atomic idempotency locking, and hourly per-project circuit breaker.
- **State Separation**: Alert states (`FIRING`, `REFIRING`, `RESOLVED`) are always rendered separately from Support Case states (`OPEN`, `CLOSED`).
- **Safe Mutations**: `update_support_case_priority` requires HITL confirmation, blocks `P0`, enforces `updateMask="priority"`, and refuses updates on `CLOSED` cases.
- **Blast-Radius Isolation**: Automated infrastructure failover is intentionally decoupled from the Support Case Agent.
- **PII & Secret Hygiene**: Active `PiiRedactor` (Cloud DLP adapter + regex safety net) scrubs logs, memory, tickets, and notifications; zero secrets are hardcoded.
