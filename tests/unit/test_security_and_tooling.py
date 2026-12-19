"""Unit tests for KeyIssuer (02-security), manifest renderer, and doc sync."""

import importlib.util
import json
from pathlib import Path
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


KEYISSUER = _load("keyissuer_server", "manifests/02-security/app/server.py")
RENDERER = _load("render_manifests", "scripts/render_manifests.py")
SYNC_DOCS = _load("sync_docs", "scripts/sync_docs.py")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_keyissuer_requires_admin_bearer_token_and_uses_csprng():
    patched = {}

    def fake_patch(cid, key):
        patched[cid] = key
        return 200

    port = _free_port()
    srv = ThreadingHTTPServer(
        ("127.0.0.1", port),
        KEYISSUER.make_handler("super-secret-admin-token", patch_fn=fake_patch),
    )
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # 1. /healthz succeeds without auth
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as r:
            assert r.status == 200
            assert json.loads(r.read())["status"] == "ok"

        # 2. POST /issue without token -> 401
        req_unauth = urllib.request.Request(f"http://127.0.0.1:{port}/issue", method="POST")
        try:
            urllib.request.urlopen(req_unauth, timeout=5)
            assert False, "Expected HTTP 401 for unauthenticated /issue"
        except urllib.error.HTTPError as e:
            assert e.code == 401

        # 3. POST /issue with wrong token -> 401
        req_bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/issue",
            headers={"Authorization": "Bearer wrong-token"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req_bad, timeout=5)
            assert False, "Expected HTTP 401 for wrong token"
        except urllib.error.HTTPError as e:
            assert e.code == 401

        # 4. POST /issue with valid admin token -> 200 + strong key
        req_ok = urllib.request.Request(
            f"http://127.0.0.1:{port}/issue",
            headers={"Authorization": "Bearer super-secret-admin-token"},
            method="POST",
        )
        with urllib.request.urlopen(req_ok, timeout=5) as r:
            assert r.status == 200
            data = json.loads(r.read())
            assert data["status"] == "success"
            assert data["client_id"].startswith("partner-")
            assert data["api_key"].startswith(f"pk-{data['client_id']}-")
            assert len(data["api_key"]) >= 48
            assert patched[data["client_id"]] == data["api_key"]
    finally:
        srv.shutdown()


def test_render_manifests_out_of_tree_and_resolves_placeholders(tmp_path):
    replacements = RENDERER.resolve_replacements(
        {
            "project_id": "demo-proj",
            "region": "us-central1",
            "gcs_bucket_name": "demo-weights-1234",
            "sql_connection_name": "demo-proj:us-central1:demo-db",
            "model_armor_location": "us-central1",
            "model_armor_template_id": "agentrouter-guardrail-1234",
        },
        {},
    )
    out_dir = tmp_path / "build"
    updated = RENDERER.render_tree(REPO_ROOT, out_dir, replacements)
    assert updated >= 6

    # Check rendered routing uses parameterized region
    route_yaml = (out_dir / "manifests/05-routing/ai-gateway-route.yaml").read_text(
        encoding="utf-8"
    )
    assert "us-central1-aiplatform.googleapis.com" in route_yaml
    assert "GCP_REGION_PLACEHOLDER" not in route_yaml
    assert "PROJECT_ID_PLACEHOLDER" not in route_yaml

    # Ensure source repo file was NOT mutated
    src_route = (REPO_ROOT / "manifests/05-routing/ai-gateway-route.yaml").read_text(
        encoding="utf-8"
    )
    assert "GCP_REGION_PLACEHOLDER" in src_route


def test_gitbook_docs_are_in_sync_and_valid():
    assert SYNC_DOCS.sync(REPO_ROOT, check_only=True) == 0


def test_gitbook_export_formatting_is_not_drift():
    canonical = (
        "# Title\n\n"
        "- item one\n- item two\n\n"
        "---\n\n"
        "A paragraph that wraps\nacross two lines with ~ and `$A_B`.\n\n"
        "*(note with `$KEYISSUER_ADMIN_TOKEN`)*\n\n"
        "> [!NOTE]\n> quoted text\n\n"
        "| A | B |\n|---|---|\n| 1 | 2 |\n\n"
        "```bash\n   echo hi\n```\n"
    )
    gitbook = (
        "# Title\n\n"
        "* item one\n* item two\n\n"
        "***\n\n"
        "A paragraph that wraps across two lines with \\~ and `$A_B`.\n\n"
        "_(note with `$KEYISSUER_ADMIN_TOKEN`)_\n\n"
        "> [!NOTE] quoted text\n\n"
        "| A   | B   |\n| --- | --- |\n| 1   | 2   |\n\n"
        "```bash\n    echo hi\n```\n"
    )
    assert SYNC_DOCS.normalize_markdown(canonical) == SYNC_DOCS.normalize_markdown(gitbook)


def test_content_change_is_drift():
    base = "# Title\n\nRRN 900101-1234568\n"
    assert SYNC_DOCS.normalize_markdown(base) != SYNC_DOCS.normalize_markdown(
        base.replace("1234568", "1234567")
    )


def test_synced_page_h1_follows_summary_title():
    out = SYNC_DOCS.transform_markdown(
        "# Long Repo Title\n\nBody\n", "README.md", "docs/overview.md", title="Overview"
    )
    assert out.startswith("# Overview\n")
