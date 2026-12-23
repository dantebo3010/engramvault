from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from typing import List, Dict, Any, Optional


@dataclass
class NormalizedMessage:
    role: str  # "user" or "assistant"
    text: str
    ts: str = ""  # ISO 8601 string
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "text": self.text,
            "ts": self.ts,
            "metadata": self.metadata,
        }


@dataclass
class NormalizedConversation:
    assistant: str  # "chatgpt", "claude", "claude_code", "gemini", "markdown"
    title: str
    date: str  # ISO 8601 string
    external_ref: str
    messages: List[NormalizedMessage] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def compute_hash(self) -> str:
        """Computes a deterministic SHA256 hash for content-based deduplication."""
        hasher = hashlib.sha256()
        hasher.update(self.assistant.encode("utf-8"))
        hasher.update(self.external_ref.encode("utf-8"))
        hasher.update(self.title.encode("utf-8"))
        for msg in self.messages:
            hasher.update(msg.role.encode("utf-8"))
            hasher.update(msg.text.strip().encode("utf-8"))
        return hasher.hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "assistant": self.assistant,
            "title": self.title,
            "date": self.date,
            "external_ref": self.external_ref,
            "messages": [m.to_dict() for m in self.messages],
            "metadata": self.metadata,
            "content_hash": self.compute_hash(),
        }


def format_iso_timestamp(ts: Optional[float | int | str]) -> str:
    """Helper to convert unix timestamp or string to clean UTC ISO8601 string."""
    if not ts:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    if isinstance(ts, str):
        try:
            # check if it is numeric string
            f = float(ts)
            return datetime.fromtimestamp(f, tz=timezone.utc).isoformat()
        except ValueError:
            return ts
    return datetime.now(timezone.utc).isoformat()


MAX_ZIP_TOTAL_BYTES = 512 * 1024 * 1024
MAX_ZIP_MEMBERS = 10_000
MAX_ZIP_RATIO = 100


def safe_extract_zip(
    zf: Any,
    target_dir: Any,
    *,
    max_total_bytes: int = MAX_ZIP_TOTAL_BYTES,
    max_members: int = MAX_ZIP_MEMBERS,
    max_ratio: float = MAX_ZIP_RATIO,
) -> None:
    """Safely extracts all members of a ZipFile into target_dir preventing Zip Slip path traversal."""
    from pathlib import Path
    dest = Path(target_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)

    # First validate all members explicitly
    members = zf.infolist()
    if len(members) > max_members:
        raise ValueError(f"Archivio ZIP non sicuro: troppi file ({len(members)} > {max_members})")
    total_uncompressed = 0
    for member in members:
        total_uncompressed += member.file_size
        if total_uncompressed > max_total_bytes:
            raise ValueError(
                "Archivio ZIP non sicuro: dimensione decompressa "
                f"({total_uncompressed} byte) oltre il limite ({max_total_bytes} byte)"
            )
        if (
            member.file_size > 10 * 1024 * 1024
            and member.compress_size > 0
            and member.file_size / member.compress_size > max_ratio
        ):
            raise ValueError(
                f"Archivio ZIP non sicuro: rapporto di compressione eccessivo per '{member.filename}'"
            )
        target_path = (dest / member.filename).resolve()
        if not (target_path == dest or dest in target_path.parents):
            raise ValueError(f"Archivio ZIP non sicuro: path traversal ('{member.filename}')")
    # If Python supports PEP 706 filter='data'
    try:
        zf.extractall(dest, filter="data")
    except (TypeError, AttributeError):
        zf.extractall(dest)
