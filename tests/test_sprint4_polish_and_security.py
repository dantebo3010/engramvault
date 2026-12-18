"""Tests for Sprint 4 polish: HTTP security headers, dynamic SW version, Review Queue UI, XSS guards."""

from pathlib import Path

from fastapi.testclient import TestClient

from engramvault.config import UI_VERSION
from engramvault.web.app import create_app


def test_http_security_headers_present_on_all_responses(tmp_path):
    app = create_app(db_path=tmp_path / "sec_headers.db")
    app.state.security_mgr.update_config(api_token_required=True, custom_api_token="ev_hdr_token")
    client = TestClient(app)

    for path in ("/health", "/", "/api/curation/review-queue"):
        resp = client.get(path)
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert "geolocation=()" in resp.headers.get("permissions-policy", "")


def test_service_worker_injects_dynamic_ui_version_and_no_cache(tmp_path):
    app = create_app(db_path=tmp_path / "sw_ver.db")
    client = TestClient(app)

    resp = client.get("/service-worker.js")
    assert resp.status_code == 200
    assert f"engramvault-shell-v{UI_VERSION}" in resp.text
    assert resp.headers.get("cache-control") == "no-cache"
    assert resp.headers.get("service-worker-allowed") == "/"


def test_dashboard_includes_review_queue_ui_and_xss_guards(tmp_path):
    app = create_app(db_path=tmp_path / "ui_review.db")
    client = TestClient(app)

    html = client.get("/").text
    assert 'id="btn-view-review"' in html
    assert 'id="review-queue-container"' in html
    assert 'id="review-queue-badge"' in html

    js_core = (
        Path(__file__).resolve().parent.parent
        / "engramvault"
        / "web"
        / "static"
        / "js"
        / "core_query.js"
    ).read_text(encoding="utf-8")
    assert "function safeHref(" in js_core
    assert "window.DOMPurify" in js_core
    assert ": rawHtml" not in js_core


def test_stale_lockfiles_removed():
    repo_root = Path(__file__).resolve().parent.parent
    assert not (repo_root / "requirements.lock").exists()
    assert not (repo_root / "uv.lock").exists()


def test_search_embeddings_imports_cleanly_without_circular_import():
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-c", "from engramvault.search.embeddings import EmbeddingEngine; print(EmbeddingEngine(backend='native').active_backend)"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Circular import failed: {proc.stderr}"
    assert "native" in proc.stdout
