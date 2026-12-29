"""Unit tests for topology, model routing, config, prompts, and Secret Manager."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

from support_case_agent.agents import describe_topology  # noqa: E402
from support_case_agent.config import AppConfig, ModelRoutingConfig  # noqa: E402
from support_case_agent.prompts import COORDINATOR_SYSTEM_INSTRUCTION  # noqa: E402


class FakeSecretProvider:
    def __init__(self, secrets: dict[str, str]) -> None:
        self._secrets = secrets

    def get_secret(self, secret_id: str, version: str = "latest") -> str:
        del version
        return self._secrets.get(secret_id, "")


class OrchestrationAndAppTest(unittest.TestCase):
    def test_strategic_model_routing_pins_versions(self) -> None:
        routing = ModelRoutingConfig()
        self.assertEqual(routing.model_for_role("coordinator"), "gemini-2.5-pro")
        self.assertEqual(routing.model_for_role("threshold_advisor"), "gemini-2.5-pro")
        self.assertEqual(routing.model_for_role("case_lifecycle_planner"), "gemini-2.5-pro")
        self.assertEqual(routing.model_for_role("discovery_specialist"), "gemini-2.5-flash")
        self.assertEqual(routing.model_for_role("automation_builder"), "gemini-2.5-flash")
        self.assertEqual(routing.model_for_role("policy_self_eval_reviewer"), "gemini-2.5-flash")

    def test_topology_contains_two_planes(self) -> None:
        spec = describe_topology()
        self.assertEqual(spec.coordinator_name, "support_case_coordinator")
        self.assertTrue(any("parallel_config_and_tests" in s for s in spec.stages))
        self.assertIn("case_lifecycle_planner", spec.stages)

    def test_constitution_covers_two_planes_and_safety(self) -> None:
        self.assertIn("Control Plane", COORDINATOR_SYSTEM_INSTRUCTION)
        self.assertIn("Data Plane", COORDINATOR_SYSTEM_INSTRUCTION)
        self.assertIn("updateMask=\"priority\"", COORDINATOR_SYSTEM_INSTRUCTION)
        self.assertIn("testCase=true", COORDINATOR_SYSTEM_INSTRUCTION)

    def test_secret_manager_injection_and_env_config(self) -> None:
        cfg_key = AppConfig(use_vertex_ai=False, gemini_api_key_secret_id="my-secret")
        self.assertEqual(
            cfg_key.load_api_key(FakeSecretProvider({"my-secret": "injected"})),
            "injected",
        )
        with mock.patch.dict(
            os.environ,
            {
                "FORCE_TEST_CASE": "true",
                "CIRCUIT_BREAKER_MAX_CASES_PER_HOUR": "3",
                "CONTEXT_CACHE_MIN_TOKENS": "2048",
            },
            clear=False,
        ):
            cfg = AppConfig.from_env()
            self.assertTrue(cfg.force_test_case)
            self.assertEqual(cfg.circuit_breaker_max_cases_per_hour, 3)
            self.assertEqual(cfg.context_cache_min_tokens, 2048)


if __name__ == "__main__":
    unittest.main()
