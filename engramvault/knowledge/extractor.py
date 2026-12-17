"""Heuristic knowledge extraction and multi-stage local category classification (Issue #13)."""

import math
import re
import uuid
from typing import Any, Dict, List, Optional

from engramvault.adapters.base import NormalizedConversation
from engramvault.db.engine import Database
from engramvault.db.models import DecisionRecord, StatementRecord
from engramvault.knowledge.taxonomy import (
    get_category_keywords,
    get_stop_exact_subjects,
)

# Backwards-compatible module-level aliases backed by configurable taxonomy (Issue #24)
CATEGORY_KEYWORDS: Dict[str, List[str]] = get_category_keywords()

_STOP_PREFIXES = (
    "di ", "del ", "dello ", "della ", "dei ", "degli ", "delle ",
    "da ", "dal ", "dallo ", "dalla ", "dai ", "dagli ", "dalle ",
    "in ", "nel ", "nello ", "nella ", "nei ", "negli ", "nelle ",
    "su ", "sul ", "sullo ", "sulla ", "sui ", "sugli ", "sulle ",
    "con ", "per ", "tra ", "fra ", "a ", "ad ",
    "mi ", "ti ", "si ", "ci ", "vi ", "ne ",
    "che ", "non ", "solo ", "adesso ", "ora ", "fino ", "appeso ", "abbonamento ",
)

_STOP_EXACT_SUBJECTS = get_stop_exact_subjects()

_CENTROID_CACHE: Dict[str, List[float]] = {}
_SHARED_NATIVE_EMBEDDER: Optional[Any] = None


def _get_native_embedder(embedder: Optional[Any] = None) -> Any:
    global _SHARED_NATIVE_EMBEDDER
    if embedder is not None:
        return embedder
    if _SHARED_NATIVE_EMBEDDER is None:
        from engramvault.search.embeddings import EmbeddingEngine
        _SHARED_NATIVE_EMBEDDER = EmbeddingEngine(backend="native")
    return _SHARED_NATIVE_EMBEDDER


def _get_category_centroids(embedder: Optional[Any] = None) -> Dict[str, List[float]]:
    global _CENTROID_CACHE
    if _CENTROID_CACHE:
        return _CENTROID_CACHE
    eng = _get_native_embedder(embedder)
    centroids: Dict[str, List[float]] = {}
    for cat, kws in get_category_keywords().items():
        seed_text = f"{cat.replace('_', ' ')} " + " ".join(kws)
        vec = eng.embed_text(seed_text)
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0:
            centroids[cat] = [x / norm for x in vec]
    _CENTROID_CACHE = centroids
    return centroids


def is_valid_entity_candidate(item: str) -> bool:
    """Returns True only if `item` looks like a genuine concrete entity rather than grammatical noise."""
    if not item:
        return False
    clean = item.strip(" \t\r\n.:;,!?")
    if len(clean) < 2 or len(clean) > 60:
        return False
    if any(ch in clean for ch in ('"', "'", "`", "\\", "/", "{", "}", "[", "]")):
        return False
    low = clean.lower()
    if low in get_stop_exact_subjects():
        return False
    if any(low.startswith(pref) for pref in _STOP_PREFIXES):
        return False
    if low.endswith((" e", " ed", " o", " di", " da", " in", " su", " per", " con")):
        return False
    return True


def is_valid_decision_candidate(dec_text: str) -> bool:
    """Rejects self-ingested test strings, unclosed quotes, or regex fragments in decisions."""
    if not dec_text:
        return False
    clean = dec_text.strip()
    if len(clean) < 6 or len(clean) > 300:
        return False
    if any(ch in clean for ch in ('"', "`", "\\b", "(?:", "{", "}")):
        return False
    low = clean.lower().strip(".:;,!? ")
    if low in ("usare x", "y", "x", "fare x", "usare y"):
        return False
    return True


def _strip_code_and_quotes(text: str) -> str:
    """Strips Markdown fenced code blocks, inline code, and quoted assignment lines before regex matching."""
    if not text:
        return ""
    # Remove fenced code blocks ```...```
    cleaned = re.sub(r"```[\s\S]*?```", " ", text)
    # Remove inline backtick code `...`
    cleaned = re.sub(r"`[^`\n]+`", " ", cleaned)
    # Remove lines containing quoted test assignments or escaped quotes
    out_lines = []
    for line in cleaned.splitlines():
        if '\\"' in line or re.match(r'^\s*[a-zA-Z0-9_]+\s*=\s*["\']', line):
            continue
        out_lines.append(line)
    return "\n".join(out_lines)


