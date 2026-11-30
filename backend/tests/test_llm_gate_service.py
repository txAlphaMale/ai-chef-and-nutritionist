"""Gateway queue translation and model-dropdown filtering. Pure functions,
no network."""

from __future__ import annotations

from app.services import llm_gate_service as g


def test_no_gateway_is_unknown_not_idle():
    out = g.summarize_queue(None)
    assert out["gateway"] is False and out["state"] == "unknown"


def test_idle():
    assert g.summarize_queue({"current": None, "pending": []})["state"] == "idle"


def test_chef_active_reports_phase():
    out = g.summarize_queue({"current": {"caller": "chef", "phase": "forwarding", "running_seconds": 4}, "pending": []})
    assert out["state"] == "active" and "generating" in out["message"]


def test_chef_waiting_names_who_is_ahead():
    raw = {
        "current": {"caller": "media-api", "model": "gemma4:26b", "phase": "forwarding", "running_seconds": 30},
        "pending": [
            {"caller": "fiduciary", "waiting_seconds": 9},
            {"caller": "chef", "waiting_seconds": 2},
        ],
    }
    out = g.summarize_queue(raw)
    assert out["state"] == "waiting"
    assert len(out["ahead"]) == 2
    assert "media-api" in out["message"] and "fiduciary" in out["message"]


def test_other_app_busy_while_chef_has_nothing_queued():
    out = g.summarize_queue({"current": {"caller": "fiduciary", "phase": "forwarding"}, "pending": []})
    assert out["state"] == "busy_other"


MODELS = [
    {"name": "qwen3.5:9b", "capabilities": ["completion", "tools"]},
    {"name": "qwen2.5vl:7b", "capabilities": ["completion", "vision"]},
    {"name": "bge-m3", "capabilities": ["embedding"]},
    {"name": "mystery", "capabilities": []},
]


def test_chat_options_exclude_embedding_models_and_keep_unknown():
    opts = g.model_options_for("ollama_chat_model", MODELS)
    assert "bge-m3" not in opts and "mystery" in opts and "qwen3.5:9b" in opts


def test_vision_options_require_vision():
    opts = g.model_options_for("ollama_vision_model", MODELS)
    assert "qwen2.5vl:7b" in opts and "qwen3.5:9b" not in opts


def test_embed_options():
    assert "bge-m3" in g.model_options_for("ollama_embed_model", MODELS)


def test_ocr_only_models_are_not_offered_as_chat_models_but_are_for_vision():
    models = [*MODELS, {"name": "glm-ocr:latest", "capabilities": ["completion", "vision", "tools"]}]
    assert "glm-ocr:latest" not in g.model_options_for("ollama_chat_model", models)
    assert "glm-ocr:latest" in g.model_options_for("ollama_vision_model", models)


def test_unknown_capabilities_still_keep_embedding_models_out_of_chat_lists():
    """When /api/show timed out behind a busy gateway every model has empty
    capabilities; the name must still keep bge-m3 out of chat/vision and
    keep chat models out of the embedding list."""
    unknown = [{"name": "bge-m3:latest", "capabilities": []}, {"name": "qwen3.5:9b", "capabilities": []}]
    assert g.model_options_for("ollama_chat_model", unknown) == ["qwen3.5:9b"]
    assert g.model_options_for("ollama_vision_model", unknown) == ["qwen3.5:9b"]
    assert g.model_options_for("ollama_embed_model", unknown) == ["bge-m3:latest"]
