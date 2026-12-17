"""Agent context builder repository (/context endpoint)."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from engramvault.db.repositories.knowledge import KnowledgeRepository
from engramvault.db.repositories.search import KnowledgeSearchRepository


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_categories(categories: Optional[Any]) -> Optional[set[str]]:
    if not categories:
        return None
    if isinstance(categories, str):
        cat_list = [c.strip().lower() for c in categories.replace(";", ",").split(",") if c.strip()]
    elif isinstance(categories, (list, tuple, set)):
        cat_list = [str(c).strip().lower() for c in categories if str(c).strip()]
    else:
        cat_list = []
    return set(cat_list) if cat_list else None


def _filter_decisions_by_categories(
    decisions: List[Dict[str, Any]],
    clean_cats: Optional[set[str]],
) -> List[Dict[str, Any]]:
    if not clean_cats:
        return decisions
    matched = [
        d for d in decisions
        if any(c in d.get("topic", "").lower() or c in d.get("decision_text", "").lower() for c in clean_cats)
    ]
    return matched if matched else decisions


def _render_facts_markdown(facts: List[Dict[str, Any]]) -> List[str]:
    if not facts:
        return ["- _Nessun fatto verificato registrato come attivo nel Vault per questi criteri._"]

    by_cat: Dict[str, List[Dict[str, Any]]] = {}
    for f in facts:
        by_cat.setdefault(f.get("entity_category") or "general", []).append(f)

    lines: List[str] = []
    for cat, cat_facts in sorted(by_cat.items()):
        lines.append(f"### Category: `{cat}`")
        for s in cat_facts:
            pred = s.get("predicate", "owned_by_user")
            subj = s.get("subject", "")
            obj = s.get("object", "")
            if pred in ("owned_by_user", "uses", "prefers") and obj in ("true", "1", "yes"):
                lines.append(f"- **{subj}**")
            else:
                lines.append(f"- **{subj}** [{pred}]: {obj}")
        lines.append("")
    return lines


def _render_context_markdown(
    now_iso: str,
    clean_query: str,
    clean_cats: Optional[set[str]],
    facts: List[Dict[str, Any]],
    active_decisions: List[Dict[str, Any]],
) -> str:
    md_lines = [
        "# Profilo Utente & Contesto Homelab (EngramVault)",
        f"- **Generato il**: {now_iso[:19].replace('T', ' ')} UTC",
        f"- **Fatti Verificati Attivi**: {len(facts)}",
        f"- **Decisioni Attive**: {len(active_decisions)}",
    ]
    if clean_query:
        md_lines.append(f"- **Focus Semantico**: `{clean_query}`")
    if clean_cats:
        md_lines.append(f"- **Filtro Categorie**: `{', '.join(sorted(clean_cats))}`")

    md_lines.extend(["", "## 🖥️ Fatti Verificati & Inventario Attivo"])
    md_lines.extend(_render_facts_markdown(facts))

    md_lines.append("## 📐 Decisioni Tecniche & Architetturali Attive")
    if not active_decisions:
        md_lines.append("- _Nessuna decisione attiva registrata nel Vault per questi criteri._")
    else:
        for d in active_decisions:
            st = d.get("status", "ADOPTED")
            md_lines.append(f"- **[{st}] {d.get('topic', '')}**: {d.get('decision_text', '')}")

    return "\n".join(md_lines).strip()


class ContextRepository:
    """Builds compacted user/homelab context summaries for LLM prompt injection."""

    def __init__(self, knowledge: KnowledgeRepository, search: KnowledgeSearchRepository):
        self._knowledge = knowledge
        self._search = search

    def _backfill_facts(
        self,
        raw_facts: List[Dict[str, Any]],
        clean_cats: Optional[set[str]],
        max_facts: int,
    ) -> List[Dict[str, Any]]:
        if len(raw_facts) >= max_facts:
            return raw_facts[:max_facts]
        all_facts = self._knowledge.get_statements(
            statement_type="FACT",
            is_current=1,
            categories=list(clean_cats) if clean_cats else None,
            limit=max_facts * 2,
        )
        seen_ids = {f["id"] for f in raw_facts}
        for f in all_facts:
            if f["id"] not in seen_ids:
                raw_facts.append(f)
                if len(raw_facts) >= max_facts:
                    break
        return raw_facts[:max_facts]

    def _collect_active_decisions(
        self,
        clean_cats: Optional[set[str]],
        max_decisions: int,
    ) -> List[Dict[str, Any]]:
        all_decs = self._knowledge.get_decisions(limit=max_decisions * 2)
        active = [d for d in all_decs if d.get("status") in ("ADOPTED", "EVALUATING")]
        return _filter_decisions_by_categories(active, clean_cats)[:max_decisions]

    def _collect_query_context(
        self,
        clean_query: str,
        clean_cats: Optional[set[str]],
        max_facts: int,
        max_decisions: int,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        k_res = self._search.search(query=clean_query, limit=max_facts * 2)
        raw_facts = [
            s for s in k_res.get("statements", [])
            if s.get("statement_type") == "FACT" and s.get("is_current") == 1
        ]
        if clean_cats:
            raw_facts = [f for f in raw_facts if (f.get("entity_category") or "general").lower() in clean_cats]
        facts = self._backfill_facts(raw_facts, clean_cats, max_facts)

        raw_decisions = [
            d for d in k_res.get("decisions", [])
            if d.get("status") in ("ADOPTED", "EVALUATING")
        ]
        active_decisions = (
            raw_decisions[:max_decisions]
            if raw_decisions
            else self._collect_active_decisions(clean_cats, max_decisions)
        )
        return facts, active_decisions

    def build_agent_context(
        self,
        query: Optional[str] = None,
        categories: Optional[Any] = None,
        max_facts: int = 50,
        max_decisions: int = 20,
    ) -> Dict[str, Any]:
        """Builds a high-speed (<50ms), compacted user and homelab context summary."""
        now_iso = _utc_now_iso()
        clean_cats = _normalize_categories(categories)
        clean_query = (query or "").strip()

        if clean_query:
            facts, active_decisions = self._collect_query_context(
                clean_query, clean_cats, max_facts, max_decisions
            )
        else:
            facts = self._knowledge.get_statements(
                statement_type="FACT",
                is_current=1,
                categories=list(clean_cats) if clean_cats else None,
                limit=max_facts,
            )
            active_decisions = self._collect_active_decisions(clean_cats, max_decisions)

        return {
            "generated_at": now_iso,
            "query": clean_query or None,
            "categories": sorted(clean_cats) if clean_cats else None,
            "facts_count": len(facts),
            "decisions_count": len(active_decisions),
            "facts": facts,
            "decisions": active_decisions,
            "context_markdown": _render_context_markdown(
                now_iso, clean_query, clean_cats, facts, active_decisions
            ),
        }
