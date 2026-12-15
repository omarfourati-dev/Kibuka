"""RAG und Agents über den zentralen Text-Client — TDD RED.

Vorher legte jedes Modul beim Import ein eigenes AsyncOpenAI() an (fest auf
OpenAI, Import scheiterte ohne OPENAI_API_KEY).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.adapters.output.ai.agents import agent_loop
from src.adapters.output.ai.llm_client import EmbeddingDimensionError
from src.adapters.output.ai.rag import document_ingester, rag_chain, retriever
from src.infrastructure.config import settings


def _embedding_client(dim: int) -> MagicMock:
    client = MagicMock()

    async def create(input: list[str], model: str) -> MagicMock:  # noqa: A002
        response = MagicMock()
        response.data = [MagicMock(embedding=[0.0] * dim) for _ in input]
        return response

    client.embeddings.create = AsyncMock(side_effect=create)
    return client


class TestRetriever:
    @pytest.mark.asyncio
    async def test_query_embedding_uses_configured_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = _embedding_client(settings.llm_embedding_dimensions)
        monkeypatch.setattr(retriever, "get_text_client", lambda: client)
        monkeypatch.setattr(settings, "llm_embedding_model", "bge-m3")
        db = AsyncMock()
        db.execute = AsyncMock(return_value=MagicMock(fetchall=lambda: [("Chunk",)]))

        chunks = await retriever.retrieve("Igel", "space-1", db)

        assert chunks == ["Chunk"]
        assert client.embeddings.create.call_args.kwargs["model"] == "bge-m3"

    @pytest.mark.asyncio
    async def test_wrong_dimension_is_rejected_before_query(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(retriever, "get_text_client", lambda: _embedding_client(768))
        db = AsyncMock()

        with pytest.raises(EmbeddingDimensionError):
            await retriever.retrieve("Igel", "space-1", db)
        db.execute.assert_not_awaited()


class TestIngester:
    @pytest.mark.asyncio
    async def test_embed_texts_uses_configured_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = _embedding_client(settings.llm_embedding_dimensions)
        monkeypatch.setattr(document_ingester, "get_text_client", lambda: client)
        monkeypatch.setattr(settings, "llm_embedding_model", "qwen3-embedding:0.6b")

        vectors = await document_ingester.embed_texts(["a", "b"])

        assert len(vectors) == 2
        assert client.embeddings.create.call_args.kwargs["model"] == "qwen3-embedding:0.6b"


class TestRagChain:
    @pytest.mark.asyncio
    async def test_answer_uses_configured_chat_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fake_retrieve(*args: object, **kwargs: object) -> list[str]:  # noqa: ARG001
            return ["Kontext"]

        async def fake_stream() -> object:
            chunk = MagicMock()
            chunk.choices = [MagicMock(delta=MagicMock(content="Antwort"))]
            yield chunk

        client = MagicMock()
        client.chat.completions.create = AsyncMock(return_value=fake_stream())
        monkeypatch.setattr(rag_chain, "retrieve", fake_retrieve)
        monkeypatch.setattr(rag_chain, "get_text_client", lambda: client)
        monkeypatch.setattr(settings, "llm_chat_model", "qwen3:8b")

        parts = [p async for p in rag_chain.ask("Frage", "space-1", AsyncMock())]

        assert parts == ["Antwort"]
        assert client.chat.completions.create.call_args.kwargs["model"] == "qwen3:8b"


class TestAgentLoop:
    @pytest.mark.asyncio
    async def test_agent_uses_configured_chat_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        message = MagicMock(tool_calls=None, content="fertig")
        message.model_dump = lambda: {"role": "assistant", "content": "fertig"}
        completion = MagicMock(choices=[MagicMock(message=message)])
        client = MagicMock()
        client.chat.completions.create = AsyncMock(return_value=completion)
        monkeypatch.setattr(agent_loop, "get_text_client", lambda: client)
        monkeypatch.setattr(settings, "llm_chat_model", "qwen3:8b")

        result = await agent_loop.run_agent("Aufgabe", available_tools=[])

        assert result == "fertig"
        assert client.chat.completions.create.call_args.kwargs["model"] == "qwen3:8b"


def test_vector_store_module_imports() -> None:
    """Gleicher kaputter Relativ-Import wie retriever (src.adapters.adapters…)."""
    from src.adapters.output.ai.rag import pgvector_store

    assert pgvector_store.PgVectorStore


class TestReasoningEffortOnTextCalls:
    @pytest.mark.asyncio
    async def test_agent_passes_reasoning_effort(self, monkeypatch: pytest.MonkeyPatch) -> None:
        message = MagicMock(tool_calls=None, content="fertig")
        message.model_dump = lambda: {"role": "assistant", "content": "fertig"}
        client = MagicMock()
        client.chat.completions.create = AsyncMock(
            return_value=MagicMock(choices=[MagicMock(message=message)])
        )
        monkeypatch.setattr(agent_loop, "get_text_client", lambda: client)
        monkeypatch.setattr(settings, "llm_reasoning_effort", "none")

        await agent_loop.run_agent("Aufgabe", available_tools=[])

        assert client.chat.completions.create.call_args.kwargs["reasoning_effort"] == "none"

    @pytest.mark.asyncio
    async def test_adapter_passes_reasoning_effort(self) -> None:
        from src.adapters.output.ai.openai_adapter import OpenAIAdapter

        completion = MagicMock(choices=[MagicMock(message=MagicMock(content="ok"))])
        client = MagicMock()
        client.chat.completions.create = AsyncMock(return_value=completion)
        adapter = OpenAIAdapter(client=client, default_model="qwen3.5:4b", reasoning_effort="none")

        stream = await adapter.chat_completion([{"role": "user", "content": "Hi"}], model="")
        _ = [p async for p in stream]

        assert client.chat.completions.create.call_args.kwargs["reasoning_effort"] == "none"

    @pytest.mark.asyncio
    async def test_adapter_omits_reasoning_effort_by_default(self) -> None:
        from src.adapters.output.ai.openai_adapter import OpenAIAdapter

        completion = MagicMock(choices=[MagicMock(message=MagicMock(content="ok"))])
        client = MagicMock()
        client.chat.completions.create = AsyncMock(return_value=completion)
        adapter = OpenAIAdapter(client=client)

        stream = await adapter.chat_completion([{"role": "user", "content": "Hi"}], model="")
        _ = [p async for p in stream]

        assert "reasoning_effort" not in client.chat.completions.create.call_args.kwargs
