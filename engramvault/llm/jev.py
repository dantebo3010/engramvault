"""
Optional System 1 Fast Decision Engine (TypeSafe Jev / OpenRouter `typesafe/jev-1.13`).

Provides typed, non-generative System 1 primitives (`Choice`, `Noul`, `Score`) for:
1. Query Routing & Category Classification (`route_query_decision`)
2. Batch Enrichment Gatekeeping (`evaluate_enrichment_gate`)
3. Post-Retrieval Chunk Reranking (`rerank_chunks`)

100% Optional with automatic Circuit-Breaker fallback to zero-latency local heuristics
when disabled (`jev_enabled=False`) or when offline / rate-limited.
"""

import os
from typing import Any, Dict, List, Optional

from engramvault.config import (
    JEV_API_KEY,
    JEV_BASE_URL,
    JEV_ENABLED,
    JEV_GATEKEEPER_THRESHOLD,
    JEV_MODEL,
    JEV_TIMEOUT,
)
from engramvault.db.engine import Database
from engramvault.llm.jev_client import call_jev_primitives
from engramvault.llm.jev_heuristics import (
    VALID_CATEGORIES,
    heuristic_enrichment_gate,
    heuristic_route_query_decision,
    normalize_jev_category,
    safe_float as _safe_float,
)