def guess_category(
    name: str,
    db: Optional[Database] = None,
    embedder: Optional[Any] = None,
) -> str:
    """
    Multi-stage local category classifier (Issue #13):
    1. Stage 1 (DB Entity Lookup — 0ms): reuse existing entity/token categories from DB (supports Open-World taxonomy).
    2. Stage 2 (Keyword Matching — 0ms): deterministic match against CATEGORY_KEYWORDS.
    3. Stage 3 (Centroid Embedding Similarity — <1ms, offline): cosine similarity against category centroids.
    """
    if not name or not name.strip():
        return "general"
    clean = name.strip()
    lower = clean.lower()

    # Stage 1: DB Entity Lookup (exact or sub-entity match)
    if db is not None:
        try:
            with db.get_connection() as conn:
                row = conn.execute(
                    "SELECT category FROM entities WHERE normalized_name = ? AND category != 'general' LIMIT 1",
                    (lower,),
                ).fetchone()
                if row and row["category"]:
                    return row["category"]

                # Check if any known non-general entity name (len >= 4) appears in `lower`
                tokens = [t for t in re.findall(r"[a-z0-9\-\.]{4,}", lower)]
                if tokens:
                    rows = conn.execute(
                        "SELECT normalized_name, category FROM entities WHERE category != 'general' AND LENGTH(normalized_name) >= 4"
                    ).fetchall()
                    for r in rows:
                        enorm = r["normalized_name"]
                        if enorm in lower or any(t == enorm for t in tokens):
                            return r["category"]
        except Exception:
            pass

    # Stage 2: Static Keyword Matching
    for cat, kws in get_category_keywords().items():
        if any(kw in lower for kw in kws):
            return cat

    # Stage 3: Semantic Centroid Matching (offline, <1ms)
    try:
        eng = _get_native_embedder(embedder)
        centroids = _get_category_centroids(eng)
        q_vec = eng.embed_text(lower)
        best_cat = "general"
        best_sim = 0.0
        for cat, c_vec in centroids.items():
            sim = float(sum(a * b for a, b in zip(q_vec, c_vec)))
            if sim > best_sim:
                best_sim = sim
                best_cat = cat
        if best_sim >= 0.22:
            return best_cat
    except Exception:
        pass

    return "general"


def split_items(item_list_str: str) -> List[str]:
    """Splits strings like 'TDK SA-X, Maxell XLII e Sony HF' into validated individual items."""
    normalized = re.sub(r"\s+(?:e|ed)\s+", ", ", item_list_str)
    raw_tokens = [t.strip() for t in normalized.split(",") if t.strip()]
    cleaned = []
    for token in raw_tokens:
        clean = re.sub(r"^(?:delle|dei|degli|un|uno|una|il|lo|la|l')\s+", "", token, flags=re.IGNORECASE).strip()
        clean = re.sub(r"\s+(?:collegat[oaie]|che\s+ho|per\s+tutte|invece\s+di)\b.*$", "", clean, flags=re.IGNORECASE).strip()
        clean = clean.strip(".:; ")
        if is_valid_entity_candidate(clean):
            cleaned.append(clean)
    return cleaned


