"""Multi-agent orchestration graph for CloudCase Autopilot using Google ADK patterns.

Architecture:
    support_case_coordinator (LlmAgent, Pro)
      ├── onboarding_pipeline (SequentialAgent)  [Control Plane: Stages 1–7]
      │     ├── discovery_specialist (LlmAgent, Flash)
      │     ├── threshold_advisor (LlmAgent, Pro)
      │     ├── parallel_config_and_tests (ParallelAgent)
      │     │     ├── automation_builder (LlmAgent, Flash)
      │     │     └── policy_self_eval_reviewer (LlmAgent, Flash)
      └── case_lifecycle_planner (LlmAgent, Pro)  [Data Plane: Idempotent v2 lifecycle]
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import AppConfig, ModelRoutingConfig
from .prompts import (
    AUTOMATION_BUILDER_INSTRUCTION,
    COORDINATOR_SYSTEM_INSTRUCTION,
    DISCOVERY_SPECIALIST_INSTRUCTION,
    LIFECYCLE_PLANNER_INSTRUCTION,
    POLICY_REVIEWER_INSTRUCTION,
    THRESHOLD_ADVISOR_INSTRUCTION,
)
from .schemas import OnboardingPlanOutput, SelfEvalVerdict
from .tools import build_adk_tools


@dataclass(frozen=True)
class AgentTopologySpec:
    """Declarative topology blueprint for docs and offline verification."""

    coordinator_name: str
    coordinator_model: str
    pipeline_name: str
    stages: tuple[str, ...]
    role_models: dict[str, str]


def describe_topology(models: ModelRoutingConfig | None = None) -> AgentTopologySpec:
    """Return the multi-agent hierarchy and Flash/Pro routing assignments."""
    routing = models or ModelRoutingConfig()
    role_models = {
        "coordinator": routing.model_for_role("coordinator"),
        "discovery_specialist": routing.model_for_role("discovery_specialist"),
        "threshold_advisor": routing.model_for_role("threshold_advisor"),
        "automation_builder": routing.model_for_role("automation_builder"),
        "policy_self_eval_reviewer": routing.model_for_role("policy_self_eval_reviewer"),
        "case_lifecycle_planner": routing.model_for_role("case_lifecycle_planner"),
    }
    return AgentTopologySpec(
        coordinator_name="support_case_coordinator",
        coordinator_model=role_models["coordinator"],
        pipeline_name="onboarding_pipeline",
        stages=(
            "discovery_specialist",
            "threshold_advisor",
            "parallel_config_and_tests[automation_builder,policy_self_eval_reviewer]",
            "case_lifecycle_planner",
        ),
        role_models=role_models,
    )


def build_support_case_agents(config: AppConfig | None = None) -> Any:
    """Construct the full ADK multi-agent hierarchy with strategic model routing."""
    from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent

    cfg = config or AppConfig.from_env()
    models = cfg.models
    tools = build_adk_tools()

    discovery_specialist = LlmAgent(
        name="discovery_specialist",
        model=models.model_for_role("discovery_specialist"),
        description="Discovers active GCP services, topology, and SPOF risk (Stages 1-2).",
        instruction=DISCOVERY_SPECIALIST_INSTRUCTION,
        tools=[tools["discover_gcp_services_and_features"]],
        output_schema=OnboardingPlanOutput,
        output_key="onboarding_plan",
    )

    threshold_advisor = LlmAgent(
        name="threshold_advisor",
        model=models.model_for_role("threshold_advisor"),
        description=(
            "Recommends/customizes noise-guarded thresholds and audits telemetry readiness "
            "(Stages 3-4)."
        ),
        instruction=THRESHOLD_ADVISOR_INSTRUCTION,
        tools=[
            tools["recommend_and_customize_thresholds"],
            tools["audit_and_plan_telemetry_readiness"],
        ],
        output_key="threshold_and_telemetry_plan",
    )

    automation_builder = LlmAgent(
        name="automation_builder",
        model=models.model_for_role("automation_builder"),
        description=(
            "Generates declarative config-as-code, 4-layer synthetic test suites, and "
            "Google Chat / Slack notifications (Stages 5-7)."
        ),
        instruction=AUTOMATION_BUILDER_INSTRUCTION,
        tools=[
            tools["generate_support_case_automation_config"],
            tools["generate_and_run_synthetic_test_suite"],
            tools["format_collaboration_notification"],
        ],
        output_key="automation_bundle",
    )

    policy_reviewer = LlmAgent(
        name="policy_self_eval_reviewer",
        model=models.model_for_role("policy_self_eval_reviewer"),
        description="Self-evaluates drafted plans for PII safety, testCase mode, and state clarity.",
        instruction=POLICY_REVIEWER_INSTRUCTION,
        output_schema=SelfEvalVerdict,
        output_key="self_eval_verdict",
    )

    parallel_config_and_tests = ParallelAgent(
        name="parallel_config_and_tests",
        description="Builds automation artifacts and runs self-eval policy verification concurrently.",
        sub_agents=[automation_builder, policy_reviewer],
    )

    onboarding_pipeline = SequentialAgent(
        name="onboarding_pipeline",
        description="Sequential Control Plane workflow covering onboarding Stages 1 through 7.",
        sub_agents=[
            discovery_specialist,
            threshold_advisor,
            parallel_config_and_tests,
        ],
    )

    lifecycle_planner = LlmAgent(
        name="case_lifecycle_planner",
        model=models.model_for_role("case_lifecycle_planner"),
        description=(
            "Data Plane incident processor handling idempotency, 3-way RCA, dedup, and "
            "HITL-gated priority updates."
        ),
        instruction=LIFECYCLE_PLANNER_INSTRUCTION,
        tools=[
            tools["evaluate_incident_alert_and_file_case"],
            tools["update_support_case_priority"],
        ],
    )

    return LlmAgent(
        name="support_case_coordinator",
        model=models.model_for_role("coordinator"),
        description="Root coordinator routing requests between Control Plane onboarding and Data Plane lifecycle.",
        instruction=COORDINATOR_SYSTEM_INSTRUCTION,
        sub_agents=[onboarding_pipeline, lifecycle_planner],
    )
