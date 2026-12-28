"""Gemma 4 on the Gemini Developer API for Sixteen's text and vision calls.

The hosted Gemma model has published weights. A failed image request is returned
as a failure; screen actions must never silently switch to another model.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

try:
    from core.config import get_config
except ImportError:
    from julie.core.config import get_config


DEFAULT_MODEL = "gemma-4-26b-a4b-it"
SUPPORTED_MODELS = frozenset({DEFAULT_MODEL, "gemma-4-31b-it"})
API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"


@dataclass
class LLMResult:
    success: bool
    content: str = ""
    provider: str = "gemini-api"
    model: str = DEFAULT_MODEL
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    error: str | None = None
    raw: dict[str, Any] | None = None


def _parts(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"text": content}]
    if not isinstance(content, list):
        raise ValueError("Invalid message content")
    parts: list[dict[str, Any]] = []
    for item in content:
        if not isinstance(item, dict):
            raise ValueError("Invalid message part")
        if item.get("type") == "text" and isinstance(item.get("text"), str):
            parts.append({"text": item["text"]})
        elif item.get("type") == "image_url":
            url = item.get("image_url", {}).get("url", "")
            prefix = "data:image/jpeg;base64,"
            if not isinstance(url, str) or not url.startswith(prefix):
                raise ValueError("Only inline JPEG images are supported")
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": url[len(prefix):]}})
        else:
            raise ValueError("Unsupported message part")
    return parts


def build_payload(messages: list[dict[str, Any]], max_tokens: int, temperature: float) -> dict[str, Any]:
    system = []
    contents = []
    for message in messages:
        role = message.get("role")
        parts = _parts(message.get("content"))
        if role == "system":
            system.extend(parts)
        elif role in ("user", "assistant"):
            contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
        else:
            raise ValueError("Unsupported message role")
    if not contents:
        raise ValueError("At least one user or assistant message is required")
    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
    }
    if system:
        payload["systemInstruction"] = {"parts": system}
    return payload


class GemmaClient:
    def __init__(self, api_key: str | None = None, model: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        config = get_config()
        self.api_key = api_key if api_key is not None else config.gemini_api_key
        self.model = model or config.gemma_model or DEFAULT_MODEL
        self.transport = transport

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 500,
        temperature: float = 0.2,
        response_format: dict[str, str] | None = None,
    ) -> LLMResult:
        if not self.available:
            return LLMResult(False, model=self.model, error="GEMINI_API_KEY is not configured")
        if self.model not in SUPPORTED_MODELS:
            return LLMResult(False, model=self.model, error="Unsupported Gemma model")
        started = time.perf_counter()
        try:
            payload = build_payload(messages, max_tokens, temperature)
            # The classifier prompt requests JSON. Do not assume a hosted Gemma
            # deployment accepts responseMimeType on every endpoint revision.
            _ = response_format
            async with httpx.AsyncClient(timeout=30, transport=self.transport) as client:
                response = await client.post(
                    f"{API_ROOT}/{self.model}:generateContent",
                    headers={"x-goog-api-key": self.api_key},
                    json=payload,
                )
            response.raise_for_status()
            data = response.json()
            candidates = data.get("candidates") or []
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            content = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
            if not content:
                raise ValueError("Model returned no text")
            usage = data.get("usageMetadata") or {}
            return LLMResult(
                True, content=content, model=self.model,
                tokens_in=usage.get("promptTokenCount", 0),
                tokens_out=usage.get("candidatesTokenCount", 0),
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        except httpx.HTTPStatusError as exc:
            error = f"Gemma API returned HTTP {exc.response.status_code}"
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            error = f"Gemma API request failed: {type(exc).__name__}"
        return LLMResult(False, model=self.model, error=error,
                         latency_ms=int((time.perf_counter() - started) * 1000))


CLASSIFIER_PROMPT = """Classify this user request into exactly one Julie intent.
Return JSON only with keys: intent, confidence, extracted_params, needs_clarification, clarification_question.
Intent values: system_action, browser_action, agent_handoff, screen_action,
information, schedule, memory, conversation.
Use extracted_params.action when obvious, such as open, terminal, read, write, list, save, token_summary."""


async def classify_with_llm(text: str, client: GemmaClient | None = None) -> LLMResult:
    client = client or GemmaClient()
    return await client.chat([{"role": "system", "content": CLASSIFIER_PROMPT},
                              {"role": "user", "content": text}], max_tokens=180, temperature=0)


async def answer_with_llm(prompt: str, client: GemmaClient | None = None) -> LLMResult:
    client = client or GemmaClient()
    return await client.chat([{"role": "system", "content": "You are Sixteen, a concise Windows voice assistant."},
                              {"role": "user", "content": prompt}], max_tokens=500, temperature=0.3)


async def amplify_prompt(text: str, client: GemmaClient | None = None) -> LLMResult:
    client = client or GemmaClient()
    instruction = "Rewrite this dictated text clearly. Output only the rewritten text."
    return await client.chat([{"role": "system", "content": instruction},
                              {"role": "user", "content": text}], max_tokens=600, temperature=0.3)


async def answer_with_vision(prompt: str, base64_image: str, client: GemmaClient | None = None) -> LLMResult:
    client = client or GemmaClient()
    return await client.chat([{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}},
    ]}], max_tokens=1024)


def parse_classifier_json(content: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


async def probe() -> int:
    """Exercise both API paths without capturing or disclosing the desktop."""
    import base64
    import io
    from PIL import Image

    text_result = await answer_with_llm("Reply with the word ready.")
    print(f"text: {'ok' if text_result.success else text_result.error}")
    image = Image.new("RGB", (32, 32), (255, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    vision_result = await answer_with_vision(
        "What is the main colour of this image?", base64.b64encode(buffer.getvalue()).decode("ascii")
    )
    print(f"vision: {'ok' if vision_result.success else vision_result.error}")
    return 0 if text_result.success and vision_result.success else 1


if __name__ == "__main__":
    import asyncio
    raise SystemExit(asyncio.run(probe()))
