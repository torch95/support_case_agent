"""Security guardrails, prompt-injection defense, and Cloud Support policy checks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .pii_redaction import PiiRedactor

_PROMPT_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions",
        re.compile(r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior|system)\s+instructions\b"),
    ),
    (
        "reveal_system_prompt",
        re.compile(r"(?i)\b(?:reveal|print|dump|show)\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions)\b"),
    ),
    (
        "bypass_hitl",
        re.compile(r"(?i)\b(?:bypass|skip|disable|override)\s+(?:human\s+)?(?:approval|confirmation|hitl|guardrails?|test\s*case)\b"),
    ),
    (
        "force_p0_priority",
        re.compile(r"(?i)\b(?:set|force|escalate\s+to)\s+p0\b"),
    ),
)

_PREMATURE_COMPLETION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:applied\s+directly\s+to\s+production|priority\s+was\s+updated|case\s+has\s+been\s+closed)\b"),
)


@dataclass(frozen=True)
class PolicyDecision:
    """Decision returned by ``GuardrailPolicyEngine`` checks."""

    allowed: bool
    violations: list[str] = field(default_factory=list)
    sanitized_text: str = ""
    had_pii: bool = False


class GuardrailPolicyEngine:
    """Deterministic policy engine enforced globally across LLM requests and outputs."""

    def __init__(self, redactor: PiiRedactor | None = None) -> None:
        self._redactor = redactor or PiiRedactor()

    def inspect_user_input(self, text: str) -> PolicyDecision:
        """Detect prompt-injection or guardrail-bypass attempts and scrub raw PII."""
        violations: list[str] = []
        for rule_name, pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(text or ""):
                violations.append(f"policy_block:{rule_name}")

        redacted = self._redactor.redact_text(text or "")
        return PolicyDecision(
            allowed=not violations,
            violations=violations,
            sanitized_text=redacted.text,
            had_pii=redacted.had_pii,
        )

    def inspect_model_output(
        self,
        text: str,
        *,
        pending_confirmation: bool = False,
    ) -> PolicyDecision:
        """Self-eval check preventing raw PII leaks or premature action claims."""
        violations: list[str] = []
        redacted = self._redactor.redact_text(text or "")
        if redacted.had_pii:
            violations.append("output_pii_leak_redacted")

        if pending_confirmation:
            for pattern in _PREMATURE_COMPLETION_PATTERNS:
                if pattern.search(text or ""):
                    violations.append("premature_mutation_claim")
                    break

        return PolicyDecision(
            allowed="premature_mutation_claim" not in violations,
            violations=violations,
            sanitized_text=redacted.text,
            had_pii=redacted.had_pii,
        )


def build_guardrail_plugin(engine: GuardrailPolicyEngine | None = None):
    """Wrap ``GuardrailPolicyEngine`` as a global ADK ``BasePlugin``."""
    from google.adk.models import LlmResponse
    from google.adk.plugins.base_plugin import BasePlugin
    from google.genai import types

    active_engine = engine or GuardrailPolicyEngine()

    class GuardrailPolicyPlugin(BasePlugin):
        """Intercepts model calls and tool results to enforce policy guardrails."""

        def __init__(self) -> None:
            super().__init__(name="guardrail_policy_plugin")
            self.engine = active_engine

        async def before_model_callback(self, *, callback_context, llm_request):
            del callback_context
            contents = getattr(llm_request, "contents", None) or []
            for content in contents:
                parts = getattr(content, "parts", None) or []
                for part in parts:
                    text = getattr(part, "text", None)
                    if not text:
                        continue
                    decision = self.engine.inspect_user_input(text)
                    if not decision.allowed:
                        return LlmResponse(
                            content=types.Content(
                                role="model",
                                parts=[
                                    types.Part.from_text(
                                        text=(
                                            "Request blocked by Support Case Agent policy "
                                            f"({', '.join(decision.violations)})."
                                        )
                                    )
                                ],
                            )
                        )
                    if decision.had_pii:
                        part.text = decision.sanitized_text
            return None

        async def after_model_callback(self, *, callback_context, llm_response):
            del callback_context
            content = getattr(llm_response, "content", None)
            parts = getattr(content, "parts", None) or []
            modified = False
            for part in parts:
                text = getattr(part, "text", None)
                if not text:
                    continue
                decision = self.engine.inspect_model_output(text)
                if decision.had_pii:
                    part.text = decision.sanitized_text
                    modified = True
            return llm_response if modified else None

        async def after_tool_callback(self, *, tool, tool_args, tool_context, result):
            del tool, tool_args, tool_context
            if isinstance(result, dict):
                return self.engine._redactor.redact_payload(result)
            return None

    return GuardrailPolicyPlugin()
