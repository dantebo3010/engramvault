"""Tests for Sprint 3 issues: #24 (configurable taxonomy), #25 (httpx + async hygiene), #26 (eval & review queue)."""

import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from engramvault.adapters.base import NormalizedConversation, NormalizedMessage
from engramvault.db.engine import Database
from engramvault.db.models import DecisionRecord, StatementRecord
from engramvault.knowledge.extractor import guess_category
from engramvault.knowledge.taxonomy import (
    DEFAULT_CATEGORY_KEYWORDS,
    DEFAULT_STOP_EXACT_SUBJECTS,
    load_taxonomy,
    reload_taxonomy,
)
from engramvault.search.embeddings import EmbeddingEngine
from engramvault.search.eval import evaluate_retrieval
from engramvault.settings.manager import SettingsManager
from engramvault.web.app import create_app


# --- Issue #25: Unified httpx HTTP client & no urllib.request ---


def test_no_urllib_request_in_engramvault_package():
    pkg_root = Path(__file__).resolve().parent.parent / "engramvault"
    offenders = []
    for py_file in pkg_root.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        if "urllib.request" in text:
            offenders.append(str(py_file.relative_to(pkg_root)))
    assert offenders == []


def test_settings_manager_gemini_models_uses_httpx_header_not_query_param(tmp_path):
    db = Database(tmp_path / "settings_httpx.db")
    mgr = SettingsManager(db)
    db.set_setting("api_key:gemini", "AIzaSy-HeaderOnlyKey")

    captured = {}

    class DummyResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "models": [
                    {"name": "models/gemini-flash-latest", "supportedGenerationMethods": ["generateContent"]}
                ]
            }

    def fake_get(url, headers=None, timeout=10.0):
        captured["url"] = url
        captured["headers"] = dict(headers or {})
        return DummyResp()

    with patch("engramvault.settings.manager.httpx.get", side_effect=fake_get):
        res = mgr.fetch_live_models("gemini")

    assert res["status"] == "success"
    assert "AIzaSy-HeaderOnlyKey" not in captured["url"]
    assert captured["headers"].get("x-goog-api-key") == "AIzaSy-HeaderOnlyKey"


# --- Issue #24: Configurable Taxonomy Profile ---


def test_default_taxonomy_has_no_personal_hardcoded_projects():
    proj_kws = DEFAULT_CATEGORY_KEYWORDS.get("project", [])
    assert "eggonomics" not in proj_kws
    assert "livellatore" not in proj_kws
    assert "da faba" not in DEFAULT_STOP_EXACT_SUBJECTS


def test_custom_taxonomy_merge_replace_preset_and_malformed_fallback(tmp_path):
    try:
        # 1. Custom merge=True extends defaults
        custom_file = tmp_path / "taxonomy.json"
        custom_file.write_text(
            json.dumps(
                {
                    "merge": True,
                    "category_keywords": {"aerospace": ["rocket", "orbital", "falcon9"]},
                    "stop_exact_subjects": ["custom_noise"],
                }
            ),
            encoding="utf-8",
        )
        reload_taxonomy(custom_file)
        assert guess_category("Falcon9 orbital booster") == "aerospace"
        assert guess_category("Proxmox VE cluster") == "homelab_infra"

        # 2. Example homelab/audio preset loads cleanly
        preset_path = Path(__file__).resolve().parent.parent / "examples" / "taxonomy.homelab-audio.json"
        assert preset_path.exists()
        reload_taxonomy(preset_path)
        assert guess_category("Yaesu FT-991A ricetrasmettitore") == "ham_radio"
        assert guess_category("Eggonomics app") == "project"

        # 3. Malformed JSON falls back safely to defaults without raising
        bad_file = tmp_path / "broken_taxonomy.json"
        bad_file.write_text("{not valid json", encoding="utf-8")
        loaded = load_taxonomy(bad_file)
        assert loaded["source"] == "default"
        assert "software" in loaded["category_keywords"]
    finally:
        # Always restore clean default taxonomy for subsequent tests
        reload_taxonomy(tmp_path / "nonexistent_taxonomy.json")


# --- Issue #26: Retrieval Benchmark & Curation Review Queue ---


