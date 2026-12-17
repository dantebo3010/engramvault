"""Configurable taxonomy, stop-words, and semantic concept clusters loader (Issue #24)."""

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from engramvault.config import DEFAULT_DATA_DIR

logger = logging.getLogger("engramvault.knowledge.taxonomy")

# Clean generic default taxonomy suitable for any self-hosted EngramVault user.
# Niche domains or personal project names can be added via `data/taxonomy.json`
# or `ENGRAMVAULT_TAXONOMY_PATH` (see `examples/taxonomy.homelab-audio.json`).
DEFAULT_CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "homelab_infra": [
        "proxmox", "docker", "reverse proxy", "nginx", "npm", "vlan", "tailscale", "zfs", "raid",
        "dns", "pi-hole", "pihole", "lxc", "router", "switch", "pve", "synology", "nas", "truenas", "opnsense", "wireguard",
    ],
    "hardware_pc": [
        "cpu", "gpu", "rtx", "amd", "intel", "ram", "nvme", "ssd", "alimentatore", "motherboard",
        "scheda madre", "vram", "pc fisso", "workstation", "thinkpad", "ryzen", "n100",
    ],
    "software": [
        "fastapi", "sqlite", "python", "docker compose", "react", "vue", "gitlab", "typescript",
        "javascript", "bash", "linux", "git", "css", "html", "pwa", "api", "rest", "sdk", "postgres", "redis",
    ],
    "project": [
        "engramvault", "memoria", "repository", "microservice", "roadmap", "milestone",
    ],
    "audio_interface": [
        "audient", "zen go", "focusrite", "motu", "scarlett", "rme", "interfaccia audio", "scheda audio", "audio interface",
    ],
    "audio_pro_studio": [
        "mixer", "preamp", "preamplificatore", "shure sm7b", "shure sm58", "monitor da studio",
        "cuffie monitor", "microfono", "compressore", "outboard", "cavo bilanciato", "xlr", "akg",
        "sennheiser", "beyerdynamic", "fonoassorbente", "acustico", "mastering",
    ],
    "audiocassette": [
        "tdk", "maxell", "sony hf", "sony ufx", "sony ux", "basf", "cassetta", "audiocassetta",
        "nastro magnetico", "type ii", "type i", "type iv", "metal tape", "avilyn", "ferrocromo", "c-60", "c-90",
    ],
    "hardware_deck": [
        "nakamichi", "walkman", "teac", "tape deck", "piastra a cassette", "registratore a cassette",
        "capstan", "pinch roller", "cinghia", "cinghie",
    ],
    "cooking": [
        "ricetta", "impasto", "pizza", "lievito", "farina", "idratazione", "maturazione", "forno",
    ],
    "personal_life": [
        "viaggio", "vacanza", "salute", "casa", "auto", "spesa", "medico", "palestra",
    ],
}

DEFAULT_STOP_EXACT_SUBJECTS: Set[str] = {
    "di", "da", "in", "su", "con", "per", "tra", "fra", "a", "e", "ed", "o",
    "cose", "tutto", "niente", "qualcosa", "tempo", "queste", "questi", "questo", "questa",
    "personale", "consigliati", "consigliato", "in questo momento", "mi sembra ragionevole",
    "professionale da scrivania", "del sito", "su amazon", "x", "y",
    "abbonamento e", "solo claude", "adesso claude",
}

DEFAULT_SEMANTIC_CONCEPT_CLUSTERS: List[List[str]] = [
    ["audio", "sound", "suono", "acustico", "acoustic", "fonoassorbente", "isolamento", "studio", "mixing", "mastering"],
    ["interface", "scheda", "preamp", "preamplificatore", "converter", "convertitore", "adat", "xlr", "dsp", "fpga", "headroom", "latenza", "latency"],
    ["tape", "cassetta", "cassette", "nastro", "bias", "chrome", "cromo", "ferro", "type", "saturazione", "saturation", "analog", "analogico", "deck", "portastudio"],
    ["rock", "guitar", "chitarra", "drums", "batteria", "distortion", "distorsione", "band", "live", "brano", "track", "mix"],
    ["homelab", "server", "proxmox", "vm", "lxc", "container", "docker", "compose", "node", "nodo", "selfhosted", "cluster"],
    ["network", "rete", "dns", "pihole", "https", "ssl", "tls", "certificato", "certificate", "proxy", "nginx", "vlan", "wireguard", "vpn", "lan"],
    ["storage", "nas", "disk", "disco", "ssd", "nvme", "raid", "zfs", "backup", "smb", "nfs", "terabyte", "archivio"],
    ["ai", "llm", "agent", "agente", "mcp", "prompt", "embedding", "vector", "rag", "memory", "memoria", "knowledge", "model", "modello", "token"],
    ["inventory", "inventario", "owned", "possiedo", "posseduto", "bought", "acquistato", "sold", "venduto", "setup", "gear", "hardware", "attrezzatura"],
    ["decision", "decisione", "scelta", "choice", "adopted", "adottato", "abandoned", "scartato", "architecture", "architettura", "valutazione"],
]

