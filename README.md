# CloudCase Autopilot — Multi-Service GCP Support Case Automation Agent

**[English](#english) | [한국어](#한국어)**

---

## English

**CloudCase Autopilot** is a **100% synthetic** multi-agent system built with **Google Agent Development Kit (ADK) for Python** that automates both **onboarding any GCP service** into proactive Cloud Support API v2 case automation (Stages 1–7) and **operating the runtime incident lifecycle** safely with idempotency, 3-way RCA, deduplication, and Human-in-the-Loop (HITL) approvals.

> **Synthetic Data Notice:** All project IDs (`acme-shop-prod`), workloads, metrics, classification placeholders, and test case IDs (`TEST-*`) in this repository are strictly fictional mock data for learning and demonstration.

### What It Automates (Stages 1–7 + Runtime Lifecycle)

1. **Service & Feature Discovery** (`discover_gcp_services_and_features`): Read-only inventory cross-checking Service Usage, Cloud Asset Inventory, and 30-day traffic to exclude idle APIs and flag SPOF topologies.
2. **Target Selection (HITL)**: Ranks workloads by risk tier and SPOF exposure so humans confirm exact monitored targets.
3. **Threshold Recommendation & Customization** (`recommend_and_customize_thresholds`): Combines declarative `service_packs/*.json` (`vertex_ai`, `cloud_sql`, `gke`, `cloud_run`, `bigquery`) with minimum volume guards, excluded client codes (for example HTTP `499`), custom overrides, and a 30-day backtest alert estimate.
4. **Telemetry Readiness Audit** (`audit_and_plan_telemetry_readiness`): Identifies missing logs, metrics, and traces with **log-ingestion cost guardrails** (defaults to safe `guide` mode; `apply` mode requires HITL confirmation).
5. **Config-as-Code Generation** (`generate_support_case_automation_config`): Outputs validated `case_rule` JSON, Pub/Sub (`ackDeadline=600s` + DLQ), and Cloud Tasks delayed re-check contracts.
6. **Synthetic Test Suite Generation** (`generate_and_run_synthetic_test_suite`): Generates 6+ test scenarios covering firing, duplicate Pub/Sub retries, low-volume noise, `499` exclusion, quota exhaustion, and `CLOSED` case patch blocking (`testCase=true` enforced).
7. **Collaboration Integrations** (`format_collaboration_notification`): Renders **Google Chat Card v2** (`threadKey` single-thread) and **Slack Block Kit** (`3s ack -> Cloud Tasks -> Agent` async receiver pattern) clearly separating **Alert state** (`FIRING` / `REFIRING` / `RESOLVED`) from **Support Case state** (`OPEN` / `CLOSED`).
8. **Data Plane Case Lifecycle** (`evaluate_incident_alert_and_file_case`, `update_support_case_priority`): Atomic idempotency locking, hourly circuit breaker, 3-way RCA (`gcp_service_incident` vs `customer_quota_exhaustion` vs `customer_app_or_network_error`), single-thread `OPEN` case comment merging, structured Diagnostic Package, and HITL-gated `updateMask=priority` updates blocking `P0` and `CLOSED` cases.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the Mermaid two-plane diagram.

### AgentOps Rubric Coverage Matrix

| Category | Requirement | Implementation |
| --- | --- | --- |
| **Tool & Interface Design** | Comprehensive Docstrings | 8 tools in [`src/support_case_agent/tools.py`](src/support_case_agent/tools.py) |
| | Descriptive Naming | `discover_gcp_services_and_features`, `recommend_and_customize_thresholds`, `evaluate_incident_alert_and_file_case`, `update_support_case_priority`, etc. |
| | Explicit JSON Schemas | Strict Pydantic v2 models (`extra="forbid"`) in [`src/support_case_agent/schemas.py`](src/support_case_agent/schemas.py) |
| | Guided Error Handling | `GuidedErrorResponse` with `recovery_instructions` & `suggested_alternatives` |
| **Context & Memory** | Robust System Instructions | Constitution prompts in [`src/support_case_agent/prompts.py`](src/support_case_agent/prompts.py) |
| | History Compaction | `EventsCompactionConfig` + `ContextCacheConfig` in [`src/support_case_agent/app_factory.py`](src/support_case_agent/app_factory.py) |
| | Persistent Session State | ADK `DatabaseSessionService` + SQLite `PersistentMemoryStore` + `IdempotencyAndCircuitBreaker` |
| | Async Memory Operations | `AsyncMemoryConsolidationWorker` (`asyncio.Queue` + `asyncio.to_thread`) |
| **Orchestration & Logic** | Multi-Agent Patterns | Coordinator + `SequentialAgent` + `ParallelAgent` in [`src/support_case_agent/agents.py`](src/support_case_agent/agents.py) |
| | Strategic Model Routing | Pinned `gemini-2.5-flash` (discovery, config, self-eval) vs `gemini-2.5-pro` (coordinator, thresholds, lifecycle) |
| | Guardrails & Policy Plugins | `GuardrailPolicyPlugin` (injection, `P0` block, `testCase` bypass block, PII scrub) + `policy_self_eval_reviewer` |
| | Human-in-the-Loop Hooks | `require_confirmation=True` + `tool_context.request_confirmation(...)` on telemetry `apply` and priority patches |
| **Observability & Tracing** | Structured JSON Logging | `JsonLogFormatter` & `StructuredLogger` in [`src/support_case_agent/observability.py`](src/support_case_agent/observability.py) |
| | Intent vs. Outcome Capture | `IntentOutcomeTracker` & `ObservabilityAuditPlugin` paired audit events |
| | Distributed Tracing | OpenTelemetry `TracingManager` with optional OTLP export |
| | PII Redaction | `PiiRedactor` (Cloud DLP adapter + regex safety net) |
| **Infrastructure & CI/CD** | Automated Evaluation Suites | 18-scenario [`evals/golden_dataset.json`](evals/golden_dataset.json) + [`evals/run_evals.py`](evals/run_evals.py) |
| | Infrastructure as Code | [`terraform/main.tf`](terraform/main.tf), [`terraform/variables.tf`](terraform/variables.tf), [`terraform/outputs.tf`](terraform/outputs.tf), [`terraform/versions.tf`](terraform/versions.tf), [`terraform/README.md`](terraform/README.md), [`cloudbuild.yaml`](cloudbuild.yaml), [`Dockerfile`](Dockerfile), [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| | Secure Secret Management | `SecretManagerProvider` in [`src/support_case_agent/config.py`](src/support_case_agent/config.py), zero hardcoded keys |

### Quickstart & CLI Usage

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

# Run locally with ADK CLI
adk web .
adk run .
adk eval . evals/golden_dataset.json --config_file_path evals/eval_config.json
```

### Infrastructure as Code (Terraform, Cloud Build & ADK Deploy)

All IaC manifests are checked into this repository:

- [`terraform/versions.tf`](terraform/versions.tf) — Terraform `>= 1.6.0` and `hashicorp/google ~> 6.0` provider configuration.
- [`terraform/variables.tf`](terraform/variables.tf) — `project_id`, `region`, `service_name`, `container_image`, `model_fast`, `model_reasoning`.
- [`terraform/main.tf`](terraform/main.tf) — Provisions enabled GCP APIs, least-privilege runtime Service Account (no JSON keys), Pub/Sub `support-case-alerts` topic with `ack_deadline_seconds = 600` and DLQ, Cloud Tasks queue `support-case-priority-recheck`, Secret Manager secret containers, Artifact Registry Docker repository, and Cloud Run v2 service.
- [`terraform/outputs.tf`](terraform/outputs.tf) — Exports service URI, runtime SA email, Artifact Registry ID, and secret IDs.
- [`terraform/terraform.tfvars.example`](terraform/terraform.tfvars.example) — Safe placeholder variables template.
- [`cloudbuild.yaml`](cloudbuild.yaml) — Runs lint, pytest, golden evals, `terraform validate`, and Docker build.
- [`.github/workflows/ci.yml`](.github/workflows/ci.yml) — GitHub Actions CI for Ruff, pytest, golden eval gate, secret hygiene scan, and `terraform fmt`/`validate`.

```bash
# Provision infrastructure with Terraform
cd terraform
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform fmt -check
terraform validate
terraform plan
terraform apply

# Or deploy directly to Cloud Run with the ADK CLI
adk deploy cloud_run \
  --project="${GOOGLE_CLOUD_PROJECT}" \
  --region="${GOOGLE_CLOUD_LOCATION}" \
  --service_name="gcp-support-case-agent" \
  .
```

> **Note:** Secret values (`support-agent-gemini-api-key` and `support-agent-session-db-url`) are created as empty Secret Manager containers and populated out-of-band via `gcloud secrets versions add` so credentials never enter Terraform state or Git history.

### Extending to New GCP Services

Add a declarative JSON file under `service_packs/<service_key>.json` defining `primary_metrics`, `volume_guard`, `exclude_codes`, `required_telemetry`, `cost_guardrails`, and `diagnostic_fields`. No core orchestration code changes are required.

---

## 한국어

**CloudCase Autopilot**은 **Google Agent Development Kit (ADK) for Python** 기반의 **100% 합성 멀티 서비스 GCP Support Case 자동화 및 온보딩 에이전트**입니다. 고객의 GCP 프로젝트에서 사용하는 서비스를 탐색해 자동 케이스 생성을 온보딩하는 **Control Plane (1–7단계)** 과, 실시간 알림 중복 방지, 3-Way RCA, 단일 스레드 업데이트, HITL 승인 게이트를 담당하는 **Data Plane**을 분리해 설계했습니다.

> **합성 데이터 안내:** 이 저장소의 모든 프로젝트 ID(`acme-shop-prod`), 워크로드, 메트릭, 분류 ID 플레이스홀더, 테스트 케이스 ID(`TEST-*`)는 학습과 데모 목적의 가상 데이터입니다.

### 자동화 범위 (온보딩 1–7단계 및 런타임 수명주기)

1. **서비스 및 기능 탐색** (`discover_gcp_services_and_features`): Service Usage, Cloud Asset Inventory, 최근 30일 트래픽을 읽기 전용으로 교차 확인해 유휴 API를 제외하고 SPOF 토폴로지를 식별합니다.
2. **자동 케이스 대상 선택 (HITL)**: 위험도와 SPOF 여부를 기반으로 우선순위를 제안하고 사람이 최종 대상을 확정합니다.
3. **임계치 추천 및 커스터마이징** (`recommend_and_customize_thresholds`): `service_packs/*.json` (`vertex_ai`, `cloud_sql`, `gke`, `cloud_run`, `bigquery`) 선언형 팩에 최소 트래픽 가드, 클라이언트 오류(`499` 등) 제외, 사용자 지정값, 30일 백테스트 알림 예측을 결합합니다.
4. **로그 및 모니터링 준비 상태 점검** (`audit_and_plan_telemetry_readiness`): 누락된 로그, 지표, 트레이스를 찾고 **수집 비용 가드레일**을 함께 제시합니다. 기본은 안전한 `guide` 모드이며 `apply` 모드는 HITL 승인을 거칩니다.
5. **설정 코드 자동 생성** (`generate_support_case_automation_config`): 검증된 `case_rule` JSON, Pub/Sub(`ackDeadline=600s`, DLQ), Cloud Tasks 지연 재검사 계약을 생성합니다.
6. **합성 테스트 세트 생성** (`generate_and_run_synthetic_test_suite`): 정상 발생, Pub/Sub 중복 재시도, 저트래픽 노이즈, `499` 제외, 쿼터 소진, `CLOSED` 케이스 patch 차단 등 6종 이상의 시나리오를 생성합니다(`testCase=true` 강제).
7. **협업 도구 연동** (`format_collaboration_notification`): **알림 상태** (`FIRING`, `REFIRING`, `RESOLVED`)와 **Support Case 상태** (`OPEN`, `CLOSED`)를 명확히 분리한 Google Chat Card v2(`threadKey` 단일 스레드) 및 Slack Block Kit(`3초 응답 -> Cloud Tasks -> Agent` 비동기 패턴) 페이로드를 만듭니다.
8. **Data Plane 케이스 수명주기** (`evaluate_incident_alert_and_file_case`, `update_support_case_priority`): 원자적 멱등성 락, 시간당 Circuit Breaker, 3-Way RCA(GCP 장애, 쿼터 소진, 고객 오류), 기존 `OPEN` 케이스 단일 스레드 코멘트 병합, Diagnostic Package 자동 구성, `P0` 및 `CLOSED` 케이스를 차단하는 HITL 승인 기반 `updateMask=priority` 업데이트를 수행합니다.

전체 2계층 다이어그램은 [ARCHITECTURE.md](ARCHITECTURE.md)에서 확인할 수 있습니다.

### 빠른 시작

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env

# LLM 호출 없이 에이전트 토폴로지와 서비스 팩 확인
python3 main.py --describe

# 합성 프로젝트 온보딩 미리 보기
python3 main.py --demo-onboarding

# 단위 테스트와 18개 골든 평가셋 실행
python3 -m unittest discover -s tests -v
python3 evals/run_evals.py

# ADK CLI 실행
adk web .
adk run .
adk eval . evals/golden_dataset.json --config_file_path evals/eval_config.json
```

### 인프라 코드(IaC) 및 배포

저장소에 포함된 Terraform, Cloud Build, GitHub Actions 구성은 아래와 같습니다.

- [`terraform/versions.tf`](terraform/versions.tf), [`terraform/variables.tf`](terraform/variables.tf), [`terraform/main.tf`](terraform/main.tf), [`terraform/outputs.tf`](terraform/outputs.tf), [`terraform/terraform.tfvars.example`](terraform/terraform.tfvars.example)
- 상세 리소스 안내: [`terraform/README.md`](terraform/README.md)
- CI/CD 파이프라인: [`cloudbuild.yaml`](cloudbuild.yaml), [`.github/workflows/ci.yml`](.github/workflows/ci.yml), [`Dockerfile`](Dockerfile)

주요 프로비저닝 대상은 최소 권한 런타임 서비스 계정(JSON 키 미사용), Pub/Sub 토픽 및 DLQ(`ack_deadline_seconds = 600`), Cloud Tasks 지연 재검사 큐(`support-case-priority-recheck`), Secret Manager 컨테이너, Artifact Registry, Cloud Run v2 서비스입니다.

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform fmt -check
terraform validate
terraform plan
terraform apply
```

ADK CLI로 Cloud Run에 바로 배포할 때는 아래 명령을 사용합니다.

```bash
adk deploy cloud_run \
  --project="${GOOGLE_CLOUD_PROJECT}" \
  --region="${GOOGLE_CLOUD_LOCATION}" \
  --service_name="gcp-support-case-agent" \
  .
```

### 신규 GCP 서비스 확장 방법

`service_packs/<service_key>.json` 파일을 추가해 `primary_metrics`, `volume_guard`, `exclude_codes`, `required_telemetry`, `cost_guardrails`, `diagnostic_fields`를 정의하면 핵심 오케스트레이션 코드를 수정하지 않고도 확장할 수 있습니다.

---

## License

Apache 2.0
