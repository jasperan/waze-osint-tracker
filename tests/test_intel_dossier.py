# tests/test_intel_dossier.py
"""Tests for intel_dossier module.

Tests do NOT require Ollama or Muse-Glimmer running — they use a local fake
HTTP server to check prompt building, response parsing and provider routing.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from intel_dossier import (
    DEFAULT_MODEL,
    MUSE_GLIMMER_MAX_TOKENS,
    MUSE_GLIMMER_MODEL,
    MUSE_GLIMMER_REASONING_EFFORT,
    MUSE_GLIMMER_TIMEOUT,
    build_dossier_prompt,
    generate_dossier,
    parse_dossier_response,
)

SAMPLE_PROFILE = {
    "username": "wazer_madrid_42",
    "event_count": 137,
    "days_active": 45,
    "first_seen": "2026-01-10T08:15:00Z",
    "last_seen": "2026-02-23T17:42:00Z",
    "region": "madrid",
    "type_distribution": {"POLICE": 80, "JAM": 40, "HAZARD": 12, "ACCIDENT": 5},
    "routines": {
        "HOME": {"latitude": 40.4530, "longitude": -3.6883, "confidence": 0.91},
        "WORK": {"latitude": 40.4168, "longitude": -3.7038, "confidence": 0.85},
    },
    "peak_hours": [8, 9, 17, 18],
    "peak_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
    "cadence_mean_hours": 7.8,
    "cadence_std_hours": 4.2,
    "similar_users": [
        {"username": "commuter_m30", "similarity": 0.92},
        {"username": "daily_driver_sur", "similarity": 0.87},
    ],
    "co_occurrence_partners": [
        {"username": "commuter_m30", "co_count": 14},
        {"username": "a6_morning", "co_count": 8},
    ],
    "prediction": {
        "day": "Monday",
        "hour": 8,
        "latitude": 40.4530,
        "longitude": -3.6883,
        "confidence": 0.88,
    },
}


def test_build_dossier_prompt():
    """Verify prompt contains username, event count, HOME, WORK, and is >200 chars."""
    prompt = build_dossier_prompt(SAMPLE_PROFILE)

    assert "wazer_madrid_42" in prompt
    assert "137" in prompt
    assert "HOME" in prompt
    assert "WORK" in prompt
    assert len(prompt) > 200


def test_parse_dossier_response():
    """Verify parse_dossier_response returns clean text unchanged."""
    clean_text = "Subject wazer_madrid_42 exhibits a highly regular commuting pattern."
    result = parse_dossier_response(clean_text)
    assert result == clean_text


def test_parse_dossier_strips_thinking():
    """Verify <think>...</think> blocks are stripped from LLM output."""
    raw = (
        "<think>Let me analyze this profile carefully. The user shows "
        "a strong commuting pattern based on the temporal data.</think>"
        "Subject wazer_madrid_42 exhibits a highly regular commuting pattern."
    )
    result = parse_dossier_response(raw)
    assert "<think>" not in result
    assert "</think>" not in result
    assert result == "Subject wazer_madrid_42 exhibits a highly regular commuting pattern."


def test_parse_dossier_strips_multiline_thinking():
    """Verify multi-line <think> blocks are also stripped."""
    raw = (
        "<think>\nStep 1: Analyze temporal patterns.\n"
        "Step 2: Assess routine locations.\n</think>\n"
        "Intelligence Dossier: Subject Analysis"
    )
    result = parse_dossier_response(raw)
    assert "<think>" not in result
    assert "Intelligence Dossier: Subject Analysis" in result


def test_build_dossier_prompt_minimal_profile():
    """Verify prompt generation works with a minimal/empty profile."""
    minimal = {"username": "test_user", "event_count": 0}
    prompt = build_dossier_prompt(minimal)
    assert "test_user" in prompt
    assert "0" in prompt
    assert len(prompt) > 200


class _FakeModelServer:
    """Minimal HTTP server that records POSTs and replays queued JSON replies."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length) or b"{}"
                outer.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "json": json.loads(raw),
                    }
                )
                status, payload = outer.responses.pop(0) if outer.responses else (200, {})
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def _muse_reply(content="Synthetic dossier text.", finish_reason="stop", reasoning="thinking"):
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": content,
                    "reasoning_content": reasoning,
                },
                "finish_reason": finish_reason,
            }
        ]
    }


def test_ollama_default_payload_unchanged():
    """The default provider still posts the Ollama payload to the Ollama URL."""
    reply = {"message": {"role": "assistant", "content": "Ollama dossier."}}
    with _FakeModelServer([(200, reply)]) as server:
        result = generate_dossier(SAMPLE_PROFILE, ollama_url=f"{server.url}/api/chat")

    assert result == "Ollama dossier."
    request = server.requests[0]
    assert request["path"] == "/api/chat"
    assert request["json"]["model"] == DEFAULT_MODEL
    assert request["json"]["think"] is False
    assert request["json"]["stream"] is False
    assert request["json"]["options"] == {"temperature": 0.3}
    assert "reasoning_effort" not in request["json"]
    assert "max_tokens" not in request["json"]


