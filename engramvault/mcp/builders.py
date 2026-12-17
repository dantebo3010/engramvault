"""Response formatters for Agent Search and Conversation Transcripts."""

import time
from typing import Any, Dict, Optional

from engramvault.db.engine import Database
from engramvault.knowledge.query_planner import QueryPlanner


def _collect_search_entity_ids(db: Database, statements: list, query: str) -> list:
    entity_ids = list({s["entity_id"] for s in statements if s.get("entity_id")})
    with db.get_connection() as conn:
        q_clean = query.strip()
        matching_entities = conn.execute(
            "SELECT id FROM entities WHERE name LIKE ? OR ? LIKE '%' || normalized_name || '%' LIMIT 5",
            (f"%{q_clean}%", q_clean.lower()),
        ).fetchall()
        for me in matching_entities:
            if me["id"] not in entity_ids:
                entity_ids.append(me["id"])
    return entity_ids


def _format_statements_brief(statements: list) -> list:
    if not statements:
        return []
    lines = [f"### 1. Fatti & Claims Rilevanti ({len(statements)})"]
    for s in statements:
        st_type = s.get("statement_type", "FACT")
        cat = s.get("entity_category") or "generale"
        src_title = s.get("conversation_title") or "Manuale / Curation"
        src_prov = (s.get("conversation_provider") or "user").upper()
        dt = (s.get("valid_from") or "")[:10]
        conv_id = s.get("source_conversation_id")
        conv_ref = f" (`conv_id`: `{conv_id}`)" if conv_id else ""
        lines.append(
            f"- **[{st_type}] {s.get('subject', '')}** (`{cat}`) $\\rightarrow$ `{s.get('predicate', '')}`: "
            f"**{s.get('object', '')}** — *Fonte: {src_prov} in \"{src_title}\" ({dt}){conv_ref}*"
        )
    lines.append("")
    return lines


def _format_relations_brief(relations: list) -> list:
    if not relations:
        return []
    lines = [f"### 2. Relazioni Semantiche nel Knowledge Graph ({len(relations)})"]
    for r in relations:
        lines.append(
            f"- **{r.get('from_name', '')}** (`{r.get('from_category', '')}`) "
            f"$\\xrightarrow{{\\text{{{r.get('relation_type', '')}}}}}$ "
            f"**{r.get('to_name', '')}** (`{r.get('to_category', '')}`)"
        )
    lines.append("")
    return lines


def _format_decisions_brief(decisions: list) -> list:
    if not decisions:
        return []
    lines = [f"### 2. Decisioni Storiche ({len(decisions)})"]
    for d in decisions:
        dt = (d.get("decided_at") or "")[:10]
        status = d.get("status", "ADOPTED")
        conv_id = d.get("source_conversation_id")
        conv_ref = f" (`conv_id`: `{conv_id}`)" if conv_id else ""
        lines.append(f"- **[{status}] {d['topic']}** ({dt}): {d['decision_text']}{conv_ref}")
    lines.append("")
    return lines


def _format_conversations_and_chunks_brief(conversations: list, chunks: list) -> list:
    lines = []
    if conversations:
        lines.append(f"### 3. Conversazioni con Titolo Corrispondente ({len(conversations)})")
        for c in conversations:
            dt = (c.get("created_at") or "")[:10]
            prov = (c.get("provider") or "chat").upper()
            lines.append(f"- **{c['title']}** ({prov}, {dt}) — `conversation_id`: `{c['id']}`")
        lines.append("")

    if chunks:
        lines.append(f"### 4. Estratti Diretti dalle Conversazioni ({len(chunks)})")
        for idx, ch in enumerate(chunks, 1):
            dt = (ch.get("created_at") or "")[:10]
            prov = (ch.get("provider") or "chat").upper()
            title = ch.get("conv_title") or "Conversazione"
            cid = ch.get("conversation_id")
            snippet = (ch.get("chunk_text") or "").strip().replace("\n", " ")
            if len(snippet) > 420:
                snippet = snippet[:420] + "..."
            lines.append(f"{idx}. **[{prov} — {dt}] {title}** (`conversation_id`: `{cid}`)\n   > {snippet}")
        lines.append("")
    return lines


