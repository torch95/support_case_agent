"""CLI entrypoint for CloudCase Autopilot (Multi-Service GCP Support Case Agent)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from support_case_agent.agents import describe_topology  # noqa: E402
from support_case_agent.config import AppConfig  # noqa: E402
from support_case_agent.service_packs import load_service_packs  # noqa: E402
from support_case_agent.tools import (  # noqa: E402
    discover_gcp_services_and_features,
    recommend_and_customize_thresholds,
)


async def run_interactive(user_id: str, session_id: str) -> None:
    """Run an interactive chat session against the ADK Runner with async memory flush."""
    from google.adk.runners import Runner
    from google.genai import types

    from support_case_agent.app_factory import build_app

    cfg = AppConfig.from_env()
    runtime = build_app(cfg)
    runner = Runner(app=runtime.app, session_service=runtime.session_service)

    session = await runtime.session_service.get_session(
        app_name=cfg.app_name,
        user_id=user_id,
        session_id=session_id,
    )
    if session is None:
        await runtime.session_service.create_session(
            app_name=cfg.app_name,
            user_id=user_id,
            session_id=session_id,
        )

    transcript: list[str] = []
    try:
        while True:
            prompt = input("\n[user] > ").strip()
            if prompt.lower() in {"exit", "quit"}:
                break
            if not prompt:
                continue
            transcript.append(f"user: {prompt}")
            content = types.Content(role="user", parts=[types.Part.from_text(text=prompt)])
            async for event in runner.run_async(
                user_id=user_id,
                session_id=session_id,
                new_message=content,
            ):
                if getattr(event, "is_final_response", lambda: False)():
                    parts = getattr(getattr(event, "content", None), "parts", []) or []
                    reply = "\n".join(p.text for p in parts if getattr(p, "text", None))
                    if reply:
                        sys.stdout.write(f"\n[cloudcase] > {reply}\n")
                        transcript.append(f"assistant: {reply}")
            await runtime.memory_worker.enqueue(
                user_id=user_id,
                session_id=session_id,
                events=transcript[-6:],
                tags=["support_case_onboarding"],
            )
    finally:
        await runtime.memory_worker.stop()
        runtime.memory_store.close()
        runtime.idempotency.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="CloudCase Autopilot — GCP Support Case ADK Agent")
    parser.add_argument("--user-id", default="sre-demo", help="Operator ID.")
    parser.add_argument("--session-id", default="demo-onboarding-1", help="Session ID.")
    parser.add_argument(
        "--describe",
        action="store_true",
        help="Print agent topology, model routing, and registered service packs.",
    )
    parser.add_argument(
        "--demo-onboarding",
        action="store_true",
        help="Run a synthetic offline onboarding preview for acme-shop-prod.",
    )
    args = parser.parse_args()

    if args.describe:
        spec = describe_topology(AppConfig.from_env().models)
        packs = sorted(load_service_packs().keys())
        sys.stdout.write(f"Coordinator: {spec.coordinator_name} ({spec.coordinator_model})\n")
        sys.stdout.write(f"Pipeline: {spec.pipeline_name}\n")
        for stage in spec.stages:
            sys.stdout.write(f"  - {stage}\n")
        sys.stdout.write(f"Service Packs: {', '.join(packs)}\n")
        return

    if args.demo_onboarding:
        discovery = discover_gcp_services_and_features("acme-shop-prod")
        rec = recommend_and_customize_thresholds("vertex_ai", "vertex-image-global", "standard")
        sys.stdout.write(json.dumps({"discovery": discovery, "threshold_sample": rec}, indent=2) + "\n")
        return

    asyncio.run(run_interactive(args.user_id, args.session_id))


if __name__ == "__main__":
    main()
