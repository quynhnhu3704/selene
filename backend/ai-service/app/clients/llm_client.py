import asyncio
import logging
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class LLMClient:
    """Unified async LLM client supporting Gemini, OpenAI-compatible APIs, and Ollama."""

    def __init__(
        self,
        provider: str | None = None,
        model: str | None = None,
    ) -> None:
        self.provider = (provider or settings.llm_provider).lower()
        self.model = model or settings.llm_model

    def is_configured(self) -> bool:
        if self.provider == "gemini":
            return bool(settings.gemini_api_key.strip())
        if self.provider == "openai":
            return bool(settings.openai_api_key.strip())
        if self.provider == "ollama":
            return bool(settings.ollama_base_url.strip())
        return False

    @staticmethod
    def _normalize_images(images: list[dict[str, str]] | None) -> list[dict[str, str]]:
        normalized: list[dict[str, str]] = []
        if not images:
            return normalized
        for img in images:
            raw_data = (img.get("data") or "").strip()
            mime_type = (img.get("mime_type") or "image/jpeg").strip()
            if raw_data.startswith("data:") and ";base64," in raw_data:
                header, raw_data = raw_data.split(";base64,", 1)
                extracted_mime = header.replace("data:", "").strip()
                if extracted_mime:
                    mime_type = extracted_mime
            if raw_data:
                normalized.append({"mime_type": mime_type, "data": raw_data})
        return normalized

    async def generate(
        self,
        messages: list[dict[str, str]],
        system_prompt: str = "",
        temperature: float | None = None,
        max_tokens: int | None = None,
        images: list[dict[str, str]] | None = None,
    ) -> str | None:
        if not self.is_configured():
            return None

        temp = settings.llm_temperature if temperature is None else temperature
        tokens = settings.llm_max_tokens if max_tokens is None else max_tokens
        norm_images = self._normalize_images(images)

        if self.provider == "gemini":
            return await self._generate_gemini(messages, system_prompt, temp, tokens, norm_images)
        if self.provider == "openai":
            return await self._generate_openai(messages, system_prompt, temp, tokens, norm_images)
        if self.provider == "ollama":
            return await self._generate_ollama(messages, system_prompt, temp, tokens, norm_images)

        logger.warning("Unsupported LLM provider: %s", self.provider)
        return None

    async def _generate_gemini(
        self,
        messages: list[dict[str, str]],
        system_prompt: str,
        temperature: float,
        max_tokens: int,
        images: list[dict[str, str]] | None = None,
    ) -> str | None:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": settings.gemini_api_key,
        }
        last_user_idx = max(
            (i for i, m in enumerate(messages) if m["role"] == "user"),
            default=-1,
        )
        contents: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            parts: list[dict[str, Any]] = [{"text": msg["content"]}]
            if images and idx == last_user_idx:
                for img in images:
                    parts.append({
                        "inlineData": {
                            "mimeType": img["mime_type"],
                            "data": img["data"],
                        }
                    })
            contents.append({
                "role": "user" if msg["role"] == "user" else "model",
                "parts": parts,
            })
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        if system_prompt:
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        max_attempts = max(1, settings.llm_max_attempts)
        async with httpx.AsyncClient(timeout=settings.llm_timeout) as client:
            for attempt in range(max_attempts):
                resp = await client.post(url, headers=headers, json=body)
                if resp.status_code in (429, 503) and attempt < max_attempts - 1:
                    logger.warning(
                        "Gemini API transient %s, retrying (%s/%s)...",
                        resp.status_code,
                        attempt + 1,
                        max_attempts - 1,
                    )
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                if resp.is_error:
                    logger.error("Gemini API error %s: %s", resp.status_code, resp.text)
                resp.raise_for_status()
                data = resp.json()
                break

        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates[0], dict):
            return None
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(
            part.get("text", "")
            for part in parts
            if isinstance(part, dict) and not part.get("thought") and isinstance(part.get("text"), str)
        ).strip()
        return text or None

    async def _generate_openai(
        self,
        messages: list[dict[str, str]],
        system_prompt: str,
        temperature: float,
        max_tokens: int,
        images: list[dict[str, str]] | None = None,
    ) -> str | None:
        url = f"{settings.openai_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings.openai_api_key}",
        }
        last_user_idx = max(
            (i for i, m in enumerate(messages) if m["role"] not in ("assistant", "bot", "model")),
            default=-1,
        )
        chat_messages: list[dict[str, Any]] = []
        if system_prompt:
            chat_messages.append({"role": "system", "content": system_prompt})
        for idx, m in enumerate(messages):
            role = "assistant" if m["role"] in ("assistant", "bot", "model") else "user"
            if images and idx == last_user_idx and role == "user":
                content: list[dict[str, Any]] = [{"type": "text", "text": m["content"]}]
                for img in images:
                    content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:{img['mime_type']};base64,{img['data']}"},
                    })
                chat_messages.append({"role": role, "content": content})
            else:
                chat_messages.append({"role": role, "content": m["content"]})
        body = {
            "model": self.model,
            "messages": chat_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        async with httpx.AsyncClient(timeout=settings.llm_timeout) as client:
            resp = await client.post(url, headers=headers, json=body)
            if resp.is_error:
                logger.error("OpenAI-compatible API error %s: %s", resp.status_code, resp.text)
            resp.raise_for_status()
            data = resp.json()

        return data["choices"][0]["message"]["content"].strip() or None

    async def _generate_ollama(
        self,
        messages: list[dict[str, str]],
        system_prompt: str,
        temperature: float,
        max_tokens: int,
        images: list[dict[str, str]] | None = None,
    ) -> str | None:
        url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
        last_user_idx = max(
            (i for i, m in enumerate(messages) if m["role"] not in ("assistant", "bot", "model")),
            default=-1,
        )
        chat_messages: list[dict[str, Any]] = []
        if system_prompt:
            chat_messages.append({"role": "system", "content": system_prompt})
        for idx, m in enumerate(messages):
            role = "assistant" if m["role"] in ("assistant", "bot", "model") else "user"
            msg_obj: dict[str, Any] = {"role": role, "content": m["content"]}
            if images and idx == last_user_idx and role == "user":
                msg_obj["images"] = [img["data"] for img in images]
            chat_messages.append(msg_obj)
        body = {
            "model": self.model,
            "messages": chat_messages,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }

        async with httpx.AsyncClient(timeout=settings.llm_timeout) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            data = resp.json()

        return data.get("message", {}).get("content", "").strip() or None
