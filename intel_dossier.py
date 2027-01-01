# intel_dossier.py
"""LLM dossier generation module.

Generates natural-language intelligence dossiers from structured analysis data
using Qwen3.5 via Ollama (default) or Muse-Glimmer via its OpenAI-compatible
endpoint.
"""

import logging
import re
from typing import Dict, Optional

import requests

logger = logging.getLogger(__name__)

OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_MODEL = "qwen3.5:35b-a3b"

MUSE_GLIMMER_PROVIDER = "muse-glimmer"
MUSE_GLIMMER_BASE_URL = "http://127.0.0.1:8020/v1"
MUSE_GLIMMER_MODEL = "muse-glimmer"
MUSE_GLIMMER_TIMEOUT = 600
MUSE_GLIMMER_MAX_TOKENS = 4096
MUSE_GLIMMER_REASONING_EFFORT = "low"
NARRATIVE_PROVIDERS = ("ollama", MUSE_GLIMMER_PROVIDER)


def build_dossier_prompt(profile: Dict) -> str:
    """Build a structured OSINT analyst prompt from a profile dict.

    Args:
        profile: Dict containing user intelligence data:
            - username, event_count, days_active, first_seen, last_seen, region
            - type_distribution (dict of type->count)
            - routines (dict with HOME/WORK keys, each with latitude, longitude, confidence)
            - peak_hours, peak_days
            - cadence_mean_hours, cadence_std_hours
            - similar_users (list of {username, similarity})
            - co_occurrence_partners (list of {username, co_count})
            - prediction (dict with day, hour, latitude, longitude, confidence)

    Returns:
        Formatted prompt string for the LLM.
    """
    username = profile.get("username", "UNKNOWN")
    event_count = profile.get("event_count", 0)
    days_active = profile.get("days_active", 0)
    first_seen = profile.get("first_seen", "N/A")
    last_seen = profile.get("last_seen", "N/A")
    region = profile.get("region", "unknown")

    # Type distribution
    type_dist = profile.get("type_distribution", {})
    type_lines = "\n".join(f"  - {t}: {c}" for t, c in type_dist.items()) or "  - No data"

    # Routines
    routines = profile.get("routines", {})
    routine_lines = []
    for label in ("HOME", "WORK"):
        r = routines.get(label)
        if r:
            routine_lines.append(
                f"  - {label}: ({r.get('latitude', 'N/A')}, {r.get('longitude', 'N/A')}) "
                f"confidence={r.get('confidence', 'N/A')}"
            )
    routine_section = "\n".join(routine_lines) or "  - No routine locations identified"

    # Temporal patterns
    peak_hours = profile.get("peak_hours", [])
    peak_days = profile.get("peak_days", [])
    cadence_mean = profile.get("cadence_mean_hours", "N/A")
    cadence_std = profile.get("cadence_std_hours", "N/A")

    # Social graph
    similar_users = profile.get("similar_users", [])
    similar_lines = (
        "\n".join(
            f"  - {u.get('username', '?')} (similarity={u.get('similarity', 'N/A')})"
            for u in similar_users
        )
        or "  - None identified"
    )

    co_partners = profile.get("co_occurrence_partners", [])
    co_lines = (
        "\n".join(
            f"  - {u.get('username', '?')} (co_count={u.get('co_count', 'N/A')})"
            for u in co_partners
        )
        or "  - None identified"
    )

    # Prediction
    prediction = profile.get("prediction", {})
    if prediction:
        pred_section = (
            f"  - Day: {prediction.get('day', 'N/A')}, Hour: {prediction.get('hour', 'N/A')}\n"
            f"  - Location: ({prediction.get('latitude', 'N/A')}, "
            f"{prediction.get('longitude', 'N/A')})\n"
            f"  - Confidence: {prediction.get('confidence', 'N/A')}"
        )
    else:
        pred_section = "  - No prediction available"

    system_instruction = (
        "You are an OSINT analyst. Write a concise intelligence "
        "dossier for the following Waze user based on their behavioral "
        "profile. Use professional intelligence language. Include "
        "assessments of patterns, routines, and risks."
    )

    closing_instruction = (
        "Write a 3-5 paragraph intelligence dossier summarizing "
        "this subject's behavioral patterns, routine locations, "
        "social connections, and predictability. Assess the "
        "confidence level of each finding. Conclude with an overall "
        "risk assessment of how trackable this subject is."
    )

    prompt = f"""{system_instruction}

## Subject Profile

**Username:** {username}
**Region:** {region}
**Event Count:** {event_count}
**Days Active:** {days_active}
**First Seen:** {first_seen}
**Last Seen:** {last_seen}

## Event Type Distribution
{type_lines}

## Identified Routine Locations
{routine_section}

## Temporal Patterns
- Peak Hours: {peak_hours}
- Peak Days: {peak_days}
- Mean Reporting Cadence: {cadence_mean} hours
- Cadence Std Dev: {cadence_std} hours

## Behaviorally Similar Users
{similar_lines}

## Co-occurrence Partners
{co_lines}

## Next Appearance Prediction
{pred_section}

---

{closing_instruction}"""

    return prompt


