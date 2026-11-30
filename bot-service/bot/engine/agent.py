"""LLM agent loop with correct tool-calling protocol:
user -> assistant(tool_calls) -> tool(result, tool_call_id) ... -> assistant(final text)."""

import json
from dataclasses import dataclass

from ..logging_setup import get_logger
from .llm import LLM, LLMUnavailable
from .tools import TOOL_SPECS, ToolContext, run_tool

log = get_logger(__name__)
TOOL_RESULT_HISTORY_CHARS = 2500


@dataclass
class AgentResult:
    text: str
    proposed: bool = False
    handoff: bool = False


def trim_history(history: list[dict], max_messages: int) -> list[dict]:
    """Keep the most recent messages, cutting only at a user message so that every tool result
    stays paired with the assistant message that requested it."""
    if len(history) <= max_messages:
        return history
    cut = len(history) - max_messages
    while cut < len(history) and history[cut].get("role") != "user":
        cut += 1
    return history[cut:]


async def run_agent(
    llm: LLM, system_prompt: str, history: list[dict], user_text: str, ctx: ToolContext, max_rounds: int
) -> AgentResult:
    history.append({"role": "user", "content": user_text})
    for _ in range(max_rounds):
        reply = await llm.complete([{"role": "system", "content": system_prompt}, *history], TOOL_SPECS)
        if not reply.tool_calls:
            text = (reply.content or "").strip()
            history.append({"role": "assistant", "content": text})
            return AgentResult(text=text, proposed=ctx.proposed, handoff=ctx.handoff_requested)
        history.append(
            {
                "role": "assistant",
                "content": reply.content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": tc.arguments}}
                    for tc in reply.tool_calls
                ],
            }
        )
        for tc in reply.tool_calls:
            result = await run_tool(ctx, tc.name, tc.arguments)
            log.info("tool_call", tool=tc.name, ok="error" not in result)
            history.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str)[:TOOL_RESULT_HISTORY_CHARS],
                }
            )
        if ctx.handoff_requested:
            break
    # Too many rounds (or handoff): make sure the transcript ends with an assistant turn.
    text = "" if ctx.handoff_requested else "Disculpa, no logré completar eso. ¿Me lo puedes decir de otra forma?"
    history.append({"role": "assistant", "content": text})
    return AgentResult(text=text, proposed=ctx.proposed, handoff=ctx.handoff_requested)


__all__ = ["AgentResult", "LLMUnavailable", "run_agent", "trim_history"]
