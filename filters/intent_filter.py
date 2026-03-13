from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any, Sequence

import httpx
from dotenv import load_dotenv

from config import (
    CLAUDE_BATCH_SIZE,
    CLAUDE_CONCURRENCY,
    CLAUDE_FILTER_PROMPT,
    COMPANY_FIT_KEYWORDS,
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_INTENT_FILTER_PROVIDER,
    HIRING_SIGNAL_KEYWORDS,
    HTTP_TIMEOUT_SECONDS,
    LOCATION_KEYWORDS,
    MIN_CONFIDENCE_SCORE,
    MIN_HEURISTIC_SCORE,
    PRE_FILTER_EXCLUDE,
    SENIORITY_SIGNAL_KEYWORDS,
    TARGET_ROLE_KEYWORDS,
    WORK_MODE_KEYWORDS,
)

load_dotenv()


def _module_log(message: str) -> None:
    print(f"[IntentFilter] {message}")


def pre_filter(leads: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    exclude_terms = tuple(term.lower() for term in PRE_FILTER_EXCLUDE)
    filtered: list[dict[str, Any]] = []

    for lead in leads:
        haystack = " ".join(
            str(lead.get(field, "") or "")
            for field in ("post_text", "role_title", "company_name", "poster_type")
        ).lower()
        if any(term in haystack for term in exclude_terms):
            continue
        filtered.append(dict(lead))

    _module_log(f"Pre-filter kept {len(filtered)} of {len(leads)} leads.")
    return filtered


def _chunked(leads: Sequence[dict[str, Any]], size: int) -> list[list[dict[str, Any]]]:
    return [list(leads[index : index + size]) for index in range(0, len(leads), size)]


def _extract_message_text(payload: dict[str, Any]) -> str:
    content = payload.get("content", [])
    if isinstance(content, list):
        parts = [item.get("text", "") for item in content if isinstance(item, dict)]
        return "\n".join(part for part in parts if part)
    return ""


def _extract_gemini_text(payload: dict[str, Any]) -> str:
    candidates = payload.get("candidates", [])
    if not isinstance(candidates, list):
        return ""

    parts: list[str] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content", {})
        if not isinstance(content, dict):
            continue
        for part in content.get("parts", []):
            if isinstance(part, dict):
                text = part.get("text", "")
                if text:
                    parts.append(text)
    return "\n".join(parts)


def _parse_claude_json(text: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return parsed
    except json.JSONDecodeError:
        pass

    fenced_match = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", text, re.DOTALL)
    if fenced_match:
        try:
            parsed = json.loads(fenced_match.group(1))
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass

    array_match = re.search(r"(\[\s*\{.*\}\s*\])", text, re.DOTALL)
    if array_match:
        try:
            parsed = json.loads(array_match.group(1))
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass

    object_matches = re.findall(r"\{.*?\}", text, re.DOTALL)
    results: list[dict[str, Any]] = []
    for candidate in object_matches:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and "index" in parsed:
            results.append(parsed)
    return results


def _build_batch_payload(batch: Sequence[dict[str, Any]]) -> str:
    slim_batch = []
    for index, lead in enumerate(batch):
        slim_batch.append(
            {
                "index": index,
                "source": lead.get("source"),
                "poster_name": lead.get("poster_name"),
                "poster_type": lead.get("poster_type"),
                "company_name": lead.get("company_name"),
                "role_title": lead.get("role_title"),
                "post_url": lead.get("post_url"),
                "post_text": lead.get("post_text"),
            }
        )
    return json.dumps(slim_batch, ensure_ascii=True)


def _heuristic_approve(lead: dict[str, Any]) -> dict[str, Any] | None:
    text = " ".join(
        str(lead.get(field, "") or "")
        for field in ("post_text", "role_title", "company_name")
    ).lower()
    if any(term in text for term in PRE_FILTER_EXCLUDE):
        return None

    has_role_signal = any(keyword in text for keyword in TARGET_ROLE_KEYWORDS)
    has_company_signal = any(keyword in text for keyword in COMPANY_FIT_KEYWORDS)
    has_hiring_signal = any(term in text for term in HIRING_SIGNAL_KEYWORDS)
    has_location_signal = any(term in text for term in LOCATION_KEYWORDS)
    has_work_mode_signal = any(term in text for term in WORK_MODE_KEYWORDS)
    has_seniority_signal = any(term in text for term in SENIORITY_SIGNAL_KEYWORDS)

    if not has_role_signal or not has_hiring_signal:
        return None

    score = 0
    reasons: list[str] = []
    if has_role_signal:
        score += 3
        reasons.append("product-design role")
    if has_hiring_signal:
        score += 3
        reasons.append("active hiring language")
    if has_seniority_signal or any(
        keyword in text for keyword in ("founding designer", "staff product designer", "principal product designer")
    ):
        score += 2
        reasons.append("mid/senior scope")
    if has_company_signal:
        score += 2
        reasons.append("company/domain fit")
    if has_location_signal or has_work_mode_signal:
        score += 1
        reasons.append("location/work-mode fit")

    if score < MIN_HEURISTIC_SCORE:
        return None

    enriched = dict(lead)
    enriched["confidence_score"] = min(9.0, float(score))
    enriched["urgency"] = lead.get("urgency") or "medium"
    enriched["match_reason"] = ", ".join(reasons)
    return enriched


def heuristic_filter_batch(leads: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    fallback = [approved for lead in leads if (approved := _heuristic_approve(lead))]
    _module_log(f"Heuristic fallback approved {len(fallback)} of {len(leads)} leads.")
    return fallback


def _selected_provider() -> str:
    provider = os.getenv("INTENT_FILTER_PROVIDER", DEFAULT_INTENT_FILTER_PROVIDER).strip().lower()
    if provider != "auto":
        return provider
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.getenv("GEMINI_API_KEY"):
        return "gemini"
    return "heuristic"


def _selected_model(provider: str) -> str:
    explicit = os.getenv("INTENT_FILTER_MODEL", "").strip()
    if explicit and explicit.lower() not in {"gemini", "anthropic", "auto", "heuristic"}:
        return explicit
    if provider == "gemini":
        return os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    if provider == "anthropic":
        return os.getenv("ANTHROPIC_MODEL", DEFAULT_ANTHROPIC_MODEL)
    return ""


async def _classify_batch_anthropic(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    batch: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set.")

    model = _selected_model("anthropic")
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    body = {
        "model": model,
        "max_tokens": 1500,
        "temperature": 0,
        "system": CLAUDE_FILTER_PROMPT,
        "messages": [
            {
                "role": "user",
                "content": (
                    "Classify this batch of candidate hiring posts. "
                    "Return JSON only.\n\n"
                    f"{_build_batch_payload(batch)}"
                ),
            }
        ],
    }

    async with semaphore:
        response = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers,
            json=body,
        )
        response.raise_for_status()
        payload = response.json()

    text = _extract_message_text(payload)
    parsed = _parse_claude_json(text)
    if not parsed:
        raise ValueError(f"Claude response did not contain parseable JSON: {text}")
    return parsed


async def _classify_batch_gemini(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    batch: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")

    model = _selected_model("gemini")
    headers = {
        "x-goog-api-key": api_key,
        "content-type": "application/json",
    }
    body = {
        "system_instruction": {
            "parts": [{"text": CLAUDE_FILTER_PROMPT}],
        },
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "Classify this batch of candidate hiring posts. "
                            "Return JSON only.\n\n"
                            f"{_build_batch_payload(batch)}"
                        )
                    }
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
        },
    }

    async with semaphore:
        response = await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers=headers,
            json=body,
        )
        response.raise_for_status()
        payload = response.json()

    text = _extract_gemini_text(payload)
    parsed = _parse_claude_json(text)
    if not parsed:
        raise ValueError(f"Gemini response did not contain parseable JSON: {text}")
    return parsed