def test_muse_glimmer_preset_request_and_final_answer():
    """The muse-glimmer provider uses the OpenAI-compatible route and preset settings."""
    with _FakeModelServer([(200, _muse_reply())]) as server:
        result = generate_dossier(
            SAMPLE_PROFILE,
            provider="muse-glimmer",
            base_url=f"{server.url}/v1",
        )

    assert result == "Synthetic dossier text."
    request = server.requests[0]
    assert request["path"] == "/v1/chat/completions"
    assert request["json"]["model"] == MUSE_GLIMMER_MODEL
    assert request["json"]["max_tokens"] == MUSE_GLIMMER_MAX_TOKENS
    assert request["json"]["reasoning_effort"] == MUSE_GLIMMER_REASONING_EFFORT
    assert request["json"]["stream"] is False
    assert "options" not in request["json"]
    assert "temperature" not in request["json"]
    assert "authorization" not in request["headers"]
    assert "wazer_madrid_42" in request["json"]["messages"][0]["content"]


def test_muse_glimmer_default_timeout_is_600_seconds():
    """The preset allows 600 s per request; Ollama keeps its 120 s timeout."""
    reply = _muse_reply()
    with patch("intel_dossier.requests.post") as mock_post:
        mock_post.return_value.json.return_value = reply
        mock_post.return_value.raise_for_status.return_value = None
        assert generate_dossier(SAMPLE_PROFILE, provider="muse-glimmer") == (
            "Synthetic dossier text."
        )
    assert mock_post.call_args.kwargs["timeout"] == MUSE_GLIMMER_TIMEOUT
    assert mock_post.call_args.args[0] == "http://127.0.0.1:8020/v1/chat/completions"

    ollama_reply = {"message": {"role": "assistant", "content": "Ollama dossier."}}
    with patch("intel_dossier.requests.post") as mock_post:
        mock_post.return_value.json.return_value = ollama_reply
        mock_post.return_value.raise_for_status.return_value = None
        assert generate_dossier(SAMPLE_PROFILE) == "Ollama dossier."
    assert mock_post.call_args.kwargs["timeout"] == 120


def test_muse_glimmer_reasoning_content_is_not_the_answer():
    """Thinking in reasoning_content is ignored; only content is returned."""
    reply = _muse_reply(content="Final answer only.", reasoning="Secret reasoning text.")
    with _FakeModelServer([(200, reply)]) as server:
        result = generate_dossier(
            SAMPLE_PROFILE, provider="muse-glimmer", base_url=f"{server.url}/v1"
        )
    assert result == "Final answer only."
    assert "Secret reasoning" not in result


def test_muse_glimmer_overrides_model_and_effort():
    """Callers can override the preset model, effort and token budget."""
    with _FakeModelServer([(200, _muse_reply())]) as server:
        result = generate_dossier(
            SAMPLE_PROFILE,
            provider="muse-glimmer",
            base_url=f"{server.url}/v1/",
            model="custom-muse",
            max_tokens=8192,
            reasoning_effort="medium",
        )

    assert result == "Synthetic dossier text."
    request = server.requests[0]
    assert request["path"] == "/v1/chat/completions"
    assert request["json"]["model"] == "custom-muse"
    assert request["json"]["max_tokens"] == 8192
    assert request["json"]["reasoning_effort"] == "medium"


def test_muse_glimmer_length_without_content_returns_none_and_logs(caplog):
    """Thinking that consumes max_tokens gives a clear error, not an empty answer."""
    reply = _muse_reply(content=None, finish_reason="length", reasoning="long thinking")
    with _FakeModelServer([(200, reply)]) as server:
        with caplog.at_level("ERROR", logger="intel_dossier"):
            result = generate_dossier(
                SAMPLE_PROFILE,
                provider="muse-glimmer",
                base_url=f"{server.url}/v1",
                max_tokens=16,
            )

    assert result is None
    assert "finish_reason=length" in caplog.text
    assert "max_tokens" in caplog.text


def test_muse_glimmer_empty_content_returns_none(caplog):
    """An empty content field returns None instead of an empty dossier."""
    reply = _muse_reply(content="", finish_reason="stop")
    with _FakeModelServer([(200, reply)]) as server:
        with caplog.at_level("ERROR", logger="intel_dossier"):
            result = generate_dossier(
                SAMPLE_PROFILE, provider="muse-glimmer", base_url=f"{server.url}/v1"
            )
    assert result is None
    assert "empty answer" in caplog.text


def test_muse_glimmer_http_error_returns_none():
    """An HTTP error from the endpoint fails gracefully."""
    with _FakeModelServer([(500, {"error": "boom"})]) as server:
        result = generate_dossier(
            SAMPLE_PROFILE, provider="muse-glimmer", base_url=f"{server.url}/v1"
        )
    assert result is None


def test_muse_glimmer_strips_inline_think_tags():
    """Inline <think> tags in content are stripped, as for Ollama responses."""
    reply = _muse_reply(content="<think>draft</think>Final dossier.")
    with _FakeModelServer([(200, reply)]) as server:
        result = generate_dossier(
            SAMPLE_PROFILE, provider="muse-glimmer", base_url=f"{server.url}/v1"
        )
    assert result == "Final dossier."


def test_unknown_provider_returns_none(caplog):
    """An unknown provider name fails clearly without making a request."""
    with caplog.at_level("ERROR", logger="intel_dossier"):
        result = generate_dossier(SAMPLE_PROFILE, provider="not-a-provider")
    assert result is None
    assert "Unknown narrative provider" in caplog.text
