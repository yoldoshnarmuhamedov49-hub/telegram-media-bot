from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from typing import Any

import aiohttp
from dotenv import load_dotenv

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AIConfig:
    provider: str
    api_key: str
    model: str
    enabled: bool


def get_ai_config() -> AIConfig:
    from pathlib import Path

    load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
    provider = (os.getenv("AI_PROVIDER") or "").strip().lower()
    api_key = (os.getenv("AI_API_KEY") or "").strip()
    model = (os.getenv("AI_MODEL") or "").strip()
    enabled_raw = (os.getenv("AI_ENABLED") or "true").strip().lower()
    enabled = enabled_raw not in ("false", "0", "no", "off", "")
    return AIConfig(provider=provider, api_key=api_key, model=model, enabled=enabled)


def _parse_json_text(text: str) -> dict[str, Any] | None:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        parsed = json.loads(cleaned)
    except Exception:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except Exception:
            return None
    return parsed if isinstance(parsed, dict) else None


async def _post_json(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int = 12) -> dict[str, Any] | None:
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    last_status: int | None = None
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(timeout=client_timeout, headers=headers) as session:
                async with session.post(url, json=payload) as response:
                    last_status = response.status
                    if response.status == 429 or response.status >= 500:
                        if attempt == 0:
                            await asyncio.sleep(0.6)
                            continue
                        logger.warning("AI provider temporary failure status=%s", response.status)
                        return None
                    if response.status >= 400:
                        logger.warning("AI provider rejected request status=%s", response.status)
                        return None
                    parsed = await response.json(content_type=None)
                    return parsed if isinstance(parsed, dict) else None
        except Exception as exc:
            logger.debug("AI provider request failed attempt=%s: %s", attempt, exc)
            if attempt == 0:
                await asyncio.sleep(0.5)
                continue
            return None
    logger.warning("AI provider failed after retries status=%s", last_status)
    return None


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model or "gpt-4o-mini"

    async def understand(self, text: str) -> dict[str, Any] | None:
        prompt = _intent_prompt(text)
        payload = {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "You parse Telegram music requests into strict JSON. Never invent songs."},
                {"role": "user", "content": prompt},
            ],
        }
        data = await _post_json(
            "https://api.openai.com/v1/chat/completions",
            {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            payload,
        )
        if not data:
            return None
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return None
        message = choices[0].get("message") or {}
        return _parse_json_text(str(message.get("content") or ""))


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model or "claude-3-5-sonnet-latest"

    async def understand(self, text: str) -> dict[str, Any] | None:
        payload = {
            "model": self.model,
            "max_tokens": 700,
            "temperature": 0,
            "messages": [{"role": "user", "content": _intent_prompt(text)}],
        }
        data = await _post_json(
            "https://api.anthropic.com/v1/messages",
            {
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            payload,
        )
        if not data:
            return None
        parts = data.get("content") or []
        text_parts = [
            str(part.get("text") or "")
            for part in parts
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        return _parse_json_text("\n".join(text_parts))


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model or "gemini-3.5-flash-lite"

    async def understand(self, text: str) -> dict[str, Any] | None:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            + self.model
            + ":generateContent"
        )
        payload = {
            "contents": [{"parts": [{"text": _intent_prompt(text)}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }
        data = await _post_json(
            url,
            {"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            payload,
            timeout=30,
        )
        if not data:
            return None
        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates[0], dict):
            return None
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        text_parts = [str(part.get("text") or "") for part in parts if isinstance(part, dict)]
        return _parse_json_text("\n".join(text_parts))


class PollinationsProvider:
    name = "pollinations"

    def __init__(self, model: str = "") -> None:
        self.model = model or "openai-fast"

    async def understand(self, text: str) -> dict[str, Any] | None:
        import urllib.parse

        prompt = _intent_prompt(text)
        models: list[str] = []
        for candidate in (self.model, "openai-fast", ""):
            if candidate not in models:
                models.append(candidate)
        timeout = aiohttp.ClientTimeout(total=20)
        headers = {"User-Agent": "Mozilla/5.0"}
        for model_name in models:
            url = "https://text.pollinations.ai/" + urllib.parse.quote(prompt, safe="")
            if model_name:
                url += "?model=" + urllib.parse.quote(model_name, safe="")
            try:
                async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                    async with session.get(url) as response:
                        if response.status == 429 or response.status >= 500:
                            logger.warning("Pollinations temporary failure status=%s", response.status)
                            continue
                        if response.status >= 400:
                            logger.warning("Pollinations rejected request status=%s", response.status)
                            continue
                        raw_text = await response.text()
                        parsed = _parse_json_text(raw_text)
                        if parsed is not None:
                            return parsed
                        logger.debug("Pollinations returned non-JSON text")
                        return None
            except Exception as exc:
                logger.debug("Pollinations request failed: %s", exc)
                continue
        return None


def _intent_prompt(text: str) -> str:
    return (
        "Parse this Telegram music request into JSON only with keys: "
        "intent, artist, title, genre, mood, language, decade, count, queries. "
        "intent must be one of search, similar, playlist, recommend, chat. "
        "Do not invent songs or links. queries must be plain search strings. "
        f"Request: {text}"
    )


def get_provider(config: AIConfig | None = None):
    cfg = config or get_ai_config()
    if not cfg.enabled or not cfg.provider:
        return None
    provider = cfg.provider.lower()
    if provider == "pollinations":
        return PollinationsProvider(cfg.model)
    if not cfg.api_key:
        return None
    if provider == "openai":
        return OpenAIProvider(cfg.api_key, cfg.model)
    if provider in ("anthropic", "claude"):
        return AnthropicProvider(cfg.api_key, cfg.model)
    if provider in ("gemini", "google"):
        return GeminiProvider(cfg.api_key, cfg.model)
    logger.warning("Unknown AI provider configured")
    return None


async def analyze_with_provider(text: str) -> tuple[dict[str, Any] | None, str, str, bool]:
    cfg = get_ai_config()
    provider = get_provider(cfg)
    if provider is None:
        return None, cfg.provider, cfg.model, False
    try:
        data = await asyncio.wait_for(provider.understand(text), timeout=35)
    except Exception as exc:
        logger.debug("AI provider understand failed: %s", exc)
        return None, provider.name, getattr(provider, "model", cfg.model), True
    return data, provider.name, getattr(provider, "model", cfg.model), True