def build_agent_search_response(
    db: Database,
    planner: QueryPlanner,
    query: str,
    limit: int = 10,
    category: Optional[str] = None,
    provider: Optional[str] = None,
    base_url: str = "http://localhost:8080",
) -> Dict[str, Any]:
    """Executes a fast hybrid search across Knowledge Layer + FTS5/Vector Chunks and formats an LLM brief."""
    t0 = time.time()
    k_res = db.search_knowledge(query=query, limit=limit, category=category, provider=provider)
    chunks = planner.searcher.hybrid_search(query=query, limit=limit, provider=provider)

    for c in chunks:
        cid = c.get("conversation_id")
        c["web_url"] = f"{base_url}/?conv={cid}" if cid else base_url

    statements = k_res["statements"]
    decisions = k_res["decisions"]
    conversations = k_res["conversations"]

    entity_ids = _collect_search_entity_ids(db, statements, query)
    relations = db.find_related_entities(entity_ids, limit=12) if entity_ids else []

    md_lines = [f"## 🧠 EngramVault — Risultati per: `{query}`\n"]
    md_lines.extend(_format_statements_brief(statements))
    md_lines.extend(_format_relations_brief(relations))
    md_lines.extend(_format_decisions_brief(decisions))
    md_lines.extend(_format_conversations_and_chunks_brief(conversations, chunks))

    if not (statements or decisions or conversations or chunks):
        md_lines.append("_Nessun risultato specifico trovato nel Vault per questa query._")

    elapsed_ms = int((time.time() - t0) * 1000)
    return {
        "query": query,
        "elapsed_ms": elapsed_ms,
        "counts": {
            "statements": len(statements),
            "relations": len(relations),
            "decisions": len(decisions),
            "matching_conversations": len(conversations),
            "message_chunks": len(chunks),
        },
        "statements": statements,
        "relations": relations,
        "decisions": decisions,
        "matching_conversations": conversations,
        "message_chunks": chunks,
        "markdown_brief": "\n".join(md_lines),
    }


def build_agent_conversation_response(
    db: Database,
    conv_id: str,
    max_messages: int = 40,
    base_url: str = "http://localhost:8080",
) -> Optional[Dict[str, Any]]:
    """Fetches a full conversation plus its extracted knowledge and formats an agent-readable transcript."""
    conv = db.get_conversation(conv_id)
    if not conv:
        return None

    knowledge = db.get_conversation_knowledge(conv_id)
    messages = conv.get("messages", [])
    total_messages = len(messages)
    sliced_messages = messages[:max_messages] if max_messages > 0 else messages

    md_lines = [
        f"## 💬 Conversazione: {conv.get('title')}",
        f"- **ID**: `{conv.get('id')}`",
        f"- **Provider**: `{(conv.get('provider') or '').upper()}`",
        f"- **Data**: `{(conv.get('created_at') or '')[:19]}`",
        f"- **Messaggi Totali**: {total_messages} (mostrati: {len(sliced_messages)})",
        f"- **Link Web**: {base_url}/?conv={conv.get('id')}\n",
    ]

    if knowledge["statements"]:
        md_lines.append("### Fatti e Claims Estratti da questa Chat:")
        for s in knowledge["statements"]:
            md_lines.append(f"- **[{s['statement_type']}] {s['subject']}** $\\rightarrow$ `{s['predicate']}`: {s['object']}")
        md_lines.append("")

    if knowledge["decisions"]:
        md_lines.append("### Decisioni Estratte da questa Chat:")
        for d in knowledge["decisions"]:
            md_lines.append(f"- **[{d['status']}] {d['topic']}**: {d['decision_text']}")
        md_lines.append("")

    md_lines.append("### Trascrizione Messaggi:")
    for m in sliced_messages:
        role = (m.get("role") or "user").upper()
        content = (m.get("content") or "").strip()
        if len(content) > 1500:
            content = content[:1500] + "\n...[messaggio troncato]..."
        md_lines.append(f"#### [{role}]\n{content}\n")

    return {
        "conversation": {
            "id": conv.get("id"),
            "title": conv.get("title"),
            "provider": conv.get("provider"),
            "created_at": conv.get("created_at"),
            "total_messages": total_messages,
            "web_url": f"{base_url}/?conv={conv.get('id')}",
        },
        "knowledge": knowledge,
        "messages": sliced_messages,
        "markdown_transcript": "\n".join(md_lines),
    }
