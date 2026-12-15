"""RAG Step 3: Retrieved chunks + query → prompt → streaming LLM response."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import cast

from openai.types.chat import ChatCompletionMessageParam
from sqlalchemy.ext.asyncio import AsyncSession

from .....infrastructure.config import settings
from ..llm_client import get_text_client, text_call_options
from .retriever import retrieve

SYSTEM_PROMPT = """You are a helpful assistant.
Answer ONLY based on the provided context.
If the context lacks sufficient information, say so honestly."""


async def ask(
    query: str,
    space_id: str,
    db: AsyncSession,
    model: str | None = None,
    top_k: int = 5,
) -> AsyncGenerator[str, None]:
    chunks = await retrieve(query, space_id, db, top_k)
    context = "\n\n---\n\n".join(chunks)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Context:\n{context}\n\nQuestion: {query}"},
    ]
    response = await get_text_client().chat.completions.create(
        model=model or settings.llm_chat_model,
        messages=cast(list[ChatCompletionMessageParam], messages),
        stream=True,
        **text_call_options(),
    )
    async for chunk in response:
        if chunk.choices[0].delta.content:
            yield chunk.choices[0].delta.content