class KnowledgeExtractor:
    def __init__(self, db: Database, jev: Optional[Any] = None):
        self.db = db
        self.jev = jev

    def extract_from_conversation(
        self,
        conv: NormalizedConversation,
        conv_id: str,
        message_records: List[Dict[str, Any]],
        start_msg_index: int = 0,
    ):
        """Extracts facts, claims, decisions and updates entities and timeline."""
        pending_candidates: List[Dict[str, Any]] = []

        for idx, msg in enumerate(message_records):
            if idx < start_msg_index:
                continue
            msg_id = msg["id"]
            role = msg["role"]
            raw_text = msg["content"]
            text = _strip_code_and_quotes(raw_text)
            if not text.strip():
                continue
            ts = msg["ts"] or conv.date

            if role == "user":
                self._collect_user_facts_and_decisions(text, ts, msg_id, conv_id, pending_candidates)
            elif role == "assistant":
                self._collect_assistant_claims(text, ts, msg_id, conv_id, pending_candidates)

        if not pending_candidates:
            return

        # Optional System 1 Jev batch validation to filter NOISE before DB insertion
        jev_engine = self.jev
        if jev_engine is None:
            from engramvault.llm.jev import JevSystemOneEngine
            jev_engine = JevSystemOneEngine(db=self.db)

        verdicts = jev_engine.evaluate_extracted_candidates(pending_candidates)

        seen_decisions = set()
        for cand, verdict in zip(pending_candidates, verdicts):
            if verdict == "NOISE":
                continue
            kind = cand["kind"]
            if kind == "FACT":
                self._register_ownership_fact(
                    item=cand["subject"],
                    owned=cand["owned"],
                    ts=cand["ts"],
                    msg_id=cand["msg_id"],
                    conv_id=cand["conv_id"],
                    notes=cand["notes"],
                )
            elif kind == "DECISION":
                dec_key = (cand["topic"].lower(), cand["decision_text"].lower())
                if dec_key in seen_decisions:
                    continue
                seen_decisions.add(dec_key)
                dec = DecisionRecord(
                    id=str(uuid.uuid4()),
                    topic=cand["topic"],
                    decision_text=cand["decision_text"],
                    status="ADOPTED",
                    decided_at=cand["ts"],
                    source_message_id=cand["msg_id"],
                    source_conversation_id=cand["conv_id"],
                )
                self.db.insert_decision(dec)
                if cand.get("promoted_item"):
                    self._register_ownership_fact(
                        item=cand["promoted_item"],
                        owned=True,
                        ts=cand["ts"],
                        msg_id=cand["msg_id"],
                        conv_id=cand["conv_id"],
                        notes="Scelto come principale",
                    )
            elif kind == "CLAIM":
                cat = guess_category(cand["subject"], db=self.db)
                entity_id = self.db.upsert_entity(cand["subject"], cat)
                stmt = StatementRecord(
                    id=str(uuid.uuid4()),
                    entity_id=entity_id,
                    statement_type="CLAIM",
                    subject=cand["subject"],
                    predicate=cand["predicate"],
                    object=cand["object"],
                    author="assistant",
                    confidence=0.85,
                    source_message_id=cand["msg_id"],
                    source_conversation_id=cand["conv_id"],
                    valid_from=cand["ts"],
                    is_current=1,
                    notes="Affermazione tecnica dell'assistente",
                )
                self.db.insert_statement(stmt)

    def _register_ownership_fact(
        self,
        item: str,
        owned: bool,
        ts: str,
        msg_id: str,
        conv_id: str,
        notes: str = "Dichiarato dall'utente",
    ):
        if not is_valid_entity_candidate(item):
            return
        category = guess_category(item, db=self.db)
        entity_id = self.db.upsert_entity(item, category)

        # Invalidate previous ownership states if selling or changing
        prev_stmts = self.db.get_statements(entity_id=entity_id, predicate="owned_by_user", is_current=1)
        supersedes_id = None
        if prev_stmts:
            target_val = "true" if owned else "false"
            if any(p.get("object") == target_val for p in prev_stmts):
                return
            for prev in prev_stmts:
                self.db.invalidate_statement(prev["id"], valid_until=ts)
                supersedes_id = prev["id"]

        stmt = StatementRecord(
            id=str(uuid.uuid4()),
            entity_id=entity_id,
            statement_type="FACT",
            subject=item,
            predicate="owned_by_user",
            object="true" if owned else "false",
            author="user",
            confidence=1.0,
            source_message_id=msg_id,
            source_conversation_id=conv_id,
            valid_from=ts,
            valid_until=None,
            is_current=1 if owned else 0,
            supersedes_id=supersedes_id,
            notes=notes,
        )
        self.db.insert_statement(stmt)

    def _collect_user_facts_and_decisions(
        self,
        text: str,
        ts: str,
        msg_id: str,
        conv_id: str,
        out: List[Dict[str, Any]],
    ):
        # 1. Ownership: positive lists (e.g. "Ho queste audiocassette: TDK SA-X, Maxell XLII e Sony HF.")
        match_lists = re.search(
            r"\b(?:ho queste audiocassette|possiedo le seguenti audiocassette|ho questi nastri)[:\s]+([^.]+)",
            text,
            re.IGNORECASE,
        )
        if match_lists:
            items_str = match_lists.group(1)
            for item in split_items(items_str):
                out.append(
                    {
                        "kind": "FACT",
                        "subject": item,
                        "predicate": "owned_by_user",
                        "object": "true",
                        "owned": True,
                        "ts": ts,
                        "msg_id": msg_id,
                        "conv_id": conv_id,
                        "notes": "Dichiarato dall'utente",
                    }
                )

        # Positive singles — note: bare 'uso' removed because 'uso' in Italian is a common noun ("per uso personale", "in uso")
        pos_singles = re.finditer(
            r"\b(?:nel mio setup ho|possiedo|ho comprato|ho acquistato)\s+(?:il|lo|la|l'|un|una|delle|dei)?\s*([A-Za-z0-9\-\s\+]{2,35}?)(?=[,.\n]| e |\bma\b|$)",
            text,
            re.IGNORECASE,
        )
        for m in pos_singles:
            raw_item = m.group(1).strip()
            for item in split_items(raw_item):
                out.append(
                    {
                        "kind": "FACT",
                        "subject": item,
                        "predicate": "owned_by_user",
                        "object": "true",
                        "owned": True,
                        "ts": ts,
                        "msg_id": msg_id,
                        "conv_id": conv_id,
                        "notes": "Dichiarato dall'utente",
                    }
                )

        # 2. Ownership: negative (selling / discarding)
        neg_matches = re.finditer(
            r"\b(?:ho venduto|venduta|dismesso|non uso più|non ho più)\s+(?:il|lo|la|l'|un|una)?\s*([A-Za-z0-9\-\s\+]{2,30}?)(?=[,.\n]| e |\bma\b|$)",
            text,
            re.IGNORECASE,
        )
        for m in neg_matches:
            raw_item = m.group(1).strip()
            for item in split_items(raw_item):
                out.append(
                    {
                        "kind": "FACT",
                        "subject": item,
                        "predicate": "owned_by_user",
                        "object": "false",
                        "owned": False,
                        "ts": ts,
                        "msg_id": msg_id,
                        "conv_id": conv_id,
                        "notes": "Oggetto venduto/dismesso",
                    }
                )

        # 3. Decisions
        decision_patterns = [
            re.compile(r"\b(?:ho deciso di|alla fine ho scelto di|alla fine scelgo|ho preferito)\s+([^.\n]+)", re.IGNORECASE),
            re.compile(r"\b(?:per il progetto|riguardo a)\s+([^,\.\n]{3,40})\s+(?:ho optato per|faccio|ho deciso di usare)\s+([^.\n]+)", re.IGNORECASE),
            re.compile(r"\b(?:alla fine non compro|ho scartato)\s+([^.\n]+)", re.IGNORECASE),
        ]

        for pattern in decision_patterns:
            for match in pattern.finditer(text):
                groups = [g.strip() for g in match.groups() if g]
                if not groups:
                    continue

                topic = "Decisione Personale"
                dec_text = groups[0]
                if len(groups) >= 2:
                    topic = groups[0]
                    dec_text = groups[1]

                if not is_valid_decision_candidate(dec_text):
                    continue

                promoted_item = None
                opt_match = re.search(r"usare\s+(?:la|il|l')?\s*([A-Za-z0-9\-\s]{2,20})\s+come", dec_text, re.IGNORECASE)
                if opt_match:
                    cand_item = opt_match.group(1).strip()
                    if is_valid_entity_candidate(cand_item):
                        promoted_item = cand_item

                out.append(
                    {
                        "kind": "DECISION",
                        "subject": topic,
                        "predicate": "decided",
                        "object": dec_text,
                        "topic": topic,
                        "decision_text": dec_text,
                        "promoted_item": promoted_item,
                        "ts": ts,
                        "msg_id": msg_id,
                        "conv_id": conv_id,
                    }
                )

    def _collect_assistant_claims(
        self,
        text: str,
        ts: str,
        msg_id: str,
        conv_id: str,
        out: List[Dict[str, Any]],
    ):
        claim_patterns = [
            (
                r"\b(TDK\s+[A-Za-z0-9\-]+|Maxell\s+[A-Za-z0-9\-]+|Sony\s+[A-Za-z0-9\-]+)\b.*?(\b(?:adatta|ottima|ideale|migliore|consigliata|saturazione|headroom|distorsione|normale|cromo)\b[^\.\n]+)",
                "suitable_for",
            ),
            (
                r"\b(Zen\s+Go|Audient\s+iD\d+|Nakamichi\s+[A-Za-z0-9\-]+)\b.*?(\b(?:convertitori|preamplificatori|affidabilità|driver|testine|bias)\b[^\.\n]+)",
                "hardware_quality",
            ),
        ]

        for pat_str, pred in claim_patterns:
            matches = re.finditer(pat_str, text, re.IGNORECASE)
            for m in matches:
                subject = m.group(1).strip()
                claim_obj = m.group(2).strip()
                if is_valid_entity_candidate(subject):
                    out.append(
                        {
                            "kind": "CLAIM",
                            "subject": subject,
                            "predicate": pred,
                            "object": claim_obj,
                            "ts": ts,
                            "msg_id": msg_id,
                            "conv_id": conv_id,
                        }
                    )
