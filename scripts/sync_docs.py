#!/usr/bin/env python3
"""Synchronize canonical root Markdown docs into docs-site/docs/ (SSOT).

Strips root GitHub language switcher banners, rewrites cross-document links to
MkDocs paths, and rewrites repository file links (manifests/, terraform/, scripts/)
to GitHub blob URLs so `mkdocs build --strict` passes with zero warnings.

Usage:
  python3 scripts/sync_docs.py          # overwrite docs-site/docs targets
  python3 scripts/sync_docs.py --check  # exit 1 if any target has drifted
"""

import argparse
from pathlib import Path
import re
import sys

GITHUB_BLOB_BASE = "https://github.com/seoeunbae/agentrouter-multi-llm-gcp/blob/main"

# (root source path, docs-site target path)
DOC_MAPPINGS = [
    ("docs/workshop-guide.md", "docs-site/docs/getting-started/workshop-guide.md"),
    ("docs/workshop-guide.kr.md", "docs-site/docs/ko/getting-started/workshop-guide.md"),
    ("PROJECT.md", "docs-site/docs/architecture/project-spec.md"),
    ("PROJECT.kr.md", "docs-site/docs/ko/architecture/project-spec.md"),
    (
        "design/gateway-architecture-diagram.md",
        "docs-site/docs/architecture/gateway-resources.md",
    ),
    (
        "design/gateway-architecture-diagram.kr.md",
        "docs-site/docs/ko/architecture/gateway-resources.md",
    ),
    (
        "design/architecture-request-flow.md",
        "docs-site/docs/architecture/request-flow.md",
    ),
    (
        "design/architecture-request-flow.kr.md",
        "docs-site/docs/ko/architecture/request-flow.md",
    ),
    ("tests/manual-test-guide.md", "docs-site/docs/operations/manual-test-guide.md"),
    (
        "tests/manual-test-guide.kr.md",
        "docs-site/docs/ko/operations/manual-test-guide.md",
    ),
    (
        "docs/claude-code-vertex-compatibility.md",
        "docs-site/docs/operations/claude-code-compatibility.md",
    ),
    (
        "docs/claude-code-vertex-compatibility.kr.md",
        "docs-site/docs/ko/operations/claude-code-compatibility.md",
    ),
]

# Cross-doc link rewrites keyed by target section (getting-started, architecture, operations)
LINK_REWRITES = [
    ("../design/gateway-architecture-diagram.kr.md", "../architecture/gateway-resources.md"),
    ("../design/gateway-architecture-diagram.md", "../architecture/gateway-resources.md"),
    ("../design/architecture-request-flow.kr.md", "../architecture/request-flow.md"),
    ("../design/architecture-request-flow.md", "../architecture/request-flow.md"),
    ("design/gateway-architecture-diagram.kr.md", "../architecture/gateway-resources.md"),
    ("design/gateway-architecture-diagram.md", "../architecture/gateway-resources.md"),
    ("design/architecture-request-flow.kr.md", "../architecture/request-flow.md"),
    ("design/architecture-request-flow.md", "../architecture/request-flow.md"),
    ("claude-code-vertex-compatibility.kr.md", "../operations/claude-code-compatibility.md"),
    ("claude-code-vertex-compatibility.md", "../operations/claude-code-compatibility.md"),
    ("../docs/claude-code-vertex-compatibility.kr.md", "claude-code-compatibility.md"),
    ("../docs/claude-code-vertex-compatibility.md", "claude-code-compatibility.md"),
    ("../tests/manual-test-guide.kr.md", "../operations/manual-test-guide.md"),
    ("../tests/manual-test-guide.md", "../operations/manual-test-guide.md"),
    ("../docs/workshop-guide.kr.md", "../getting-started/workshop-guide.md"),
    ("../docs/workshop-guide.md", "../getting-started/workshop-guide.md"),
    ("../PROJECT.kr.md", "../architecture/project-spec.md"),
    ("../PROJECT.md", "../architecture/project-spec.md"),
    ("../README.kr.md", "../index.md"),
    ("../README.md", "../index.md"),
    ("gateway-architecture-diagram.kr.md", "gateway-resources.md"),
    ("gateway-architecture-diagram.md", "gateway-resources.md"),
    ("architecture-request-flow.kr.md", "request-flow.md"),
    ("architecture-request-flow.md", "request-flow.md"),
]

LANG_BANNER_RE = re.compile(r"^> \*\*Languages:\*\*.*\n(?:\n)?", re.MULTILINE)
REPO_REL_LINK_RE = re.compile(
    r"\]\(\.\./((?:manifests|terraform|scripts|tests/e2e)/[^)]+)\)"
)


def transform_markdown(text: str) -> str:
    """Transform a root Markdown file for docs-site/docs/."""
    out = LANG_BANNER_RE.sub("", text, count=1)
    out = REPO_REL_LINK_RE.sub(rf"]({GITHUB_BLOB_BASE}/\1)", out)
    for old, new in LINK_REWRITES:
        out = out.replace(f"]({old})", f"]({new})")
    return out


def sync(repo_root: Path, check_only: bool = False) -> int:
    drifted = []
    synced = 0
    for src_rel, dst_rel in DOC_MAPPINGS:
        src = repo_root / src_rel
        dst = repo_root / dst_rel
        if not src.exists():
            print(f"ERROR: Source file missing: {src_rel}", file=sys.stderr)
            return 1
        expected = transform_markdown(src.read_text(encoding="utf-8"))
        current = dst.read_text(encoding="utf-8") if dst.exists() else None
        if current != expected:
            if check_only:
                drifted.append((src_rel, dst_rel))
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(expected, encoding="utf-8")
                synced += 1

    if check_only:
        if drifted:
            print("ERROR: docs-site/docs has drifted from canonical root docs:", file=sys.stderr)
            for s, d in drifted:
                print(f"  - {s} -> {d}", file=sys.stderr)
            print("Run `make sync-docs` to update.", file=sys.stderr)
            return 1
        print(f"OK: All {len(DOC_MAPPINGS)} docs-site files match canonical root docs.")
        return 0

    print(f"Synced {synced} file(s) ({len(DOC_MAPPINGS)} total mappings checked).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync canonical root docs to docs-site/docs")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify docs-site is in sync without modifying files",
    )
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Repository root path",
    )
    args = parser.parse_args()
    return sync(Path(args.repo_root).resolve(), check_only=args.check)


if __name__ == "__main__":
    sys.exit(main())
