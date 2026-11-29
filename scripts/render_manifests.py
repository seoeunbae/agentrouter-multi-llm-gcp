#!/usr/bin/env python3
"""Render Kubernetes manifests into an untracked build directory without mutating Git files.

Reads values from `terraform output -json` (if available) with environment-variable
and CLI overrides, copies `manifests/` and `tests/e2e/benchmark/` into `--output-dir`
(default: `.build`), and replaces all `*_PLACEHOLDER` tokens across YAML files.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Dict

PLACEHOLDER_OUTPUT_MAP = {
    "PROJECT_ID_PLACEHOLDER": ("project_id", "GCP_PROJECT"),
    "GCP_REGION_PLACEHOLDER": ("region", "GCP_REGION"),
    "GCS_BUCKET_NAME_PLACEHOLDER": ("gcs_bucket_name", "GCS_BUCKET_NAME"),
    "SQL_CONNECTION_NAME_PLACEHOLDER": ("sql_connection_name", "SQL_CONNECTION_NAME"),
    "MODEL_ARMOR_LOCATION_PLACEHOLDER": ("model_armor_location", "MODEL_ARMOR_LOCATION"),
    "MODEL_ARMOR_TEMPLATE_ID_PLACEHOLDER": (
        "model_armor_template_id",
        "MODEL_ARMOR_TEMPLATE_ID",
    ),
    "GATEWAY_GSA_EMAIL_PLACEHOLDER": ("gateway_gsa_email", "GATEWAY_GSA_EMAIL"),
    "MODEL_ARMOR_GSA_EMAIL_PLACEHOLDER": (
        "model_armor_gsa_email",
        "MODEL_ARMOR_GSA_EMAIL",
    ),
    "VLLM_GSA_EMAIL_PLACEHOLDER": ("vllm_gsa_email", "VLLM_GSA_EMAIL"),
    "LOADER_GSA_EMAIL_PLACEHOLDER": ("loader_gsa_email", "LOADER_GSA_EMAIL"),
    "PHOENIX_GSA_EMAIL_PLACEHOLDER": ("phoenix_gsa_email", "PHOENIX_GSA_EMAIL"),
    "BENCHMARK_GSA_EMAIL_PLACEHOLDER": ("benchmark_gsa_email", "BENCHMARK_GSA_EMAIL"),
    # Backward-compatible legacy placeholder
    "GSA_EMAIL_PLACEHOLDER": ("gsa_email", "GSA_EMAIL"),
}


def load_terraform_outputs(terraform_dir: Path) -> Dict[str, str]:
    """Load non-empty string outputs from `terraform output -json`."""
    if not terraform_dir.is_dir():
        return {}
    try:
        proc = subprocess.run(
            ["terraform", "output", "-json"],
            cwd=str(terraform_dir),
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        raw = json.loads(proc.stdout)
        result: Dict[str, str] = {}
        for key, entry in raw.items():
            if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                result[key] = entry["value"]
        return result
    except Exception:  # pylint: disable=broad-except
        return {}


def resolve_replacements(
    tf_outputs: Dict[str, str],
    env: Dict[str, str],
) -> Dict[str, str]:
    """Compute placeholder -> concrete value replacements with deterministic fallbacks."""
    project_id = tf_outputs.get("project_id") or env.get("GCP_PROJECT", "")
    region = tf_outputs.get("region") or env.get("GCP_REGION", "")
    ma_loc = (
        tf_outputs.get("model_armor_location")
        or env.get("MODEL_ARMOR_LOCATION")
        or region
    )

    replacements: Dict[str, str] = {}
    for placeholder, (tf_key, env_key) in PLACEHOLDER_OUTPUT_MAP.items():
        val = tf_outputs.get(tf_key) or env.get(env_key, "")
        if not val and placeholder == "MODEL_ARMOR_LOCATION_PLACEHOLDER":
            val = ma_loc
        if not val and project_id:
            deterministic_sas = {
                "GATEWAY_GSA_EMAIL_PLACEHOLDER": f"envoy-ai-gateway-sa@{project_id}.iam.gserviceaccount.com",
                "MODEL_ARMOR_GSA_EMAIL_PLACEHOLDER": f"envoy-ai-model-armor-sa@{project_id}.iam.gserviceaccount.com",
                "VLLM_GSA_EMAIL_PLACEHOLDER": f"envoy-ai-vllm-sa@{project_id}.iam.gserviceaccount.com",
                "LOADER_GSA_EMAIL_PLACEHOLDER": f"envoy-ai-loader-sa@{project_id}.iam.gserviceaccount.com",
                "PHOENIX_GSA_EMAIL_PLACEHOLDER": f"envoy-ai-phoenix-sa@{project_id}.iam.gserviceaccount.com",
                "BENCHMARK_GSA_EMAIL_PLACEHOLDER": f"envoy-ai-benchmark-sa@{project_id}.iam.gserviceaccount.com",
                "GSA_EMAIL_PLACEHOLDER": f"envoy-ai-gateway-sa@{project_id}.iam.gserviceaccount.com",
            }
            val = deterministic_sas.get(placeholder, "")
        if val:
            replacements[placeholder] = val
    return replacements


def render_tree(
    repo_root: Path,
    output_dir: Path,
    replacements: Dict[str, str],
) -> int:
    """Copy manifests/ and tests/e2e/benchmark/ to output_dir and replace placeholders."""
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    sources = [
        ("manifests", repo_root / "manifests"),
        ("tests/e2e/benchmark", repo_root / "tests" / "e2e" / "benchmark"),
    ]
    files_updated = 0
    for rel, src in sources:
        if not src.exists():
            continue
        dst = output_dir / rel
        shutil.copytree(src, dst)
        for path in dst.rglob("*"):
            if not path.is_file() or path.suffix not in (".yaml", ".yml"):
                continue
            text = path.read_text(encoding="utf-8")
            updated = text
            for placeholder, value in replacements.items():
                if placeholder in updated:
                    updated = updated.replace(placeholder, value)
            if updated != text:
                path.write_text(updated, encoding="utf-8")
                files_updated += 1
    return files_updated


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render K8s manifests into an untracked build directory"
    )
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Repository root directory",
    )
    parser.add_argument(
        "--output-dir",
        default="",
        help="Output build directory (default: <repo-root>/.build)",
    )
    parser.add_argument(
        "--no-terraform",
        action="store_true",
        help="Skip invoking `terraform output -json` and use environment variables only",
    )
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    output_dir = Path(args.output_dir).resolve() if args.output_dir else repo_root / ".build"
    tf_outputs = {} if args.no_terraform else load_terraform_outputs(repo_root / "terraform")
    replacements = resolve_replacements(tf_outputs, dict(os.environ))
    updated = render_tree(repo_root, output_dir, replacements)
    print(
        f"Rendered manifests to {output_dir} "
        f"({len(replacements)} placeholders resolved, {updated} files updated)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