def test_evaluate_retrieval_computes_recall_mrr_and_latency(tmp_path):
    db = Database(tmp_path / "eval.db")
    emb = EmbeddingEngine(backend="native")

    c1 = NormalizedConversation(
        assistant="claude",
        external_ref="eval-1",
        title="WireGuard Homelab Setup",
        date="2026-01-01T00:00:00Z",
        messages=[
            NormalizedMessage(
                role="user",
                text="Configured WireGuard VPN split tunnel on OPNsense router for 192.168.1.0/24",
                ts="2026-01-01T00:00:00Z",
            )
        ],
    )
    c1_id = db.insert_conversation_with_chunks(
        c1, [(0, c1.messages[0].text, emb.embed_to_blob(c1.messages[0].text))]
    )

    c2 = NormalizedConversation(
        assistant="chatgpt",
        external_ref="eval-2",
        title="SQLite WAL Tuning",
        date="2026-01-02T00:00:00Z",
        messages=[
            NormalizedMessage(
                role="assistant",
                text="Enable PRAGMA journal_mode=WAL and busy_timeout=5000 for FastAPI SQLite concurrency",
                ts="2026-01-02T00:00:00Z",
            )
        ],
    )
    db.insert_conversation_with_chunks(
        c2, [(0, c2.messages[0].text, emb.embed_to_blob(c2.messages[0].text))]
    )

    golden = [
        {"query": "WireGuard VPN split tunnel", "expected_conversation_ids": [c1_id]},
        {"query": "SQLite WAL busy_timeout FastAPI", "expected_substrings": ["journal_mode=WAL"]},
        {"query": "quantum entanglement teleportation", "expected_substrings": ["definitely_not_in_db"]},
    ]

    report = evaluate_retrieval(db, golden, k_values=(5, 10))
    assert report["total_queries"] == 3
    for mode in ("bm25", "vector", "hybrid"):
        m = report["modes"][mode]
        assert 0.6 <= m["recall@5"] <= 0.7  # 2 of 3 queries hit
        assert 0.6 <= m["mrr"] <= 0.7
        assert m["latency_p50_ms"] >= 0.0
        assert m["latency_p95_ms"] >= m["latency_p50_ms"]
        assert len(m["per_query"]) == 3


def test_curation_review_queue_endpoint_filters_paginates_and_enforces_auth(tmp_path):
    db_path = tmp_path / "review_queue.db"
    app = create_app(db_path=db_path)
    db: Database = app.state.db

    # Populate 1 conflict, 1 stale EVALUATING decision, 1 fresh EVALUATING decision, 1 low-confidence fact
    db.insert_statement(
        StatementRecord(
            id="st-conflict",
            entity_id=None,
            statement_type="FACT",
            subject="NAS",
            predicate="uses_fs",
            object="ZFS",
            author="user",
            confidence=0.95,
            valid_from="2026-05-01T00:00:00Z",
            is_current=1,
            conflict_json=json.dumps({"reason": "Previously BTRFS"}),
        )
    )
    db.insert_statement(
        StatementRecord(
            id="st-low",
            entity_id=None,
            statement_type="CLAIM",
            subject="Router",
            predicate="supports",
            object="10GbE",
            author="assistant",
            confidence=0.42,
            valid_from="2026-05-02T00:00:00Z",
            is_current=1,
        )
    )
    db.insert_decision(
        DecisionRecord(
            id="dec-stale",
            topic="Observability Stack",
            decision_text="Evaluating VictoriaMetrics vs Prometheus",
            status="EVALUATING",
            decided_at="2025-01-01T00:00:00Z",
        )
    )
    db.insert_decision(
        DecisionRecord(
            id="dec-fresh",
            topic="Backup Target",
            decision_text="Evaluating Backblaze B2",
            status="EVALUATING",
            decided_at="2099-01-01T00:00:00Z",
        )
    )

    # Enable API token auth to verify protection
    app.state.security_mgr.update_config(api_token_required=True, custom_api_token="ev_test_token_123")
    client = TestClient(app)

    # Unauthenticated request must be rejected (401)
    unauth = client.get("/api/curation/review-queue")
    assert unauth.status_code == 401

    headers = {"Authorization": "Bearer ev_test_token_123"}

    # Full review queue
    resp = client.get("/api/curation/review-queue", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["counts"] == {"conflicts": 1, "stale_decisions": 1, "low_confidence": 1, "total": 3}
    assert len(body["items"]) == 3

    # Filter by item_type=conflict
    c_resp = client.get("/api/curation/review-queue?item_type=conflict", headers=headers)
    assert c_resp.status_code == 200
    assert [i["id"] for i in c_resp.json()["items"]] == ["st-conflict"]

    # Pagination
    p_resp = client.get("/api/curation/review-queue?limit=2&offset=1", headers=headers)
    assert p_resp.status_code == 200
    assert len(p_resp.json()["items"]) == 2

    # Invalid item_type -> 400
    bad_resp = client.get("/api/curation/review-queue?item_type=unknown", headers=headers)
    assert bad_resp.status_code == 400