async def claude_filter_batch(leads: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not leads:
        _module_log("No leads supplied to Claude filter.")
        return []

    provider = _selected_provider()
    if provider == "heuristic":
        _module_log("Using heuristic intent filter.")
        return heuristic_filter_batch(leads)

    classifier = {
        "anthropic": _classify_batch_anthropic,
        "gemini": _classify_batch_gemini,
    }.get(provider)
    if classifier is None:
        _module_log(f"Unknown INTENT_FILTER_PROVIDER `{provider}`; using heuristic fallback.")
        return heuristic_filter_batch(leads)

    semaphore = asyncio.Semaphore(CLAUDE_CONCURRENCY)
    timeout = httpx.Timeout(HTTP_TIMEOUT_SECONDS)
    chunks = _chunked(leads, CLAUDE_BATCH_SIZE)
    _module_log(f"Submitting {len(chunks)} batch(es) to {provider} using model `{_selected_model(provider)}`.")

    async with httpx.AsyncClient(timeout=timeout) as client:
        tasks = [classifier(client, semaphore, batch) for batch in chunks]
        responses = await asyncio.gather(*tasks, return_exceptions=True)

    filtered: list[dict[str, Any]] = []
    for batch, response in zip(chunks, responses):
        if isinstance(response, Exception):
            _module_log(f"{provider} batch failed: {response}")
            filtered.extend(heuristic_filter_batch(batch))
            continue

        by_index = {
            int(item["index"]): item
            for item in response
            if isinstance(item, dict) and str(item.get("index", "")).isdigit()
        }
        for index, lead in enumerate(batch):
            result = by_index.get(index)
            if not result or not result.get("is_match"):
                continue
            confidence_score = float(
                result.get("confidence", result.get("confidence_score", 0.0)) or 0.0
            )
            if 0 < confidence_score <= 1.0:
                confidence_score *= 10.0
            if confidence_score < MIN_CONFIDENCE_SCORE:
                continue
            enriched = dict(lead)
            enriched["confidence_score"] = confidence_score
            enriched["urgency"] = result.get("urgency_signal") or result.get("urgency") or lead.get("urgency") or "low"
            enriched["company_name"] = result.get("company_name") or lead.get("company_name")
            enriched["role_title"] = result.get("role_title") or lead.get("role_title")
            enriched["poster_type"] = result.get("poster_type") or lead.get("poster_type")
            enriched["match_reason"] = result.get("reason") or lead.get("match_reason") or ""
            filtered.append(enriched)

    _module_log(f"{provider.capitalize()} approved {len(filtered)} of {len(leads)} leads.")
    return filtered