class JevSystemOneEngine:
    """System 1 Decision Engine (`Choice`, `Noul`, `Score`) with circuit-breaker local fallback."""

    def __init__(
        self,
        db: Optional[Database] = None,
        enabled: Optional[bool] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        threshold: Optional[float] = None,
        timeout_seconds: Optional[float] = None,
    ):
        self.db = db
        self._explicit_enabled = enabled
        self._explicit_api_key = api_key
        self._explicit_base_url = base_url
        self._explicit_model = model
        self._explicit_threshold = threshold
        self._explicit_timeout = timeout_seconds
        self.stats = {
            "calls_total": 0,
            "calls_succeeded": 0,
            "local_fallbacks": 0,
            "gatekeeper_accepted": 0,
            "gatekeeper_filtered": 0,
            "last_latency_ms": 0.0,
            "last_error": None,
        }

    def _resolve_enabled(self) -> bool:
        if self._explicit_enabled is not None:
            return bool(self._explicit_enabled)
        if self.db:
            raw_en = self.db.get_setting("jev_enabled", "")
            if raw_en != "":
                return raw_en.lower() in ("true", "1", "yes")
        return bool(JEV_ENABLED)

    def _resolve_float_setting(self, explicit_val: Optional[float], key: str, default: float) -> float:
        if explicit_val is not None:
            return float(explicit_val)
        if self.db:
            db_val = self.db.get_setting(key)
            if db_val:
                try:
                    return float(db_val)
                except ValueError:
                    pass
        return float(default)

    def _resolve_api_key(self) -> str:
        api_key = self._explicit_api_key or (self.db.get_setting("jev_api_key") if self.db else "") or JEV_API_KEY
        if not api_key and self.db:
            try:
                from engramvault.settings.manager import SettingsManager

                or_cfg = SettingsManager(self.db).get_provider_config("openrouter")
                if or_cfg and or_cfg.get("api_key"):
                    api_key = or_cfg["api_key"]
            except Exception:
                pass
        return api_key or os.getenv("OPENROUTER_API_KEY", "")

    def get_config(self) -> Dict[str, Any]:
        """Reads dynamic configuration from Database settings or environment fallbacks."""
        enabled = self._resolve_enabled()
        model = self._explicit_model or (self.db.get_setting("jev_model") if self.db else None) or JEV_MODEL
        base_url = (
            self._explicit_base_url
            or (self.db.get_setting("jev_base_url") if self.db else None)
            or JEV_BASE_URL
        ).rstrip("/")
        threshold = self._resolve_float_setting(self._explicit_threshold, "jev_threshold", JEV_GATEKEEPER_THRESHOLD)
        timeout = self._resolve_float_setting(self._explicit_timeout, "jev_timeout", JEV_TIMEOUT)
        api_key = self._resolve_api_key()

        return {
            "enabled": enabled,
            "model": model,
            "base_url": base_url,
            "api_key_configured": bool(api_key and api_key != "dummy"),
            "api_key": api_key,
            "threshold": float(threshold),
            "timeout": float(timeout),
        }

    def save_config(
        self,
        enabled: bool,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        threshold: Optional[float] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        self._explicit_enabled = enabled
        if self.db:
            self.db.set_setting("jev_enabled", "true" if enabled else "false")
        if model is not None:
            self._explicit_model = model.strip()
            if self.db:
                self.db.set_setting("jev_model", self._explicit_model)
        if base_url is not None:
            self._explicit_base_url = base_url.strip()
            if self.db:
                self.db.set_setting("jev_base_url", self._explicit_base_url)
        if api_key is not None and api_key.strip() and not api_key.startswith("***"):
            self._explicit_api_key = api_key.strip()
            if self.db:
                self.db.set_setting("jev_api_key", self._explicit_api_key)
        if threshold is not None:
            self._explicit_threshold = float(threshold)
            if self.db:
                self.db.set_setting("jev_threshold", str(self._explicit_threshold))
        if timeout is not None:
            self._explicit_timeout = float(timeout)
            if self.db:
                self.db.set_setting("jev_timeout", str(self._explicit_timeout))
        return self.get_status()

    def get_status(self) -> Dict[str, Any]:
        cfg = self.get_config()
        return {
            "enabled": cfg["enabled"],
            "active": bool(cfg["enabled"] and cfg["api_key_configured"]),
            "model": cfg["model"],
            "base_url": cfg["base_url"],
            "api_key_configured": cfg["api_key_configured"],
            "threshold": cfg["threshold"],
            "timeout": cfg["timeout"],
            "stats": dict(self.stats),
        }

    def _call_jev_primitives(self, state_text: str, questions_schema: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return call_jev_primitives(state_text, questions_schema, self.get_config(), self.stats)

    def route_query_decision(self, query: str) -> Dict[str, Any]:
        """Determines query execution mode, category filter, strict_owned_only, and is_decision_lookup."""
        schema = {
            "mode": {"type": "Choice", "options": ["extractive", "structured", "synthetic"]},
            "category": {"type": "Choice", "options": VALID_CATEGORIES},
            "strict_owned_only": {"type": "Noul", "question": "Owned personal inventory items only? 0.0 to 1.0"},
            "is_decision_lookup": {"type": "Noul", "question": "Past technical decisions? 0.0 to 1.0"},
        }
        remote = self._call_jev_primitives(query, schema)
        if remote and any(k in remote for k in ("mode", "category", "strict_owned_only", "is_decision_lookup")):
            mode = remote.get("mode")
            if mode not in ("extractive", "structured", "synthetic"):
                mode = "synthetic"
            return {
                "mode": mode,
                "category": normalize_jev_category(remote.get("category", "all")),
                "strict_owned_only": _safe_float(remote.get("strict_owned_only"), 0.5),
                "is_decision_lookup": _safe_float(remote.get("is_decision_lookup"), 0.2),
                "engine": "jev_system_1",
            }
        return heuristic_route_query_decision(query)

    def evaluate_enrichment_gate(self, conversation_snippet: str) -> Dict[str, Any]:
        """Evaluates whether a conversation contains durable facts or technical decisions."""
        threshold = self.get_config()["threshold"]
        schema = {
            "has_permanent_fact": {
                "type": "Noul",
                "question": "Does the user state ownership, purchase, or permanent configuration of hardware, audio gear, server, or software?",
            },
            "has_architectural_decision": {
                "type": "Noul",
                "question": "Is a lasting technical, architectural, or purchasing decision made between alternatives?",
            },
            "memory_score": {
                "type": "Score",
                "scale": ["ephemeral_debug_noise", "casual_chat", "useful_reference", "core_permanent_memory"],
                "instructions": "Rate the long-term personal knowledge value of this conversation.",
            },
        }
        remote = self._call_jev_primitives(conversation_snippet, schema)
        if remote and ("has_permanent_fact" in remote or "has_architectural_decision" in remote):
            p_fact = _safe_float(remote.get("has_permanent_fact"), 0.0)
            p_dec = _safe_float(remote.get("has_architectural_decision"), 0.0)
            m_score = _safe_float(remote.get("memory_score"), max(p_fact, p_dec))
            combined = max(p_fact, p_dec, m_score)
            should_enrich = combined >= threshold
            self.stats["gatekeeper_accepted" if should_enrich else "gatekeeper_filtered"] += 1
            return {
                "should_enrich": should_enrich,
                "has_permanent_fact": round(p_fact, 3),
                "has_architectural_decision": round(p_dec, 3),
                "confidence": round(combined, 3),
                "engine": "jev_system_1",
            }
        return heuristic_enrichment_gate(conversation_snippet)

    def rerank_chunks(self, query: str, hits: List[Dict[str, Any]], top_k: int = 8) -> List[Dict[str, Any]]:
        """Optionally re-scores top retrieved chunks using Jev `Score` primitive when enabled."""
        if not hits or len(hits) <= 2:
            return hits[:top_k]
        cfg = self.get_config()
        if not cfg["enabled"] or not cfg["api_key_configured"]:
            return hits[:top_k]

        candidates = hits[: min(len(hits), 12)]
        state_lines = [f"QUERY: {query}\n"]
        schema: Dict[str, Any] = {}
        for idx, h in enumerate(candidates):
            key = f"chunk_{idx}"
            snippet = (h.get("content") or "")[:300].replace("\n", " ")
            state_lines.append(f"[{key}] ({h.get('title', '')}): {snippet}")
            schema[key] = {
                "type": "Score",
                "scale": ["irrelevant", "tangential", "helpful", "directly_answers"],
            }

        remote = self._call_jev_primitives("\n".join(state_lines), schema)
        if not remote:
            return hits[:top_k]

        scored_hits = []
        for idx, h in enumerate(candidates):
            bonus = _safe_float(remote.get(f"chunk_{idx}"), 0.5)
            h_copy = dict(h)
            base_score = float(h_copy.get("rrf_score", h_copy.get("score", 0.5)))
            h_copy["jev_score"] = round(bonus, 3)
            h_copy["combined_score"] = base_score + (0.35 * bonus)
            scored_hits.append(h_copy)

        scored_hits.sort(key=lambda x: x["combined_score"], reverse=True)
        return scored_hits[:top_k]

    def evaluate_extracted_candidates(self, candidates: List[Dict[str, Any]]) -> List[str]:
        """
        Batch-validates heuristic candidates in a single System 1 call (`FACT | CLAIM | DECISION | NOISE`).
        Falls back to the candidate's original kind when Jev is disabled, offline, or times out.
        """
        default_types = [str(c.get("kind", "FACT")).upper() for c in candidates]
        if not candidates:
            return []
        cfg = self.get_config()
        if not cfg["enabled"] or not cfg["api_key_configured"]:
            return default_types

        batch = candidates[:15]
        state_lines = ["Validate extracted knowledge candidates (mark grammatical fragments or code as NOISE):"]
        schema: Dict[str, Any] = {}
        for idx, cand in enumerate(batch):
            key = f"cand_{idx}_type"
            summary = f"{cand.get('kind', 'FACT')}: {cand.get('subject', '')} -> {cand.get('predicate', '')}: {cand.get('object', '')}"
            state_lines.append(f"[{idx}] {summary[:200]}")
            schema[key] = {
                "type": "Choice",
                "options": ["FACT", "CLAIM", "DECISION", "NOISE"],
            }

        remote = self._call_jev_primitives("\n".join(state_lines), schema)
        if not remote or not isinstance(remote, dict):
            return default_types

        results: List[str] = []
        for idx, orig in enumerate(default_types):
            if idx >= 15:
                results.append(orig)
                continue
            val = str(remote.get(f"cand_{idx}_type", orig)).strip().upper()
            if val not in ("FACT", "CLAIM", "DECISION", "NOISE"):
                val = orig
            results.append(val)
        return results
