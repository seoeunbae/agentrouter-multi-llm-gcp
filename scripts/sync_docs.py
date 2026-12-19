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
# Destinations follow the folder layout GitBook writes on export (see docs/SUMMARY.md).
DOC_MAPPINGS = [
    ("README.md", "docs/overview.md"),
    ("README.kr.md", "docs/korean/overview.md"),
    ("PROJECT.md", "docs/architecture-and-design/project-spec.md"),
    ("PROJECT.kr.md", "docs/korean-architecture-and-design/project-spec.md"),
    (
        "design/reference-architectures.md",
        "docs/architecture-and-design/reference-architectures.md",
    ),
    (
        "design/reference-architectures.kr.md",
        "docs/korean-architecture-and-design/reference-architectures.md",
    ),
    (
        "design/gateway-architecture-diagram.md",
        "docs/architecture-and-design/gateway-resources.md",
    ),
    (
        "design/gateway-architecture-diagram.kr.md",
        "docs/korean-architecture-and-design/gateway-resources.md",
    ),
    (
        "design/architecture-request-flow.md",
        "docs/architecture-and-design/request-flow.md",
    ),
    (
        "design/architecture-request-flow.kr.md",
        "docs/korean-architecture-and-design/request-flow.md",
    ),
    ("tests/manual-test-guide.md", "docs/verification-and-guides/manual-test-guide.md"),
    (
        "tests/manual-test-guide.kr.md",
        "docs/korean-verification-and-guides/manual-test-guide.md",
    ),
]

ASSET_MAPPINGS = [
    (
        "design/assets/ref-arch-agentrouter-multi-llm.png",
        "docs/.gitbook/assets/ref-arch-agentrouter-multi-llm.png",
    ),
    (
        "design/assets/ref-arch-claude-apps-gateway.png",
        "docs/.gitbook/assets/ref-arch-claude-apps-gateway.png",
    ),
    (
        "design/assets/ref-arch-claude-code-idp.png",
        "docs/.gitbook/assets/ref-arch-claude-code-idp.png",
    ),
]

# Canonical files that already live directly inside docs/ (no copy needed, still mapped for links)
NATIVE_DOCS = [
    "docs/getting-started/quickstart.md",
    "docs/getting-started/workshop-guide.md",
    "docs/verification-and-guides/claude-code-compatibility.md",
    "docs/korean-getting-started/quickstart.md",
    "docs/korean-getting-started/workshop-guide.md",
    "docs/korean-verification-and-guides/claude-code-compatibility.md",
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
SUMMARY_ENTRY_RE = re.compile(r"^\*\s+\[([^\]]+)\]\(([^)]+\.md)\)\s*$", re.MULTILINE)
H1_RE = re.compile(r"^# .*$", re.MULTILINE)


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


def load_summary_titles(repo_root: Path) -> dict[str, str]:
    """Map docs/-relative page paths to their docs/SUMMARY.md titles."""
    summary_path = repo_root / "docs" / "SUMMARY.md"
    if not summary_path.exists():
        return {}
    text = summary_path.read_text(encoding="utf-8")
    return {path: title for title, path in SUMMARY_ENTRY_RE.findall(text)}


def transform_markdown(
    text: str, src_rel: str, dst_rel: str, title: str | None = None
) -> str:
    """Transform a canonical Markdown file for GitBook docs/.

    When ``title`` is given, the first H1 is replaced with it: GitBook uses the
    SUMMARY.md title as the page H1 and rewrites it on every export.
    """
    out = LANG_BANNER_RE.sub("", text, count=1)
    if title:
        out = H1_RE.sub(lambda _m: f"# {title}", out, count=1)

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


_HR_RE = re.compile(r"(\*\s*){3,}|(-\s*){3,}|(_\s*){3,}")
_LIST_RE = re.compile(r"^([-*+]|\d+[.)])\s+(.*)")
_ESCAPE_RE = re.compile(r"\\([~_*#<>\[\]()|`!.+-])")
_ITALIC_UNDERSCORE_RE = re.compile(r"(?<![\w_])_([^_\s][^_]*?)_(?![\w_])")
_TABLE_DELIM_RE = re.compile(r":?-+:?")
_CODE_SPAN_RE = re.compile(r"`[^`]*`")


def normalize_markdown(text: str) -> list[str]:
    """Reduce Markdown to its content so GitBook export formatting is not drift.

    GitBook rewrites pages on export: `-` bullets become `*`, `---` becomes `***`,
    soft-wrapped lines and blockquotes are joined, tables are re-padded, `*x*`
    italics become `_x_`, some characters are backslash-escaped, and code inside
    list items is re-indented. None of that changes what the page says, so it is
    folded away here; any change to words, links, code or structure still shows.
    """
    out: list[str] = []
    block: list[str] = []
    block_kind = ""
    in_fence = False

    def flush() -> None:
        nonlocal block_kind
        if block:
            out.append(block_kind + " ".join(block))
            block.clear()
        block_kind = ""

    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith(("```", "~~~")):
            flush()
            in_fence = not in_fence
            out.append(stripped)
            continue
        if in_fence:
            out.append(stripped)
            continue
        if not stripped:
            flush()
            continue
        if _HR_RE.fullmatch(stripped):
            flush()
            out.append("<hr>")
            continue
        line = _ESCAPE_RE.sub(r"\1", stripped)
        # Hide code spans so underscores inside them (`$A_B`) are not read as italics.
        spans: list[str] = []
        line = _CODE_SPAN_RE.sub(lambda m: spans.append(m.group(0)) or f"\x00{len(spans) - 1}\x00", line)
        line = _ITALIC_UNDERSCORE_RE.sub(r"*\1*", line)
        line = re.sub("\x00(\\d+)\x00", lambda m: spans[int(m.group(1))], line)
        line = re.sub(r"\s+", " ", line)
        if line.startswith("|"):
            flush()
            cells = [c.strip() for c in line.strip("|").split("|")]
            cells = ["---" if _TABLE_DELIM_RE.fullmatch(c) else c for c in cells]
            out.append("|".join(cells))
            continue
        if line.startswith(">"):
            content = line[1:].strip()
            if block_kind != "> ":
                flush()
                block_kind = "> "
            if content:
                block.append(content)
            continue
        match = _LIST_RE.match(line)
        if match or line.startswith("#"):
            flush()
            if match:
                marker = "*" if match.group(1) in "-*+" else "1."
                line = f"{marker} {match.group(2)}"
            out.append(line)
            continue
        if block_kind == "> ":
            flush()
        block.append(line)
    flush()
    return out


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
    titles = load_summary_titles(repo_root)

    for src_rel, dst_rel in DOC_MAPPINGS:
        src = repo_root / src_rel
        dst = repo_root / dst_rel
        if not src.exists():
            print(f"ERROR: Source file missing: {src_rel}", file=sys.stderr)
            return 1
        title = titles.get(posixpath.relpath(dst_rel, "docs"))
        expected = transform_markdown(
            src.read_text(encoding="utf-8"), src_rel, dst_rel, title=title
        )
        current = dst.read_text(encoding="utf-8") if dst.exists() else None
        # Compare content, not formatting, so a GitBook export alone is not drift
        # and a sync does not churn pages GitBook has only re-formatted.
        if current is None or normalize_markdown(current) != normalize_markdown(expected):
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
