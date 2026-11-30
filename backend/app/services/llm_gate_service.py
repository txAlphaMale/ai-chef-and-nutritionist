"""What the LLM is doing right now, and what models exist -- asked of the
configured Ollama base URL, which on this host is the LLM gateway
(ollama-gate, port 11435) rather than Ollama itself.

Two jobs, both read-only and both best-effort (a failure here must never
break the page that asked):

1. `get_status()` -- reads the gateway's `GET /queue` and translates it into
   what a household member needs to know: is my request waiting for another
   app's request (and whose), or is it actually running? Plain Ollama has no
   `/queue`, in which case `gateway` is False and the UI simply shows
   nothing extra.
2. `list_models()` -- `/api/tags` (+ `/api/show` for capabilities) so the
   Settings page can offer a dropdown instead of a text box. Cached
   briefly; `/api/tags` is exempt from the gateway queue, `/api/show` is
   not, so capabilities use a short timeout and degrade to "unknown".

Pure translation lives in `summarize_queue` so it is testable without a
network.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from sqlalchemy.orm import Session

from app.services import settings_service
from app.services.ollama_client import GATE_CALLER

_STATUS_TIMEOUT = 2.0
_SHOW_TIMEOUT = 4.0
_MODELS_TTL_SECONDS = 30.0
_models_cache: dict = {"key": None, "at": 0.0, "rows": None}

_PHASE_TEXT = {
    "starting": "starting",
    "waiting_for_comfyui": "waiting for an image render to finish",
    "checking_residency": "checking which model is loaded",
    "evicting": "unloading another model to make room",
    "forwarding": "generating",
}


def summarize_queue(raw: dict | None) -> dict:
    """Gateway /queue JSON -> Chef-facing status. `raw` None means no gateway."""
    if raw is None:
        return {"gateway": False, "state": "unknown", "message": None, "ahead": [], "holder": None}
    current = raw.get("current")
    pending = raw.get("pending") or []
    mine_active = bool(current and current.get("caller") == GATE_CALLER)
    mine_pending = [w for w in pending if w.get("caller") == GATE_CALLER]

    def brief(e: dict) -> dict:
        return {
            "caller": e.get("caller") or e.get("user_agent") or "unknown",
            "model": e.get("model"),
            "phase": e.get("phase"),
            "seconds": e.get("running_seconds", e.get("waiting_seconds")),
        }

    holder = brief(current) if current else None
    if mine_active:
        phase = _PHASE_TEXT.get(current.get("phase"), current.get("phase") or "working")
        return {
            "gateway": True,
            "state": "active",
            "message": f"Chef's request is in progress ({phase})",
            "ahead": [],
            "holder": holder,
        }
    if mine_pending:
        first = mine_pending[0]
        position = pending.index(first)
        ahead = ([current] if current else []) + pending[:position]
        ahead_brief = [brief(e) for e in ahead]
        names = sorted({a["caller"] for a in ahead_brief})
        who = ", ".join(names) if names else "another request"
        return {
            "gateway": True,
            "state": "waiting",
            "message": f"Waiting for the GPU -- {len(ahead_brief)} request(s) ahead ({who})",
            "ahead": ahead_brief,
            "holder": holder,
        }
    if current:
        return {
            "gateway": True,
            "state": "busy_other",
            "message": f"GPU is busy with {holder['caller']}",
            "ahead": [],
            "holder": holder,
        }
    return {"gateway": True, "state": "idle", "message": None, "ahead": [], "holder": None}


def get_status(db: Session) -> dict:
    base = (settings_service.get_setting(db, "ollama_base_url") or "").rstrip("/")
    try:
        resp = httpx.get(f"{base}/queue", timeout=_STATUS_TIMEOUT)
        raw = resp.json() if resp.status_code == 200 and isinstance(resp.json(), dict) and "pending" in resp.json() else None
    except Exception:
        raw = None
    return summarize_queue(raw)


def _show(base: str, name: str) -> tuple[list[str], dict, bool]:
    """(capabilities, details, ok). /api/show goes through the gateway queue, so it
    can time out while another app is generating; ok=False says so."""
    try:
        r = httpx.post(f"{base}/api/show", json={"model": name}, timeout=_SHOW_TIMEOUT).json()
        return list(r.get("capabilities") or []), r.get("details") or {}, True
    except Exception:
        return [], {}, False


def list_models(db: Session, force: bool = False) -> dict:
    """{"available": bool, "models": [{name,size_gb,parameters,quantization,capabilities}]}."""
    base = (settings_service.get_setting(db, "ollama_base_url") or "").rstrip("/")
    now = time.time()
    if not force and _models_cache["key"] == base and _models_cache["rows"] is not None and now - _models_cache["at"] < _MODELS_TTL_SECONDS:
        return {"available": True, "models": _models_cache["rows"]}
    try:
        tags = httpx.get(f"{base}/api/tags", timeout=6.0).json().get("models") or []
    except Exception:
        return {"available": False, "models": []}
    names = [m.get("name") or m.get("model") for m in tags if (m.get("name") or m.get("model"))]
    by_name = {m.get("name") or m.get("model"): m for m in tags}
    with ThreadPoolExecutor(max_workers=4) as pool:
        shown = list(pool.map(lambda n: _show(base, n), names))
    complete = all(ok for _c, _d, ok in shown)
    rows = []
    for name, (caps, det, _ok) in zip(names, shown, strict=True):
        m = by_name[name]
        det = det or m.get("details") or {}
        rows.append(
            {
                "name": name,
                "size_gb": round((m.get("size") or 0) / 1e9, 1),
                "parameters": det.get("parameter_size"),
                "quantization": det.get("quantization_level"),
                "capabilities": caps,
            }
        )
    rows.sort(key=lambda r: r["name"])
    # A list built while capability lookups failed is not worth keeping for 30 s:
    # back-date it so the next request retries after a few seconds.
    _models_cache.update(key=base, at=now if complete else now - _MODELS_TTL_SECONDS + 5, rows=rows)
    return {"available": True, "models": rows}


# Which capability each model setting needs. A model whose capabilities are
# unknown (the /api/show call timed out behind a busy gateway) is kept: better
# to offer it than to hide a working model.
MODEL_SETTING_NEEDS = {
    "ollama_chat_model": "completion",
    "ollama_extraction_model": "completion",
    "ollama_vision_model": "vision",
    "ollama_embed_model": "embedding",
}


# Document-OCR models report "completion" like a chat model but only emit
# transcribed text; offering one as the chat model is a trap. (They are
# still offered for the vision setting.)
_OCR_MARKERS = ("ocr",)
# Names that identify an embedding model when its capabilities could not be read.
_EMBED_MARKERS = ("embed", "bge-", "minilm", "e5-", "gte-", "arctic-embed", "snowflake")


def _is_embedding(m: dict) -> bool:
    caps = m.get("capabilities") or []
    if caps:
        return "embedding" in caps
    return any(t in m["name"].lower() for t in _EMBED_MARKERS)


def model_options_for(key: str, models: list[dict]) -> list[str]:
    need = MODEL_SETTING_NEEDS.get(key)
    if need is None:
        return []
    keep = []
    for m in models:
        caps = m.get("capabilities") or []
        if need == "embedding":
            if _is_embedding(m):
                keep.append(m["name"])
            continue
        if _is_embedding(m):
            continue  # an embedding model cannot chat or read images
        if need == "completion" and any(t in m["name"].lower() for t in _OCR_MARKERS):
            continue
        # Unknown capabilities (lookup timed out): keep rather than hide a working model.
        if not caps or need in caps:
            keep.append(m["name"])
    return keep or [m["name"] for m in models if need != "embedding" and not _is_embedding(m)]
