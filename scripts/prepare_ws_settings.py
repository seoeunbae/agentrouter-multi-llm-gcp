#!/usr/bin/env python3
"""Transform a Cloud Workstation ~/.claude/settings.json for AgentRouter."""

import argparse
import json
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Configure Claude Code settings.json to route through AgentRouter"
    )
    parser.add_argument("settings_path", help="Path to existing settings.json")
    parser.add_argument(
        "--gateway-url",
        default=os.environ.get("GATEWAY_URL", "").strip(),
        help="Gateway base URL, e.g. http://<GATEWAY_IP>:8080 (or set GATEWAY_URL)",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5"),
        help="Target model name (default: claude-sonnet-5)",
    )
    parser.add_argument(
        "--output",
        default="",
        help="Output file path (default: <settings_path>.new)",
    )
    args = parser.parse_args()

    token = os.environ.get("ANTHROPIC_AUTH_TOKEN", "").strip()
    if not token:
        print(
            "ERROR: Set ANTHROPIC_AUTH_TOKEN in the environment (avoid passing JWT via CLI args).",
            file=sys.stderr,
        )
        return 1

    if not args.gateway_url:
        print(
            "ERROR: Pass --gateway-url or set GATEWAY_URL (e.g. http://<GATEWAY_IP>:8080).",
            file=sys.stderr,
        )
        return 1

    with open(args.settings_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    env = data.setdefault("env", {})

    # Remove direct Vertex-specific keys so traffic routes via AgentRouter
    for k in ("CLAUDE_CODE_USE_VERTEX", "ANTHROPIC_VERTEX_PROJECT_ID", "CLOUD_ML_REGION"):
        env.pop(k, None)

    env["ANTHROPIC_BASE_URL"] = f"{args.gateway_url.rstrip('/')}/anthropic"
    env["ANTHROPIC_AUTH_TOKEN"] = token
    env["ANTHROPIC_MODEL"] = args.model
    data["model"] = args.model

    # Suppress unsupported experimental beta headers (e.g. advisor-tool-2026-03-01)
    env["CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS"] = "1"

    out_path = args.output or (args.settings_path + ".new")
    fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print(f"Updated settings successfully written to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
