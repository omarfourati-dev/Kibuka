"""
ReAct Agent Loop: Think → Act (tool call) → Observe → repeat.
Uses OpenAI-compatible function calling on the central text LLM
(OpenAI or Ollama). No LangChain/LlamaIndex.
"""

from __future__ import annotations

import json
from typing import Any, cast

from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam

from .....infrastructure.config import settings
from ..llm_client import get_text_client, text_call_options
from .tool_registry import execute_tool, get_tools

MAX_ITERATIONS = 10


async def run_agent(
    task: str,
    available_tools: list[str],
    context: dict[str, Any] | None = None,
) -> str:
    tools = get_tools(available_tools)
    messages: list[dict[str, Any]] = []

    if context:
        messages.append({"role": "system", "content": str(context)})
    messages.append({"role": "user", "content": task})

    for _ in range(MAX_ITERATIONS):
        response = await get_text_client().chat.completions.create(
            model=settings.llm_chat_model,
            messages=cast(list[ChatCompletionMessageParam], messages),
            tools=cast(list[ChatCompletionToolParam], tools),
            tool_choice="auto",
            **text_call_options(),
        )
        message = response.choices[0].message
        messages.append(message.model_dump())

        if not message.tool_calls:
            return message.content or ""

        for tool_call in message.tool_calls:
            if not hasattr(tool_call, "function"):
                continue
            result = await execute_tool(
                tool_call.function.name,
                json.loads(tool_call.function.arguments),
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": str(result),
                }
            )

    return "Agent reached maximum iteration limit."