def parse_dossier_response(raw: str) -> str:
    """Clean LLM response by stripping Qwen3.5 thinking mode leakage.

    Args:
        raw: Raw response text from the LLM.

    Returns:
        Cleaned response text with <think>...</think> blocks removed.
    """
    # Greedy match handles nested <think> tags correctly
    cleaned = re.sub(r"<think>.*</think>", "", raw, flags=re.DOTALL)
    return cleaned.strip()


def _generate_muse_glimmer(
    prompt: str,
    username: object,
    model: str,
    base_url: str,
    timeout: float,
    max_tokens: int,
    reasoning_effort: str,
) -> Optional[str]:
    """Call a Muse-Glimmer OpenAI-compatible chat endpoint for the final answer."""
    url = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "reasoning_effort": reasoning_effort,
        "stream": False,
    }

    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as exc:
        logger.error("Muse-Glimmer request failed: %s", exc)
        return None
    except (KeyError, ValueError) as exc:
        logger.error("Failed to parse Muse-Glimmer response: %s", exc)
        return None

    if not isinstance(data, dict):
        logger.error("Unexpected Muse-Glimmer response for user %s", username)
        return None

    choices = data.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else {}
    if not isinstance(choice, dict):
        choice = {}
    message = choice.get("message")
    if not isinstance(message, dict):
        message = {}
    raw_content = message.get("content")
    if not isinstance(raw_content, str) or not raw_content:
        finish_reason = choice.get("finish_reason")
        if finish_reason == "length":
            logger.error(
                "Muse-Glimmer returned no final answer for user %s: thinking used the "
                "%d-token budget (finish_reason=length); raise max_tokens or lower "
                "reasoning_effort",
                username,
                max_tokens,
            )
        else:
            logger.error(
                "Muse-Glimmer returned an empty answer for user %s (finish_reason=%s)",
                username,
                finish_reason,
            )
        return None

    cleaned = parse_dossier_response(raw_content)
    if not cleaned:
        logger.error("Muse-Glimmer returned no dossier text for user %s", username)
        return None
    return cleaned


def generate_dossier(
    profile: Dict,
    model: Optional[str] = None,
    ollama_url: str = OLLAMA_URL,
    provider: str = "ollama",
    base_url: Optional[str] = None,
    timeout: Optional[float] = None,
    max_tokens: Optional[int] = None,
    reasoning_effort: Optional[str] = None,
) -> Optional[str]:
    """Generate an intelligence dossier for a user profile.

    With ``provider="ollama"`` (the default), calls Ollama /api/chat with
    think=False, temperature=0.3, stream=False. With
    ``provider="muse-glimmer"``, calls the Muse-Glimmer OpenAI-compatible
    /chat/completions endpoint and uses only the final ``content`` answer
    (thinking arrives separately in ``reasoning_content``).

    Args:
        profile: User intelligence profile dict (see build_dossier_prompt).
        model: Model name to use; defaults to the provider's model.
        ollama_url: Ollama API endpoint URL (``ollama`` provider only).
        provider: ``"ollama"`` or ``"muse-glimmer"``.
        base_url: OpenAI-compatible base URL (``muse-glimmer`` provider only).
        timeout: Request timeout in seconds (``muse-glimmer`` provider only).
        max_tokens: Answer token budget (``muse-glimmer`` provider only).
        reasoning_effort: Reasoning effort level (``muse-glimmer`` provider only).

    Returns:
        Cleaned dossier text, or None on failure.
    """
    prompt = build_dossier_prompt(profile)
    username = profile.get("username")

    if provider == MUSE_GLIMMER_PROVIDER:
        return _generate_muse_glimmer(
            prompt,
            username=username,
            model=model or MUSE_GLIMMER_MODEL,
            base_url=base_url or MUSE_GLIMMER_BASE_URL,
            timeout=MUSE_GLIMMER_TIMEOUT if timeout is None else timeout,
            max_tokens=MUSE_GLIMMER_MAX_TOKENS if max_tokens is None else max_tokens,
            reasoning_effort=reasoning_effort or MUSE_GLIMMER_REASONING_EFFORT,
        )

    if provider != "ollama":
        logger.error("Unknown narrative provider: %s", provider)
        return None

    payload = {
        "model": model or DEFAULT_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "think": False,
        "stream": False,
        "options": {
            "temperature": 0.3,
        },
    }

    try:
        resp = requests.post(ollama_url, json=payload, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        raw_content = data.get("message", {}).get("content", "")
        if not raw_content:
            logger.warning("Empty response from Ollama for user %s", username)
            return None
        return parse_dossier_response(raw_content)
    except requests.RequestException as exc:
        logger.error("Ollama request failed: %s", exc)
        return None
    except (KeyError, ValueError) as exc:
        logger.error("Failed to parse Ollama response: %s", exc)
        return None
