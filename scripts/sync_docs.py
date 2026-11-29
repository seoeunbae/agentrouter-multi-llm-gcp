#!/usr/bin/env python3
"""Synchronize canonical root Markdown docs & diagram assets into GitBook docs/ (SSOT).

Strips root GitHub language switcher banners, resolves cross-document & asset links
into clean GitBook-relative paths inside `docs/`, rewrites repository code links
(`manifests/`, `terraform/`, `scripts/`, `tests/e2e/`) to GitHub blob URLs, copies
clean reference architecture PNGs, and validates `docs/SUMMARY.md` completeness and
relative link integrity.

Usage:
  python3 scripts/sync_docs.py          # synchronize docs/ targets and validate
  python3 scripts/sync_docs.py --check  # exit 1 if any target drifted or validation fails
"""

import argparse
from pathlib import Path
import posixpath
import re
import sys

GITHUB_BLOB_BASE = "https://github.com/seoeunbae/agentrouter-multi-llm-gcp/blob/main"

# (repo-relative canonical source path, repo-relative GitBook destination path under docs/)
DOC_MAPPINGS = [
    ("README.md", "docs/overview.md"),
    ("README.kr.md", "docs/ko/overview.md"),
    ("PROJECT.md", "docs/architecture/project-spec.md"),
    ("PROJECT.kr.md", "docs/ko/architecture/project-spec.md"),
    (
        "design/reference-architectures.md",
        "docs/architecture/reference-architectures.md",
    ),
    (
        "design/reference-architectures.kr.md",
        "docs/ko/architecture/reference-architectures.md",
    ),
    (
        "design/gateway-architecture-diagram.md",
        "docs/architecture/gateway-resources.md",
    ),
    (
        "design/gateway-architecture-diagram.kr.md",
        "docs/ko/architecture/gateway-resources.md",
    ),
    (
        "design/architecture-request-flow.md",
        "docs/architecture/request-flow.md",
    ),
    (
        "design/architecture-request-flow.kr.md",
        "docs/ko/architecture/request-flow.md",
    ),
    ("tests/manual-test-guide.md", "docs/operations/manual-test-guide.md"),
    (
        "tests/manual-test-guide.kr.md",
        "docs/ko/operations/manual-test-guide.md",
    ),
]

ASSET_MAPPINGS = [
    (
        "design/assets/ref-arch-agentrouter-multi-llm.png",
        "docs/assets/ref-arch-agentrouter-multi-llm.png",
    ),
    (
        "design/assets/ref-arch-claude-apps-gateway.png",
        "docs/assets/ref-arch-claude-apps-gateway.png",
    ),
    (
        "design/assets/ref-arch-claude-code-idp.png",
        "docs/assets/ref-arch-claude-code-idp.png",
    ),
]

# Canonical files that already live directly inside docs/ (no copy needed, still mapped for links)
NATIVE_DOCS = [
    "docs/getting-started/quickstart.md",
    "docs/getting-started/workshop-guide.md",
    "docs/operations/claude-code-compatibility.md",
    "docs/ko/getting-started/quickstart.md",
    "docs/ko/getting-started/workshop-guide.md",
    "docs/ko/operations/claude-code-compatibility.md",
]

# Map repo-relative canonical paths -> path relative to docs/
CANONICAL_TO_GITBOOK: dict[str, str] = {}
for _src, _dst in DOC_MAPPINGS + ASSET_MAPPINGS:
    CANONICAL_TO_GITBOOK[_src] = posixpath.relpath(_dst, "docs")
for _native in NATIVE_DOCS:
    CANONICAL_TO_GITBOOK[_native] = posixpath.relpath(_native, "docs")

GITHUB_LINK_PREFIXES = ("manifests/", "terraform/", "scripts/", "tests/e2e/")

LANG_BANNER_RE = re.compile(r"^> \*\*Languages?:\*\*.*\n(?:\n)?", re.MULTILINE)
MD_LINK_RE = re.compile(r"(!?\[[^\]]*\])\(([^)]+)\)")
SUMMARY_LINK_RE = re.compile(r"^\*\s+\[[^\]]+\]\(([^)]+\.md)\)\s*$", re.MULTILINE)


def _rewrite_link_target(raw_target: str, src_rel: str, dst_rel: str) -> str:
    """Resolve a relative markdown link from src_rel into a GitBook link from dst_rel."""
    target = raw_target.strip()
    if target.startswith(("http://", "https://", "mailto:", "#")):
        return raw_target

    if "#" in target:
        path_part, anchor = target.split("#", 1)
        anchor_suffix = f"#{anchor}"
    else:
        path_part, anchor_suffix = target, ""

    if not path_part:
        return raw_target

    src_dir = posixpath.dirname(src_rel)
    resolved_repo_path = posixpath.normpath(
        posixpath.join(src_dir, path_part) if src_dir else path_part
    )
    if resolved_repo_path.startswith("./"):
        resolved_repo_path = resolved_repo_path[2:]

    # 1. Cross-document or diagram asset mapped into docs/
    if resolved_repo_path in CANONICAL_TO_GITBOOK:
        dst_in_docs = posixpath.relpath(dst_rel, "docs")
        dst_dir_in_docs = posixpath.dirname(dst_in_docs)
        target_in_docs = CANONICAL_TO_GITBOOK[resolved_repo_path]
        rel = posixpath.relpath(target_in_docs, dst_dir_in_docs or ".")
        return f"{rel}{anchor_suffix}"

    # 2. Repository code/manifest link -> GitHub blob URL
    if resolved_repo_path.startswith(GITHUB_LINK_PREFIXES):
        trailing = "/" if path_part.endswith("/") else ""
        return f"{GITHUB_BLOB_BASE}/{resolved_repo_path}{trailing}{anchor_suffix}"

    return raw_target


