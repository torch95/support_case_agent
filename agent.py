"""Root ADK entrypoint exposed for ``adk web``, ``adk run``, and ``adk eval``."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from support_case_agent.app_factory import build_app  # noqa: E402
from support_case_agent.config import AppConfig  # noqa: E402

_runtime = build_app(AppConfig.from_env())
app = _runtime.app
root_agent = _runtime.app.root_agent

__all__ = ["app", "root_agent"]
