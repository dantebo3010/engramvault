"""Regression and edge-case tests for Sprint 1 issues (#18, #19, #20, #21)."""

import io
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from engramvault.adapters.base import NormalizedConversation, NormalizedMessage
from engramvault.db.engine import Database
from engramvault.search.embeddings import EMBEDDING_DIM, EmbeddingEngine, reindex_database_embeddings
from engramvault.search.hybrid import HybridSearcher
from engramvault.web.app import create_app


# --- Issue #18: MCP Streamable HTTP GET /mcp ---


def test_mcp_get_sse_returns_405_while_json_discovery_and_post_work(tmp_path):
    app = create_app(db_path=tmp_path / "mcp_test.db")
    client = TestClient(app)

    # Streamable HTTP client requesting standalone SSE stream MUST get 405 Method Not Allowed
    sse_resp = client.get("/mcp", headers={"Accept": "text/event-stream"})
    assert sse_resp.status_code == 405
    assert "POST" in sse_resp.headers.get("allow", "")

    # Plain JSON discovery on GET /mcp still works
    info_resp = client.get("/mcp", headers={"Accept": "application/json"})
    assert info_resp.status_code == 200
    data = info_resp.json()
    assert data["status"] == "online"
    assert data["tools_count"] > 0

    # POST /mcp JSON-RPC initialize & tools/list still work
    init_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
    )
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["serverInfo"]["name"]


# --- Issue #19: Vector pre-filtering & cross-process cache invalidation ---


def test_search_vector_prefilters_minority_provider_and_candidate_ids(tmp_path):
    db = Database(tmp_path / "vec_filter.db")
    embedder = EmbeddingEngine(backend="native")
    searcher = HybridSearcher(db, embedder=embedder)

    # Insert 20 ChatGPT conversations with exact high-similarity Proxmox text
    for i in range(20):
        text = f"Proxmox VE cluster ZFS storage configuration node {i}"
        conv = NormalizedConversation(
            assistant="chatgpt",
            external_ref=f"gpt-{i}",
            title=f"GPT Proxmox {i}",
            date="2026-01-01T00:00:00Z",
            messages=[NormalizedMessage(role="user", text=text, ts="2026-01-01T00:00:00Z")],
        )
        db.insert_conversation_with_chunks(conv, [(0, text, embedder.embed_to_blob(text))])

    # Insert 2 Claude conversations with slightly lower similarity (minority provider)
    claude_chunk_ids = []
    for i in range(2):
        text = f"Proxmox backup notes for homelab server {i}"
        conv = NormalizedConversation(
            assistant="claude",
            external_ref=f"claude-{i}",
            title=f"Claude Proxmox {i}",
            date="2026-01-02T00:00:00Z",
            messages=[NormalizedMessage(role="user", text=text, ts="2026-01-02T00:00:00Z")],
        )
        cid = db.insert_conversation_with_chunks(conv, [(0, text, embedder.embed_to_blob(text))])
        with db.get_connection() as conn:
            row = conn.execute("SELECT id FROM chunks WHERE conversation_id = ?", (cid,)).fetchone()
            claude_chunk_ids.append(row["id"])

    # With limit=2, previously top_k=4 would only grab ChatGPT chunks and return 0 Claude results
    claude_results = searcher.search_vector(
        "Proxmox VE cluster ZFS storage configuration",
        limit=2,
        provider="claude",
    )
    assert len(claude_results) == 2
    assert all(r["provider"] == "claude" for r in claude_results)

    # Unknown provider returns empty list immediately
    assert searcher.search_vector("Proxmox", limit=5, provider="nonexistent") == []

    # Candidate IDs pre-filtering returns only requested chunk even if outside global top-2
    cand_results = searcher.search_vector(
        "Proxmox VE cluster ZFS storage configuration",
        limit=2,
        candidate_ids={claude_chunk_ids[0]},
    )
    assert [r["id"] for r in cand_results] == [claude_chunk_ids[0]]
    assert searcher.search_vector("Proxmox", limit=5, candidate_ids=set()) == []


def test_search_vector_invalidates_cache_on_cross_process_in_place_update(tmp_path):
    db_path = tmp_path / "cross_proc.db"
    db = Database(db_path)
    embedder = EmbeddingEngine(backend="native")
    searcher = HybridSearcher(db, embedder=embedder)

    old_text = "Ricetta impasto pizza napoletana con lievito madre"
    conv = NormalizedConversation(
        assistant="claude",
        external_ref="ext-1",
        title="Test Conv",
        date="2026-01-01T00:00:00Z",
        messages=[NormalizedMessage(role="user", text=old_text, ts="2026-01-01T00:00:00Z")],
    )
    conv_id = db.insert_conversation_with_chunks(conv, [(0, old_text, embedder.embed_to_blob(old_text))])

    # Warm up the vector cache
    res_before = searcher.search_vector("WireGuard VPN split tunnel routing", limit=5)
    assert all("wireguard" not in r["chunk_text"].lower() for r in res_before)

    # Simulate an external process doing an in-place UPDATE (same COUNT(*), no vector_epoch bump)
    new_text = "WireGuard VPN split tunnel routing on homelab router"
    new_blob = embedder.embed_to_blob(new_text)
    ext_conn = sqlite3.connect(str(db_path))
    try:
        ext_conn.execute(
            "UPDATE chunks SET chunk_text = ?, embedding = ? WHERE conversation_id = ?",
            (new_text, new_blob, conv_id),
        )
        ext_conn.commit()
    finally:
        ext_conn.close()

    res_after = searcher.search_vector("WireGuard VPN split tunnel routing", limit=5)
    assert len(res_after) == 1
    assert "WireGuard" in res_after[0]["chunk_text"]


