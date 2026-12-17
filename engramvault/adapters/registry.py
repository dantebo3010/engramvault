import json
import zipfile
from pathlib import Path
from typing import List, Union
from engramvault.adapters.base import NormalizedConversation, NormalizedMessage, format_iso_timestamp
from engramvault.adapters.antigravity import parse_antigravity
from engramvault.adapters.chatgpt import parse_chatgpt
from engramvault.adapters.claude import parse_claude
from engramvault.adapters.claude_code import parse_claude_code
from engramvault.adapters.gemini import parse_gemini
from engramvault.adapters.markdown import parse_markdown


def _is_antigravity_jsonl(file_content_prefix: str) -> bool:
    """Checks whether the beginning of a JSONL file matches Antigravity format."""
    return (
        '"USER_INPUT"' in file_content_prefix
        or '"PLANNER_RESPONSE"' in file_content_prefix
        or '"step_index"' in file_content_prefix
    )


def _detect_jsonl_provider(path: Path) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            if _is_antigravity_jsonl(f.read(4096)):
                return "antigravity"
    except Exception:
        pass
    return "claude_code"


def _detect_directory_provider(path: Path) -> str:
    if (path / "conversation_summaries.db").exists() or (path / "brain").is_dir():
        return "antigravity"
    jsonl_files = list(path.glob("**/*.jsonl"))
    if jsonl_files:
        return _detect_jsonl_provider(jsonl_files[0])
    if list(path.glob("**/*.md")):
        return "markdown"
    return "unknown"


def _detect_zip_provider(path: Path) -> str:
    try:
        with zipfile.ZipFile(path, "r") as z:
            names = z.namelist()
            if any("brain/" in n or "conversation_summaries.db" in n for n in names):
                return "antigravity"
            jsonl_entries = [n for n in names if n.endswith(".jsonl")]
            if jsonl_entries:
                with z.open(jsonl_entries[0]) as f:
                    prefix = f.read(4096).decode("utf-8", errors="ignore")
                    return "antigravity" if _is_antigravity_jsonl(prefix) else "claude_code"
            conv_entries = [n for n in names if n.endswith("conversations.json")]
            if conv_entries:
                for n in conv_entries:
                    with z.open(n) as f:
                        prefix = f.read(4096).decode("utf-8", errors="ignore")
                        if '"mapping"' in prefix:
                            return "chatgpt"
                        if '"chat_messages"' in prefix:
                            return "claude"
                return "chatgpt"
    except Exception:
        return "unknown"
    return "unknown"


def _detect_json_provider(path: Path) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            prefix = f.read(4096)
    except Exception:
        return "unknown"
    if '"mapping"' in prefix:
        return "chatgpt"
    if '"chat_messages"' in prefix or ('"uuid"' in prefix and '"sender"' in prefix):
        return "claude"
    if '"assistant"' in prefix and '"external_ref"' in prefix:
        return "normalized"
    if "gemini" in path.name.lower() or "takeout" in path.name.lower():
        return "gemini"
    return "unknown"


def detect_provider(path: Path) -> str:
    """Detects provider type from file or directory structure."""
    if path.is_dir():
        return _detect_directory_provider(path)

    suffix = path.suffix.lower()
    if suffix in (".md", ".markdown"):
        return "markdown"
    if suffix == ".jsonl":
        return _detect_jsonl_provider(path)
    if suffix == ".zip":
        return _detect_zip_provider(path)
    if suffix == ".json":
        return _detect_json_provider(path)
    return "unknown"


def parse_normalized_json(source: Union[str, Path]) -> List[NormalizedConversation]:
    """Parses already normalized conversation JSON file."""
    with open(source, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        return []

    results = []
    for item in data:
        messages = []
        for m in item.get("messages", []):
            messages.append(NormalizedMessage(
                role=m.get("role", "user"),
                text=m.get("text") or m.get("content") or "",
                ts=format_iso_timestamp(m.get("ts")),
                metadata=m.get("metadata", {})
            ))
        results.append(NormalizedConversation(
            assistant=item.get("assistant", "unknown"),
            title=item.get("title", "Senza titolo"),
            date=format_iso_timestamp(item.get("date")),
            external_ref=item.get("external_ref", ""),
            messages=messages,
            metadata=item.get("metadata", {})
        ))
    return results


def parse_source(source: Union[str, Path], provider: str = "auto") -> List[NormalizedConversation]:
    """Universal dispatcher for importing conversations from any provider."""
    p = Path(source)
    if not p.exists():
        raise FileNotFoundError(f"Percorso non trovato: {source}")

    if provider == "auto" or not provider:
        provider = detect_provider(p)

    if provider == "antigravity":
        return parse_antigravity(p)
    elif provider == "chatgpt":
        return parse_chatgpt(p)
    elif provider == "claude":
        return parse_claude(p)
    elif provider == "claude_code":
        return parse_claude_code(p)
    elif provider == "gemini":
        return parse_gemini(p)
    elif provider == "markdown":
        return parse_markdown(p)
    elif provider == "normalized":
        return parse_normalized_json(p)
    else:
        # Try all parsers gracefully
        for parser in (parse_normalized_json, parse_antigravity, parse_chatgpt, parse_claude, parse_claude_code, parse_gemini, parse_markdown):
            try:
                res = parser(p)
                if res:
                    return res
            except Exception:
                continue

    return []
