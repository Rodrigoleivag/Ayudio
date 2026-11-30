"""LLM access. NVIDIA NIM exposes an OpenAI-compatible API (https://integrate.api.nvidia.com/v1),
so the official `openai` client is used with a custom base_url."""

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..config import get_settings
from ..logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON string exactly as produced by the model


@dataclass
class LLMReply:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLM(Protocol):
    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply: ...


class LLMUnavailable(Exception):
    pass


class OpenAICompatibleLLM:
    def __init__(self) -> None:
        from openai import AsyncOpenAI

        s = get_settings()
        if not s.llm_api_key:
            raise LLMUnavailable("LLM_API_KEY is not configured")
        self._client = AsyncOpenAI(
            base_url=s.llm_base_url, api_key=s.llm_api_key, timeout=s.llm_timeout_seconds, max_retries=2
        )
        self._s = s

    async def complete(self, messages, tools):
        from openai import APIError

        try:
            resp = await self._client.chat.completions.create(
                model=self._s.llm_model,
                messages=messages,
                tools=tools or None,
                tool_choice="auto" if tools else None,
                temperature=self._s.llm_temperature,
                max_tokens=self._s.llm_max_tokens,
            )
        except APIError as exc:
            raise LLMUnavailable(str(exc)) from exc
        msg = resp.choices[0].message
        calls = [
            ToolCall(id=tc.id, name=tc.function.name, arguments=tc.function.arguments or "{}")
            for tc in (msg.tool_calls or [])
        ]
        return LLMReply(content=msg.content, tool_calls=calls)


def build_llm() -> LLM | None:
    """None => deterministic menu mode (no AI), used in development without an API key."""
    s = get_settings()
    if s.llm_provider == "mock":
        return None
    try:
        return OpenAICompatibleLLM()
    except LLMUnavailable as exc:
        log.warning("llm_disabled", reason=str(exc))
        return None
