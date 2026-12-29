"""Active PII redaction pipeline for logs, session memory, and guardrails.

Supports Google Cloud DLP (`google-cloud-dlp`) when `ENABLE_CLOUD_DLP=true` and always
runs deterministic regex scrubbing as a fast, zero-dependency safety net so sensitive
tokens never reach logs or persistent memory stores.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# Ordered from most specific secret tokens to general PII patterns.
_REDACTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "API_KEY",
        re.compile(r"\b(?:AIza[0-9A-Za-z_\-]{20,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,})\b"),
    ),
    (
        "BEARER_TOKEN",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*"),
    ),
    (
        "SSN",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    ),
    (
        "CREDIT_CARD",
        re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b"),
    ),
    (
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    ),
    (
        "PHONE",
        re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.\-]?)?(?:\(?\d{2,3}\)?[\s.\-])\d{3,4}[\s.\-]\d{4}\b"),
    ),
)

_SENSITIVE_KEY_NAMES: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "api_key",
        "apikey",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "private_key",
        "ssn",
        "credit_card",
        "mfa_code",
    }
)


@dataclass(frozen=True)
class RedactionResult:
    """Result returned by ``PiiRedactor.redact_text``."""

    text: str
    redaction_counts: dict[str, int] = field(default_factory=dict)

    @property
    def had_pii(self) -> bool:
        """True if at least one sensitive pattern was scrubbed."""
        return bool(self.redaction_counts)


class PiiRedactor:
    """Redacts PII and secret material from text and nested JSON-like payloads."""

    def __init__(
        self,
        *,
        enable_cloud_dlp: bool = False,
        project_id: str = "",
    ) -> None:
        self.enable_cloud_dlp = enable_cloud_dlp
        self.project_id = project_id
        self._dlp_client = None

    def _redact_with_cloud_dlp(self, text: str) -> str | None:
        """Attempt Cloud DLP de-identification when enabled; fall back gracefully."""
        if not (self.enable_cloud_dlp and self.project_id):
            return None
        try:
            if self._dlp_client is None:
                from google.cloud import dlp_v2

                self._dlp_client = dlp_v2.DlpServiceClient()
            parent = f"projects/{self.project_id}/locations/global"
            inspect_config = {
                "info_types": [
                    {"name": "EMAIL_ADDRESS"},
                    {"name": "PHONE_NUMBER"},
                    {"name": "CREDIT_CARD_NUMBER"},
                    {"name": "US_SOCIAL_SECURITY_NUMBER"},
                ]
            }
            deidentify_config = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }
            response = self._dlp_client.deidentify_content(
                request={
                    "parent": parent,
                    "inspect_config": inspect_config,
                    "deidentify_config": deidentify_config,
                    "item": {"value": text},
                }
            )
            return response.item.value
        except Exception as exc:  # noqa: BLE001
            # Never fail a request or leak raw input if Cloud DLP is unreachable.
            logger.warning("Cloud DLP fallback to regex redactor: %s", type(exc).__name__)
            return None

    def redact_text(self, text: str) -> RedactionResult:
        """Scrub PII and credentials from a string and return counts by type."""
        if not text:
            return RedactionResult(text=text)

        cleaned = text
        counts: dict[str, int] = {}

        dlp_output = self._redact_with_cloud_dlp(cleaned)
        if dlp_output is not None and dlp_output != cleaned:
            cleaned = dlp_output
            counts["CLOUD_DLP"] = 1

        for label, pattern in _REDACTION_PATTERNS:
            cleaned, hits = pattern.subn(f"[REDACTED_{label}]", cleaned)
            if hits:
                counts[label] = counts.get(label, 0) + hits

        return RedactionResult(text=cleaned, redaction_counts=counts)

    def redact_payload(self, value: Any) -> Any:
        """Recursively redact strings and sensitive dictionary keys in JSON payloads."""
        if isinstance(value, str):
            return self.redact_text(value).text
        if isinstance(value, dict):
            sanitized: dict[str, Any] = {}
            for key, item in value.items():
                if str(key).lower() in _SENSITIVE_KEY_NAMES:
                    sanitized[key] = "[REDACTED_SECRET]"
                else:
                    sanitized[key] = self.redact_payload(item)
            return sanitized
        if isinstance(value, list):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_payload(item) for item in value)
        return value
