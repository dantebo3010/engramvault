"""HTTP client for Jev System 1 decision primitives (Choice, Noul, Score)."""

import ast
import json
import time
from typing import Any, Dict, Optional

import httpx


def _unwrap_jev_payload(parsed: Any) -> Any:
    if not isinstance(parsed, dict):
        return parsed
    for key in ("system_one_state", "response", "data", "result", "questions", "compact", "decision"):
        if key in parsed and isinstance(parsed[key], (dict, str)):
            inner = parsed[key]
            if isinstance(inner, str):
                try:
                    parsed = ast.literal_eval(inner) if inner.startswith("{") else json.loads(inner)
                except Exception:
                    pass
            elif isinstance(inner, dict):
                parsed = inner
            break
    if isinstance(parsed, dict) and len(parsed) == 1:
        only_val = next(iter(parsed.values()))
        if isinstance(only_val, dict):
            parsed = only_val
    return parsed


def call_jev_primitives(
    state_text: str,
    questions_schema: Dict[str, Any],
    cfg: Dict[str, Any],
    stats: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Executes a single-pass System 1 decision call via OpenRouter or SystemOne endpoint."""
    if not cfg["enabled"] or not cfg["api_key_configured"]:
        return None

    stats["calls_total"] += 1
    t0 = time.perf_counter()

    try:
        endpoint = cfg["base_url"] if cfg["base_url"].endswith("/system-one") else f"{cfg['base_url']}/chat/completions"
        prompt_payload = {
            "questions": questions_schema,
            "system_one_state": state_text[:3500],
        }
        keys_str = ", ".join(questions_schema.keys())
        body = {
            "model": cfg["model"],
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are Jev System 1 Decision Engine. Evaluate the state against the questions. "
                        f"Return ONLY a JSON object with keys: {keys_str}. "
                        "Choice values must be one of the specified options; "
                        "Noul/Score values must be numbers between 0.0 and 1.0."
                    ),
                },
                {"role": "user", "content": json.dumps(prompt_payload, ensure_ascii=False)},
            ],
            "temperature": 0.0,
            "max_tokens": 90,
            "response_format": {"type": "json_object"},
        }

        resp = httpx.post(
            endpoint,
            json=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {cfg['api_key']}",
                "HTTP-Referer": "https://github.com/gaskb/engramvault",
                "X-Title": "EngramVault (System 1 Router)",
            },
            timeout=cfg["timeout"],
        )
        resp.raise_for_status()
        raw = resp.json()
        content = raw.get("choices", [{}])[0].get("message", {}).get("content", "{}")
        parsed = _unwrap_jev_payload(json.loads(content))
        elapsed = (time.perf_counter() - t0) * 1000.0
        stats["calls_succeeded"] += 1
        stats["last_latency_ms"] = round(elapsed, 1)
        return parsed
    except Exception as exc:
        stats["local_fallbacks"] += 1
        stats["last_error"] = str(exc)
        return None
