import json
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from engramvault.adapters.base import NormalizedConversation, NormalizedMessage, format_iso_timestamp


def _load_gemini_raw_data(source: Union[str, Path, bytes, List[Dict[str, Any]]]) -> Optional[Any]:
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
                if name.endswith(".json") and not name.startswith("__MACOSX"):
                    with z.open(name) as f:
                        try:
                            loaded = json.load(f)
                            if isinstance(loaded, list):
                                return loaded
                        except Exception:
                            continue
    return None


def _parse_gemini_turns(m_list: List[Dict[str, Any]]) -> List[NormalizedMessage]:
    messages: List[NormalizedMessage] = []
    for m in m_list:
        role = m.get("role") or m.get("author")
        if role in ("model", "assistant", "gemini"):
            role = "assistant"
        elif role in ("user", "human"):
            role = "user"
        else:
            continue

        text = m.get("text") or m.get("content") or ""
        if text.strip():
            messages.append(
                NormalizedMessage(
                    role=role,
                    text=text.strip(),
                    ts=format_iso_timestamp(m.get("ts") or m.get("time")),
                )
            )
    return messages


def _parse_gemini_takeout_item(item: Dict[str, Any], date_val: Any) -> List[NormalizedMessage]:
    messages: List[NormalizedMessage] = []
    prompt_text = item.get("title", "")
    if prompt_text.startswith("Ha richiesto: ") or prompt_text.startswith("Prompt: "):
        prompt_text = prompt_text.split(": ", 1)[-1]
    if prompt_text:
        messages.append(NormalizedMessage(role="user", text=prompt_text, ts=format_iso_timestamp(date_val)))
    description = item.get("description")
    if description:
        messages.append(NormalizedMessage(role="assistant", text=description, ts=format_iso_timestamp(date_val)))
    return messages


def parse_gemini(source: Union[str, Path, bytes, List[Dict[str, Any]]]) -> List[NormalizedConversation]:
    """Parses Gemini exports (JSON, ZIP, or Takeout activity)."""
    raw_data = _load_gemini_raw_data(source)
    if not raw_data or not isinstance(raw_data, list):
        return []

    conversations: List[NormalizedConversation] = []
    for idx, item in enumerate(raw_data):
        title = item.get("title") or item.get("name") or f"Conversazione Gemini #{idx + 1}"
        date_val = item.get("date") or item.get("time") or item.get("create_time") or item.get("created_at")
        conv_id = item.get("external_ref") or item.get("id") or f"gemini_{idx}"

        m_list = item.get("messages") or item.get("turns") or []
        if m_list:
            messages = _parse_gemini_turns(m_list)
        elif "header" in item and "title" in item:
            messages = _parse_gemini_takeout_item(item, date_val)
        else:
            messages = []

        if messages:
            conversations.append(
                NormalizedConversation(
                    assistant="gemini",
                    title=title,
                    date=format_iso_timestamp(date_val),
                    external_ref=str(conv_id),
                    messages=messages,
                    metadata={"source": "gemini_export"},
                )
            )

    return conversations
