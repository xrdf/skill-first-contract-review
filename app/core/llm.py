from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from app.config import Settings


class LLMClient:
    MAX_EMPTY_RESPONSE_RETRIES = 3

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def is_configured(self) -> bool:
        return bool(
            self.settings.llm_api_base
            and self.settings.llm_api_key
            and self.settings.llm_model
        )

    async def chat(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("LLM API is not configured.")
        base_url = self.settings.llm_api_base.rstrip("/")
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
            last_data: dict[str, Any] | None = None
            for attempt in range(self.MAX_EMPTY_RESPONSE_RETRIES):
                response = await client.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
                response.raise_for_status()
                data = self._parse_response_payload(response)
                last_data = data
                if self._has_valid_choices(data):
                    return data
                if attempt < self.MAX_EMPTY_RESPONSE_RETRIES - 1:
                    await asyncio.sleep(1 + attempt)

        raise RuntimeError(f"LLM returned empty choices payload: {last_data}")

    def _parse_response_payload(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
            if isinstance(data, dict):
                return data
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            pass

        text = self._decode_response_text(response.content)
        parsed = self._extract_json_payload(text)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            return {"choices": [{"message": {"content": json.dumps(parsed, ensure_ascii=False)}}]}

        cleaned_text = text.strip()
        if cleaned_text:
            return {"choices": [{"message": {"content": cleaned_text}}]}

        raise RuntimeError("LLM returned an empty or unreadable response body.")

    def _decode_response_text(self, content: bytes) -> str:
        for encoding in ("utf-8", "utf-8-sig", "gb18030"):
            try:
                return content.decode(encoding)
            except UnicodeDecodeError:
                continue
        return content.decode("utf-8", errors="ignore")

    def _extract_json_payload(self, text: str) -> Any:
        candidates = [text.strip()]

        object_start = text.find("{")
        object_end = text.rfind("}")
        if 0 <= object_start < object_end:
            candidates.append(text[object_start : object_end + 1].strip())

        list_start = text.find("[")
        list_end = text.rfind("]")
        if 0 <= list_start < list_end:
            candidates.append(text[list_start : list_end + 1].strip())

        for candidate in candidates:
            if not candidate:
                continue
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue
        return None

    def _has_valid_choices(self, data: dict[str, Any]) -> bool:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return False
        message = choices[0].get("message", {})
        if not isinstance(message, dict):
            return False
        content = message.get("content")
        return isinstance(content, str) and bool(content.strip())