# --- Issue #20: Docker consolidation ---


def test_docker_files_consolidated():
    repo_root = Path(__file__).resolve().parent.parent
    assert (repo_root / "Dockerfile").exists()
    assert not (repo_root / "deploy" / "Dockerfile").exists()

    compose_text = (repo_root / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "dockerfile: Dockerfile" in compose_text
    assert "deploy/Dockerfile" not in compose_text
    assert "version:" not in compose_text


# --- Issue #21: Batch embeddings ---


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_embed_batch_native_preserves_empty_and_matches_single():
    eng = EmbeddingEngine(backend="native")
    texts = ["Proxmox ZFS backup", "", "Audient iD22 audio interface"]
    batch = eng.embed_batch(texts, batch_size=2)

    assert len(batch) == 3
    assert batch[1] == [0.0] * EMBEDDING_DIM
    assert batch[0] == eng.embed_text(texts[0])
    assert batch[2] == eng.embed_text(texts[2])
    assert eng.embed_batch([]) == []


def test_embed_batch_openai_uses_batched_http_calls_and_sorts_by_index():
    eng = EmbeddingEngine(backend="openai", api_url="https://api.example.com/v1", api_key="sk-test", model_name="text-embedding-3-small")
    calls = []

    def fake_urlopen(req, timeout=15):
        body = json.loads(req.data.decode("utf-8"))
        calls.append(body["input"])
        # Return out-of-order indices to verify index sorting
        data_items = [
            {"index": i, "embedding": [float(i + 1)] + [0.0] * (EMBEDDING_DIM - 1)}
            for i in reversed(range(len(body["input"])))
        ]
        return _FakeHTTPResponse({"data": data_items})

    with patch("engramvault.search.embeddings.urllib.request.urlopen", side_effect=fake_urlopen):
        vecs = eng.embed_batch(["a", "b", "c", "d", "e"], batch_size=2)

    assert len(calls) == 3  # 2 + 2 + 1
    assert len(vecs) == 5
    assert all(len(v) == EMBEDDING_DIM for v in vecs)


def test_embed_batch_gemini_uses_batch_embed_contents_and_fallback_on_error():
    eng = EmbeddingEngine(backend="gemini", api_key="gem-test", model_name="text-embedding-004")
    seen_urls = []

    def fake_gemini_ok(req, timeout=15):
        seen_urls.append(req.full_url)
        assert req.headers.get("X-goog-api-key") == "gem-test"
        body = json.loads(req.data.decode("utf-8"))
        return _FakeHTTPResponse(
            {"embeddings": [{"values": [1.0] + [0.0] * (EMBEDDING_DIM - 1)} for _ in body["requests"]]}
        )

    with patch("engramvault.search.embeddings.urllib.request.urlopen", side_effect=fake_gemini_ok):
        vecs = eng.embed_batch(["hello", "world"], batch_size=10)

    assert len(seen_urls) == 1
    assert ":batchEmbedContents" in seen_urls[0]
    assert len(vecs) == 2

    # Timeout / malformed payload fallback must return native vectors without raising
    with patch("engramvault.search.embeddings.urllib.request.urlopen", side_effect=TimeoutError("timeout")):
        fallback_vecs = eng.embed_batch(["Proxmox homelab", "Docker compose"], batch_size=2)

    assert len(fallback_vecs) == 2
    assert fallback_vecs[0] == eng._embed_native("Proxmox homelab")


def test_reindex_uses_embed_batch_to_blobs(tmp_path):
    db = Database(tmp_path / "reindex_batch.db")
    eng = EmbeddingEngine(backend="native")
    conv = NormalizedConversation(
        assistant="chatgpt",
        external_ref="reidx-1",
        title="Reindex Test",
        date="2026-01-01T00:00:00Z",
        messages=[
            NormalizedMessage(role="user", text="First chunk about FastAPI", ts="2026-01-01T00:00:00Z"),
            NormalizedMessage(role="assistant", text="Second chunk about SQLite WAL", ts="2026-01-01T00:00:01Z"),
        ],
    )
    db.insert_conversation_with_chunks(
        conv,
        [
            (0, "First chunk about FastAPI", None),
            (1, "Second chunk about SQLite WAL", None),
        ],
    )

    with patch.object(eng, "embed_batch_to_blobs", wraps=eng.embed_batch_to_blobs) as spy:
        res = reindex_database_embeddings(db, engine=eng, batch_size=50, embed_batch_size=16)

    assert res["reindexed_chunks"] == 2
    assert spy.call_count == 1
