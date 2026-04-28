from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable, Generic, List, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import Settings

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class StructuredOutputError(RuntimeError):
    def __init__(self, message: str, attempts: List[str]) -> None:
        super().__init__(message)
        self.attempts = attempts


@dataclass
class StructuredCallSpec(Generic[SchemaT]):
    schema: Type[SchemaT]
    system_prompt: str
    user_prompt: str
    fallback_factory: Callable[[], SchemaT]
    shrink_prompt: Optional[Callable[[str], str]] = None


class StructuredCaller:
    def __init__(self, settings: Settings, client: Optional[httpx.AsyncClient] = None) -> None:
        self.settings = settings
        self.client = client or self._build_client()

    async def close(self) -> None:
        if not self.client.is_closed:
            await self.client.aclose()

    async def structured_call(self, spec: StructuredCallSpec[SchemaT]) -> SchemaT:
        if self.settings.mock_mode or not self.settings.doubao_api_key:
            return spec.fallback_factory()

        attempts: List[str] = []
        user_prompt = spec.user_prompt
        response_format = self._json_schema_response_format(spec.schema)

        for attempt_index in range(3):
            try:
                payload = {
                    "model": self.settings.doubao_model,
                    "messages": [
                        {"role": "system", "content": spec.system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0 if attempt_index > 0 else 0.2,
                }
                if response_format is not None:
                    payload["response_format"] = response_format
                content = await self._perform_request(payload)
                parsed = json.loads(content)
                return spec.schema.parse_obj(parsed)
            except (json.JSONDecodeError, ValidationError, httpx.HTTPError, KeyError) as exc:
                attempts.append(f"attempt {attempt_index + 1}: {exc}")
                if self._unsupported_response_format_error(exc):
                    response_format = None
                    user_prompt = (
                        f"{spec.user_prompt}\n\n"
                        "只返回严格 JSON，不要输出 Markdown、解释文字或代码块。"
                    )
                    continue
                if attempt_index == 0:
                    user_prompt = (
                        f"{spec.user_prompt}\n\n"
                        "仅返回符合 schema 的 JSON，不要输出额外说明或 Markdown。"
                    )
                    continue
                if attempt_index == 1 and spec.shrink_prompt is not None:
                    user_prompt = spec.shrink_prompt(spec.user_prompt)
                    response_format = None
                    continue
                break

        return spec.fallback_factory()

    async def _perform_request(self, payload: dict) -> str:
        if self.client.is_closed:
            self.client = self._build_client()
        response = await self.client.post(
            "/chat/completions",
            headers={
                "Authorization": f"Bearer {self.settings.doubao_api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        return data["choices"][0]["message"]["content"]

    @staticmethod
    def _json_schema_response_format(schema: Type[BaseModel]) -> dict:
        return {
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__,
                "strict": True,
                "schema": schema.schema(),
            },
        }

    @staticmethod
    def _unsupported_response_format_error(exc: Exception) -> bool:
        if not isinstance(exc, httpx.HTTPStatusError):
            return False
        body = ""
        try:
            body = exc.response.text
        except Exception:
            body = str(exc)
        return "response_format.type" in body and "not supported by this model" in body

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.settings.doubao_timeout_seconds,
            base_url=self.settings.doubao_base_url.rstrip("/"),
        )