_ACTIVE_TAXONOMY: Optional[Dict[str, Any]] = None


def _resolve_taxonomy_path(explicit_path: Optional[Path | str] = None) -> Optional[Path]:
    if explicit_path:
        return Path(explicit_path)
    env_p = (os.getenv("ENGRAMVAULT_TAXONOMY_PATH") or os.getenv("MEMORIA_TAXONOMY_PATH") or "").strip()
    if env_p:
        return Path(env_p)
    default_file = DEFAULT_DATA_DIR / "taxonomy.json"
    if default_file.exists():
        return default_file
    return None


def load_taxonomy(path: Optional[Path | str] = None) -> Dict[str, Any]:
    """
    Loads taxonomy configuration (category_keywords, stop_exact_subjects, semantic_concept_clusters).
    When a user JSON file exists, merges with defaults by default (`"merge": true`) or replaces them
    (`"merge": false`). Invalid or malformed JSON falls back safely to defaults.
    """
    categories: Dict[str, List[str]] = {k: list(v) for k, v in DEFAULT_CATEGORY_KEYWORDS.items()}
    stop_subjects: Set[str] = set(DEFAULT_STOP_EXACT_SUBJECTS)
    clusters: List[List[str]] = [list(c) for c in DEFAULT_SEMANTIC_CONCEPT_CLUSTERS]

    target = _resolve_taxonomy_path(path)
    source = "default"

    if target and target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("taxonomy root must be a JSON object")

            merge = bool(raw.get("merge", True))

            if isinstance(raw.get("category_keywords"), dict):
                if not merge:
                    categories = {}
                for cat, kws in raw["category_keywords"].items():
                    if isinstance(cat, str) and isinstance(kws, list):
                        clean_kws = [str(w).strip().lower() for w in kws if str(w).strip()]
                        existing = categories.get(cat, [])
                        categories[cat] = list(dict.fromkeys(existing + clean_kws))

            if isinstance(raw.get("stop_exact_subjects"), list):
                custom_stops = {str(s).strip().lower() for s in raw["stop_exact_subjects"] if str(s).strip()}
                stop_subjects = (stop_subjects | custom_stops) if merge else custom_stops

            if isinstance(raw.get("semantic_concept_clusters"), list):
                custom_clusters = [
                    [str(w).strip().lower() for w in cl if str(w).strip()]
                    for cl in raw["semantic_concept_clusters"]
                    if isinstance(cl, list) and cl
                ]
                clusters = (clusters + custom_clusters) if merge else custom_clusters

            source = str(target)
        except Exception as exc:
            logger.warning("Failed to load custom taxonomy from %s (using defaults): %s", target, exc)

    return {
        "source": source,
        "category_keywords": categories,
        "stop_exact_subjects": stop_subjects,
        "semantic_concept_clusters": clusters,
    }


def get_active_taxonomy() -> Dict[str, Any]:
    global _ACTIVE_TAXONOMY
    if _ACTIVE_TAXONOMY is None:
        _ACTIVE_TAXONOMY = load_taxonomy()
    return _ACTIVE_TAXONOMY


def reload_taxonomy(path: Optional[Path | str] = None) -> Dict[str, Any]:
    global _ACTIVE_TAXONOMY
    _ACTIVE_TAXONOMY = load_taxonomy(path=path)
    return _ACTIVE_TAXONOMY


def get_category_keywords() -> Dict[str, List[str]]:
    return get_active_taxonomy()["category_keywords"]


def get_stop_exact_subjects() -> Set[str]:
    return get_active_taxonomy()["stop_exact_subjects"]


def get_semantic_concept_clusters() -> List[List[str]]:
    return get_active_taxonomy()["semantic_concept_clusters"]
