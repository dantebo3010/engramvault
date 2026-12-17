"""
Contradiction Detection Engine for EngramVault (Issues #34 & #14).

Provides fast, indexed (<2ms) conflict detection between incoming
claims/facts and existing active FACT statements or architectural DECISIONS.
"""

from typing import Any, Dict, List, Optional

from engramvault.db.engine import Database

TRUE_VALS = {"true", "1", "yes", "si", "sì", "attivo", "active", "enabled", "presente", "posseduto"}
FALSE_VALS = {"false", "0", "no", "disattivato", "spento", "venduto", "dismesso", "disabled", "assente"}

SINGLETON_PREDICATES = {
    "primary_db", "main_db", "database", "default_database",
    "version", "os", "operating_system", "architecture",
    "ip_address", "port", "primary_interface", "status",
    "model", "framework", "default_theme", "host",
}


def _is_bool_polarity_conflict(val1: str, val2: str) -> bool:
    v1 = val1.strip().lower()
    v2 = val2.strip().lower()
    return (v1 in TRUE_VALS and v2 in FALSE_VALS) or (v1 in FALSE_VALS and v2 in TRUE_VALS)


def _fetch_candidate_facts(db: Database, norm_subj: str) -> List[Dict[str, Any]]:
    """Fetches only active FACT statements matching `LOWER(subject) = ?` via index `idx_stmt_subject_lower`."""
    with db.get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, subject, predicate, object
            FROM statements
            WHERE statement_type = 'FACT' AND is_current = 1 AND LOWER(subject) = ?
            ORDER BY valid_from DESC
            LIMIT 50
            """,
            (norm_subj,),
        ).fetchall()
        return [dict(r) for r in rows]


def _fetch_candidate_decisions(db: Database, norm_subj: str, norm_pred: str) -> List[Dict[str, Any]]:
    """Fetches only relevant active decisions mentioning subject or predicate."""
    with db.get_connection() as conn:
        subj_like = f"%{norm_subj}%"
        pred_like = f"%{norm_pred}%"
        rows = conn.execute(
            """
            SELECT id, topic, decision_text, status
            FROM decisions
            WHERE status IN ('ADOPTED', 'EVALUATING', 'ABANDONED')
              AND (LOWER(topic) LIKE ? OR LOWER(decision_text) LIKE ? OR LOWER(topic) LIKE ?)
            ORDER BY decided_at DESC
            LIMIT 30
            """,
            (subj_like, subj_like, pred_like),
        ).fetchall()
        return [dict(r) for r in rows]


def _no_conflict() -> Dict[str, Any]:
    return {
        "has_conflict": False,
        "conflict_type": "NONE",
        "conflicting_id": None,
        "conflicting_type": None,
        "conflicting_summary": None,
        "explanation": "",
    }


def _check_fact_conflicts(
    active_facts: List[Dict[str, Any]],
    clean_subj: str,
    clean_pred: str,
    clean_obj: str,
) -> Optional[Dict[str, Any]]:
    norm_subj = clean_subj.lower()
    norm_pred = clean_pred.lower()
    norm_obj = clean_obj.lower()
    migration_kws = ("migrat", "sostituit", "aggiornat", "nuov", "next", "v2", "v3", "upgrade")

    for fact in active_facts:
        f_subj = (fact.get("subject") or "").strip().lower()
        f_pred = (fact.get("predicate") or "").strip().lower()
        f_obj = (fact.get("object") or "").strip()
        norm_f_obj = f_obj.lower()
        fact_id = fact.get("id")

        if f_subj != norm_subj or f_pred != norm_pred:
            continue

        summary = f"FACT: {fact.get('subject')} -> {fact.get('predicate')}: {f_obj}"
        if _is_bool_polarity_conflict(clean_obj, f_obj):
            return {
                "has_conflict": True,
                "conflict_type": "CONTRADICTION",
                "conflicting_id": fact_id,
                "conflicting_type": "FACT",
                "conflicting_summary": summary,
                "explanation": (
                    f"Polarità opposta su '{clean_subj}.{clean_pred}': "
                    f"esistente '{f_obj}' vs nuovo '{clean_obj}'."
                ),
            }

        if norm_obj != norm_f_obj:
            is_migration = any(kw in norm_obj or kw in norm_pred for kw in migration_kws)
            conflict_type = "SUPERSEDES" if is_migration else "CONTRADICTION"
            prefix = "Aggiornamento/migrazione" if is_migration else "Discrepanza di valore"
            return {
                "has_conflict": True,
                "conflict_type": conflict_type,
                "conflicting_id": fact_id,
                "conflicting_type": "FACT",
                "conflicting_summary": summary,
                "explanation": f"{prefix} su '{clean_subj}.{clean_pred}': esistente '{f_obj}' vs nuovo '{clean_obj}'.",
            }
    return None


def _check_decision_conflicts(
    active_decisions: List[Dict[str, Any]],
    clean_subj: str,
    clean_pred: str,
    clean_obj: str,
) -> Optional[Dict[str, Any]]:
    norm_subj = clean_subj.lower()
    norm_pred = clean_pred.lower()
    is_true_obj = clean_obj.lower() in TRUE_VALS
    neg_phrases = (f"scartato {norm_subj}", f"non {norm_subj}", f"abbandonato {norm_subj}")

    for dec in active_decisions:
        dec_status = (dec.get("status") or "").upper()
        topic = (dec.get("topic") or "").lower()
        d_text = (dec.get("decision_text") or "").lower()
        dec_id = dec.get("id")
        summary = f"[{dec_status}] {dec.get('topic')}: {dec.get('decision_text', '')[:80]}"

        if dec_status == "ABANDONED" and is_true_obj and (norm_subj in topic or norm_subj in d_text):
            return {
                "has_conflict": True,
                "conflict_type": "CONTRADICTION",
                "conflicting_id": dec_id,
                "conflicting_type": "DECISION",
                "conflicting_summary": summary,
                "explanation": (
                    f"La decisione architetturale #{dec_id} ha contrassegnato '{dec.get('topic')}' come ABANDONED, "
                    f"in contrasto con l'asserzione attiva di '{clean_subj}'."
                ),
            }

        if dec_status in ("ADOPTED", "EVALUATING"):
            subj_relevant = norm_subj in topic or (norm_pred in topic and norm_subj in d_text)
            if subj_relevant and any(neg in d_text for neg in neg_phrases):
                return {
                    "has_conflict": True,
                    "conflict_type": "CONTRADICTION",
                    "conflicting_id": dec_id,
                    "conflicting_type": "DECISION",
                    "conflicting_summary": summary,
                    "explanation": (
                        f"In contrasto con la decisione attiva #{dec_id} ({dec.get('topic')}): "
                        f"'{dec.get('decision_text', '')[:100]}'."
                    ),
                }
    return None


def detect_contradiction(
    db: Database,
    subject: str,
    predicate: str,
    object_value: str,
    statement_type: str = "CLAIM",
    entity_category: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Analyzes an incoming statement or claim against active FACTs and DECISIONs.
    Uses indexed SQL filtering on `LOWER(subject)` instead of scanning the full statements table.
    """
    clean_subj = (subject or "").strip()
    clean_pred = (predicate or "").strip()
    clean_obj = (object_value or "").strip()
    if not clean_subj or not clean_obj:
        return _no_conflict()

    active_facts = _fetch_candidate_facts(db, clean_subj.lower())
    fact_conflict = _check_fact_conflicts(active_facts, clean_subj, clean_pred, clean_obj)
    if fact_conflict:
        return fact_conflict

    active_decisions = _fetch_candidate_decisions(db, clean_subj.lower(), clean_pred.lower())
    dec_conflict = _check_decision_conflicts(active_decisions, clean_subj, clean_pred, clean_obj)
    if dec_conflict:
        return dec_conflict

    return _no_conflict()
