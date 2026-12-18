"""Tests for v2.21.0: #33 (LLM error visibility & enricher stop), OpenRouter provider, #34 (mode tooltips)."""

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from engramvault.adapters.base import NormalizedConversation, NormalizedMessage
from engramvault.db.engine import Database
from engramvault.knowledge.enricher import KnowledgeEnricher
from engramvault.knowledge.query_planner import QueryPlanner
from engramvault.llm.factory import detect_provider, get_llm_provider
from engramvault.llm.providers.openrouter import OpenRouterProvider
from engramvault.settings.manager import PROVIDER_DEFAULTS, SettingsManager
from engramvault.web.app import create_app


# --- Issue #33: LLM error visibility & Batch Enrich stop on 401/402/403 ---


def test_query_planner_exposes_llm_error_on_fallback(tmp_path):
    db = Database(tmp_path / "llm_err_query.db")
    fake_llm = MagicMock()
    fake_llm.provider_name = "deepseek"
    fake_llm.is_configured.return_value = True
    fake_llm.synthesize_answer.return_value = None
    fake_llm.provider_instance = MagicMock(last_error="HTTP 402: Insufficient Balance")

    planner = QueryPlanner(db, llm=fake_llm)
    res = planner.execute_synthetic("che scheda audio uso?", lang="it")

    assert res["mode"] == "synthetic (Local Rule-based Engine)"
    assert res["llm_error"] == "HTTP 402: Insufficient Balance"
    assert res["llm_provider"] == "deepseek"


def test_enricher_stops_batch_on_fatal_402_without_marking_enriched(tmp_path):
    db = Database(tmp_path / "llm_err_enrich.db")
    conv = NormalizedConversation(
        assistant="claude",
        external_ref="fatal-402-1",
        title="Test Billing Stop",
        date="2026-12-01T00:00:00Z",
        messages=[NormalizedMessage(role="user", text="Uso Proxmox VE sul mio server homelab", ts="2026-12-01T00:00:00Z")],
    )
    db.insert_conversation_with_chunks(conv, [(0, "Uso Proxmox VE sul mio server homelab", None)])

    fake_llm = MagicMock()
    fake_llm.model = "deepseek-chat"
    fake_llm.is_configured.return_value = True
    fake_llm.chat_completion.return_value = None
    fake_llm.provider_instance = MagicMock(last_error="HTTP 402: Insufficient Balance")

    enricher = KnowledgeEnricher(db, llm=fake_llm)
    status = enricher.run_batch(limit=5, delay=0.0)

    assert status["error"] is not None
    assert "402" in status["error"]
    assert status["processed"] == 0
    # Conversation must remain unenriched so it can be retried after topping up
    assert db.count_unenriched_conversations() == 1


# --- Native OpenRouter Provider ---


def test_openrouter_provider_factory_and_settings(tmp_path):
    assert "openrouter" in PROVIDER_DEFAULTS
    assert detect_provider("openrouter") == "openrouter"
    assert detect_provider(base_url="https://openrouter.ai/api/v1") == "openrouter"

    prov = get_llm_provider("openrouter", api_key="sk-or-test-key", model="deepseek/deepseek-chat-v3-0324")
    assert isinstance(prov, OpenRouterProvider)
    assert prov.provider_name == "openrouter"
    assert prov.is_configured() is True

    db = Database(tmp_path / "openrouter_settings.db")
    sm = SettingsManager(db)
    sm.update_settings(active_provider="openrouter", api_keys={"openrouter": "sk-or-v1-secret"})
    assert sm.get_active_provider() == "openrouter"
    assert sm.is_provider_configured("openrouter") is True

    class DummyResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"id": "deepseek/deepseek-chat-v3-0324"}, {"id": "google/gemini-2.5-flash"}]}

    with patch("engramvault.settings.manager.httpx.get", return_value=DummyResp()):
        res = sm.fetch_live_models("openrouter")
    assert res["status"] == "success"
    assert "deepseek/deepseek-chat-v3-0324" in res["models"]


# --- Issue #34: Query Mode Hover Tooltips ---


def test_query_mode_tooltips_rendered_in_en_and_it(tmp_path):
    app = create_app(db_path=tmp_path / "tooltips.db")
    client = TestClient(app)

    for lang in ("en", "it"):
        html = client.get(f"/?lang={lang}").text
        for mode in ("auto", "synthetic", "structured", "extractive"):
            assert f'aria-describedby="tip-mode-{mode}"' in html
            assert f'id="tip-mode-{mode}"' in html
            assert 'role="tooltip"' in html