def transform_markdown(text: str, src_rel: str, dst_rel: str) -> str:
    """Transform a canonical Markdown file for GitBook docs/."""
    out = LANG_BANNER_RE.sub("", text, count=1)

    lines = out.splitlines(keepends=True)
    in_fence = False
    transformed_lines: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            transformed_lines.append(line)
            continue
        if in_fence:
            transformed_lines.append(line)
            continue

        def _repl(match: re.Match[str]) -> str:
            label, href = match.group(1), match.group(2)
            new_href = _rewrite_link_target(href, src_rel, dst_rel)
            return f"{label}({new_href})"

        transformed_lines.append(MD_LINK_RE.sub(_repl, line))

    return "".join(transformed_lines)


def validate_gitbook_tree(repo_root: Path) -> list[str]:
    """Validate GitBook config, SUMMARY.md coverage, zero orphan pages, and link integrity."""
    errors: list[str] = []
    docs_dir = repo_root / "docs"

    for cfg in (".gitbook.yaml", "docs/.gitbook.yaml", "gitbook-docs.yaml"):
        if not (repo_root / cfg).exists():
            errors.append(f"Missing required GitBook config: {cfg}")

    summary_path = docs_dir / "SUMMARY.md"
    if not summary_path.exists():
        errors.append("Missing docs/SUMMARY.md")
        return errors

    summary_text = summary_path.read_text(encoding="utf-8")
    summary_pages = SUMMARY_LINK_RE.findall(summary_text)
    if not summary_pages:
        errors.append("docs/SUMMARY.md lists zero pages")
        return errors

    seen: set[str] = set()
    for rel_page in summary_pages:
        if rel_page in seen:
            errors.append(f"Duplicate entry in docs/SUMMARY.md: {rel_page}")
        seen.add(rel_page)
        if not (docs_dir / rel_page).exists():
            errors.append(f"docs/SUMMARY.md references missing file: docs/{rel_page}")

    actual_md_files = {
        p.relative_to(docs_dir).as_posix()
        for p in docs_dir.rglob("*.md")
        if p.name != "SUMMARY.md"
    }
    orphans = sorted(actual_md_files - seen)
    for orphan in orphans:
        errors.append(f"Orphan markdown file not listed in docs/SUMMARY.md: docs/{orphan}")

    # Validate all relative links & images inside every markdown file under docs/
    for md_file in sorted(docs_dir.rglob("*.md")):
        in_fence = False
        for lineno, line in enumerate(md_file.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith(("```", "~~~")):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for match in MD_LINK_RE.finditer(line):
                href = match.group(2).strip()
                if href.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                path_part = href.split("#", 1)[0]
                if not path_part:
                    continue
                resolved = (md_file.parent / path_part).resolve()
                if not resolved.exists():
                    rel_md = md_file.relative_to(repo_root).as_posix()
                    errors.append(f"Broken relative link in {rel_md}:{lineno} -> {href}")

    return errors


def sync(repo_root: Path, check_only: bool = False) -> int:
    drifted: list[tuple[str, str]] = []
    synced = 0

    for src_rel, dst_rel in DOC_MAPPINGS:
        src = repo_root / src_rel
        dst = repo_root / dst_rel
        if not src.exists():
            print(f"ERROR: Source file missing: {src_rel}", file=sys.stderr)
            return 1
        expected = transform_markdown(src.read_text(encoding="utf-8"), src_rel, dst_rel)
        current = dst.read_text(encoding="utf-8") if dst.exists() else None
        if current != expected:
            if check_only:
                drifted.append((src_rel, dst_rel))
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(expected, encoding="utf-8")
                synced += 1

    for src_rel, dst_rel in ASSET_MAPPINGS:
        src = repo_root / src_rel
        dst = repo_root / dst_rel
        if not src.exists():
            print(f"ERROR: Asset file missing: {src_rel}", file=sys.stderr)
            return 1
        expected_bytes = src.read_bytes()
        current_bytes = dst.read_bytes() if dst.exists() else None
        if current_bytes != expected_bytes:
            if check_only:
                drifted.append((src_rel, dst_rel))
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(expected_bytes)
                synced += 1

    total = len(DOC_MAPPINGS) + len(ASSET_MAPPINGS)
    if check_only and drifted:
        print("ERROR: GitBook docs/ has drifted from canonical sources:", file=sys.stderr)
        for s, d in drifted:
            print(f"  - {s} -> {d}", file=sys.stderr)
        print("Run `make sync-docs` to update.", file=sys.stderr)
        return 1

    validation_errors = validate_gitbook_tree(repo_root)
    if validation_errors:
        print("ERROR: GitBook docs/ validation failed:", file=sys.stderr)
        for err in validation_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    if check_only:
        print(
            f"OK: All {total} synced GitBook files & assets match canonical sources "
            "and docs/SUMMARY.md + relative links are valid."
        )
    else:
        print(
            f"Synced {synced} item(s) ({total} total mappings checked) "
            "and validated GitBook docs/ tree."
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sync canonical root docs & assets to GitBook docs/ and validate links"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify GitBook docs/ is in sync and valid without modifying files",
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
