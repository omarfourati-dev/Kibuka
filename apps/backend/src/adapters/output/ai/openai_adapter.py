from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any, cast

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam

from ....core.ports.output.i_ai_client import IAIClient
from .llm_client import check_embedding_dimensions


class OpenAIAdapter(IAIClient):
    """IAIClient über jeden OpenAI-kompatiblen Endpunkt (OpenAI oder Ollama).

    Den Client liefert die zentrale Fabrik in ``llm_client``.
    """

    def __init__(
        self,
        client: AsyncOpenAI,
        default_model: str = "gpt-4.1-mini",
        embedding_model: str = "text-embedding-3-small",
        embedding_dimensions: int | None = None,
        reasoning_effort: str = "",
    ) -> None:
        self._client = client
        self._default_model = default_model
        self._embedding_model = embedding_model
        self._embedding_dimensions = embedding_dimensions
        self._options: dict[str, Any] = (
            {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
        )

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        model: str,
        stream: bool = False,
        max_tokens: int | None = None,
    ) -> AsyncGenerator[str, None]:
        async def _stream() -> AsyncGenerator[str, None]:
            response = await self._client.chat.completions.create(
                model=model or self._default_model,
                messages=cast(list[ChatCompletionMessageParam], messages),
                stream=True,
                max_tokens=max_tokens,
                **self._options,
            )
            async for chunk in response:
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta

        async def _no_stream() -> AsyncGenerator[str, None]:
            response = await self._client.chat.completions.create(
                model=model or self._default_model,
                messages=cast(list[ChatCompletionMessageParam], messages),
                stream=False,
                max_tokens=max_tokens,
                **self._options,
            )
            yield response.choices[0].message.content or ""

        return _stream() if stream else _no_stream()

    async def embed(self, texts: list[str], model: str = "") -> list[list[float]]:
        response = await self._client.embeddings.create(
            input=texts, model=model or self._embedding_model
        )
        vectors = [item.embedding for item in response.data]
        if self._embedding_dimensions is None:
            return vectors
        return check_embedding_dimensions(vectors, self._embedding_dimensions)

    async def count_tokens(self, text: str, model: str) -> int:
        import tiktoken

        try:
            enc = tiktoken.encoding_for_model(model)
        except KeyError:
            enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
