import json
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from engramvault.adapters.base import NormalizedConversation, NormalizedMessage, format_iso_timestamp


def _load_claude_raw_data(source: Union[str, Path, bytes, List[Dict[str, Any]]]) -> Optional[Any]:
    if isinstance(source, list):
        return source
    if isinstance(source, bytes):
        return json.loads(source.decode("utf-8"))
    if not isinstance(source, (str, Path)):
        return None

    p = Path(source)
    if not p.is_file():
        return None

    suffix = p.suffix.lower()
    if suffix == ".json":
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    if suffix == ".zip":
        with zipfile.ZipFile(p, "r") as z:
            for name in z.namelist():
                if name.endswith("conversations.json"):
                    with z.open(name) as f:
                        return json.load(f)
    return None


def _extract_claude_text(raw_text: Any) -> str:
    if isinstance(raw_text, list):
        parts = []
        for block in raw_text:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts).strip()
    return str(raw_text or "").strip()


def _parse_claude_messages(chat_messages: List[Dict[str, Any]]) -> List[NormalizedMessage]:
    role_map = {"human": "user", "user": "user", "assistant": "assistant"}
    messages: List[NormalizedMessage] = []
    for m in chat_messages:
        role = role_map.get(m.get("sender") or m.get("role"))
        if not role:
            continue
        text = _extract_claude_text(m.get("text") or m.get("content") or "")
        if not text:
            continue
        ts = format_iso_timestamp(m.get("created_at") or m.get("ts"))
        messages.append(
            NormalizedMessage(
                role=role,
                text=text,
                ts=ts,
                metadata={"original_message_id": m.get("uuid")},
            )
        )
    return messages


def parse_claude(source: Union[str, Path, bytes, List[Dict[str, Any]]]) -> List[NormalizedConversation]:
    """Parses a Claude Web export (JSON or ZIP)."""
    raw_data = _load_claude_raw_data(source)
    if not raw_data or not isinstance(raw_data, list):
        return []

    conversations: List[NormalizedConversation] = []
    for item in raw_data:
        chat_messages = item.get("chat_messages") or item.get("messages") or []
        messages = _parse_claude_messages(chat_messages)
        if not messages:
            continue

        conversations.append(
            NormalizedConversation(
                assistant="claude",
                title=item.get("name") or item.get("title") or "Senza titolo",
                date=format_iso_timestamp(item.get("created_at") or item.get("updated_at")),
                external_ref=item.get("uuid") or item.get("id") or "",
                messages=messages,
                metadata={"account_id": item.get("account_id")},
            )
        )

    return conversations
