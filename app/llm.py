"""Provider-agnostic async LLM client (anthropic | openai | gemini) via httpx."""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class LLMConfig:
    provider: str
    model: str
    api_key: str
    base_url: str
    timeout_s: float = 4.0
    second_model: str = ""
    fallback_model: str = ""
    thinking_budget: int | None = None
    compile_samples: int = 1

    @classmethod
    def from_env(cls) -> LLMConfig:
        provider = os.getenv("LLM_PROVIDER", "openai").strip().lower()
        model = os.getenv("LLM_MODEL", "").strip()
        if not model:
            if provider == "anthropic":
                model = "claude-3-5-haiku-latest"
            elif provider == "gemini":
                model = "gemini-3.5-flash-lite"
            else:
                model = "gpt-4o-mini"
        api_key = os.getenv("LLM_API_KEY", "").strip()
        base_url = os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
        if not base_url:
            if provider == "anthropic":
                base_url = "https://api.anthropic.com"
            elif provider == "gemini":
                base_url = "https://generativelanguage.googleapis.com/v1beta"
            else:
                base_url = "https://api.openai.com/v1"
        timeout_s = float(os.getenv("LLM_TIMEOUT_S", "4.0"))
        second_model = os.getenv("LLM_SECOND_MODEL", "").strip()
        fallback_model = os.getenv("LLM_FALLBACK_MODEL", "").strip()
        tb_raw = os.getenv("LLM_THINKING_BUDGET", "").strip()
        thinking_budget = int(tb_raw) if tb_raw else None
        compile_samples = int(os.getenv("COMPILE_SAMPLES", "1"))
        return cls(
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=base_url,
            timeout_s=timeout_s,
            second_model=second_model,
            fallback_model=fallback_model,
            thinking_budget=thinking_budget,
            compile_samples=max(1, min(2, compile_samples)),
        )


class LLMError(Exception):
    """Raised on transport, timeout, or unparseable LLM response."""

    def __init__(self, message: str, *, retryable_status: bool = False) -> None:
        self.retryable_status = retryable_status
        super().__init__(message)


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()

    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass

    raise LLMError(f"Response is not a JSON object: {raw_text[:200]!r}")


class LLMClient:
    """Async HTTP client supporting Anthropic, OpenAI, and Gemini APIs."""

    def __init__(self, config: LLMConfig | None = None) -> None:
        self.config = config or LLMConfig.from_env()
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        model: str | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        cfg = self.config
        if not cfg.api_key:
            raise LLMError("LLM_API_KEY is not configured")

        target_model = model or cfg.model
        timeout = timeout_s if timeout_s is not None else cfg.timeout_s
        provider = cfg.provider

        try:
            raw = await self._dispatch(provider, system_prompt, user_prompt, target_model, timeout)
        except LLMError as exc:
            fb = cfg.fallback_model
            if exc.retryable_status and timeout > 1.5:
                if fb and fb != target_model:
                    try:
                        raw = await self._dispatch(
                            provider, system_prompt, user_prompt, fb, min(timeout, 4.0)
                        )
                    except LLMError:
                        await asyncio.sleep(0.25)
                        raw = await self._dispatch(
                            provider, system_prompt, user_prompt, target_model, min(timeout, 4.0)
                        )
                else:
                    await asyncio.sleep(0.25)
                    raw = await self._dispatch(
                        provider, system_prompt, user_prompt, target_model, min(timeout, 4.0)
                    )
            else:
                raise exc

        return extract_json_object(raw)

    async def _dispatch(
        self, provider: str, system_prompt: str, user_prompt: str, target_model: str, timeout: float
    ) -> str:
        if provider == "openai":
            return await self._call_openai(system_prompt, user_prompt, target_model, timeout)
        if provider == "anthropic":
            return await self._call_anthropic(system_prompt, user_prompt, target_model, timeout)
        if provider == "gemini":
            return await self._call_gemini(system_prompt, user_prompt, target_model, timeout)
        raise LLMError(f"Unsupported LLM_PROVIDER: {provider!r}")

    async def _call_openai(
        self, system_prompt: str, user_prompt: str, model: str, timeout: float
    ) -> str:
        client = self._get_client()
        url = f"{self.config.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": 1024,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            resp = await client.post(url, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"]
        except Exception as exc:
            raise LLMError(f"OpenAI call failed: {exc}") from exc

    async def _call_anthropic(
        self, system_prompt: str, user_prompt: str, model: str, timeout: float
    ) -> str:
        client = self._get_client()
        url = f"{self.config.base_url}/v1/messages"
        headers = {
            "x-api-key": self.config.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": 1024,
            "system": system_prompt,
            "messages": [
                {"role": "user", "content": user_prompt},
                {"role": "assistant", "content": "{"},
            ],
        }
        try:
            resp = await client.post(url, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            text = data["content"][0]["text"]
            if not text.lstrip().startswith("{"):
                text = "{" + text
            return text
        except Exception as exc:
            raise LLMError(f"Anthropic call failed: {exc}") from exc

    async def _call_gemini(
        self, system_prompt: str, user_prompt: str, model: str, timeout: float
    ) -> str:
        client = self._get_client()
        url = f"{self.config.base_url}/models/{model}:generateContent"
        params = {"key": self.config.api_key}
        gen_cfg: dict[str, Any] = {
            "temperature": 0,
            "maxOutputTokens": 2048,
            "responseMimeType": "application/json",
        }
        if self.config.thinking_budget is not None:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": self.config.thinking_budget}
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        try:
            resp = await client.post(url, params=params, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            raise LLMError(
                f"Gemini call failed ({code}): {exc}",
                retryable_status=(code in (429, 500, 502, 503, 504)),
            ) from exc
        except Exception as exc:
            raise LLMError(f"Gemini call failed ({type(exc).__name__}): {exc}") from exc
