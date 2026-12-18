"""Konfigurierbarer Text-LLM-Anbieter — TDD RED.

Text-KI (Story, Übersetzungen, Chat, Embeddings) soll per Config von OpenAI
auf ein selbst gehostetes, OpenAI-kompatibles Modell (Ollama) umschaltbar
sein. Moderation, Sicherheitsurteil, Bilder und TTS bleiben bei OpenAI.
Standard bleibt OpenAI, damit bestehende Deployments unverändert laufen.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.adapters.output.ai.llm_client import (
    EmbeddingDimensionError,
    create_openai_client,
    create_text_client,
)
from src.adapters.output.ai.openai_adapter import OpenAIAdapter
from src.adapters.output.persistence.models import DocumentChunkModel
from src.infrastructure.config import Settings

_OLLAMA_URL = "http://ollama:11434/v1"


def _settings(**overrides: object) -> Settings:
    return Settings(environment="development", **overrides)  # type: ignore[arg-type]


class TestLlmSettings:
    def test_defaults_keep_openai(self) -> None:
        s = _settings()
        assert s.llm_base_url == ""
        assert s.llm_is_local is False
        assert s.llm_chat_model == "gpt-4.1-mini"
        assert s.llm_story_model == "gpt-4.1"
        assert s.llm_embedding_model == "text-embedding-3-small"
        assert s.llm_embedding_dimensions == 1536

    def test_image_model_can_be_swapped_without_code_change(self) -> None:
        """OpenAI schaltet Bildmodelle regelmäßig ab — Tausch per IMAGE_MODEL."""
        assert _settings().image_model == "gpt-image-2.6-flare"
        assert _settings(image_model="next-model").image_model == "next-model"

    def test_safety_verdict_model_stays_an_openai_model(self) -> None:
        s = _settings(llm_base_url=_OLLAMA_URL)
        # gpt-4.1-mini schaltet OpenAI am 14.01.2027 ab
        assert s.safety_model == "gpt-6-luna"
        assert s.safety_reasoning_effort == "none"

    def test_reasoning_effort_is_off_by_default(self) -> None:
        """OpenAI-Nicht-Reasoning-Modelle (gpt-4.1) lehnen den Parameter ab."""
        assert _settings().llm_reasoning_effort == ""

    def test_base_url_switches_to_local(self) -> None:
        s = _settings(llm_base_url=_OLLAMA_URL, llm_story_model="qwen3:8b")
        assert s.llm_is_local is True
        assert s.llm_story_model == "qwen3:8b"

    def test_openai_base_url_counts_as_openai(self) -> None:
        assert _settings(llm_base_url="https://api.openai.com/v1").llm_is_local is False

    def test_legacy_env_names_still_apply(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Alte Variablen DEFAULT_CHAT_MODEL / EMBEDDING_MODEL dürfen nicht stumm wegfallen."""
        monkeypatch.setenv("DEFAULT_CHAT_MODEL", "gpt-4.1")
        monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-large")
        s = _settings()
        assert s.llm_chat_model == "gpt-4.1"
        assert s.llm_embedding_model == "text-embedding-3-large"

    def test_default_embedding_dimensions_match_db_column(self) -> None:
        """Vektor-Spalte und Config müssen zusammenpassen, sonst scheitert jeder INSERT."""
        column_dim = DocumentChunkModel.__table__.c.embedding.type.dim
        assert column_dim == _settings().llm_embedding_dimensions


class TestClientFactory:
    def test_text_client_targets_openai_by_default(self) -> None:
        client = create_text_client(_settings(openai_api_key="sk-test-key"))
        assert client.base_url.host == "api.openai.com"
        assert client.api_key == "sk-test-key"

    def test_text_client_targets_ollama_when_configured(self) -> None:
        client = create_text_client(_settings(llm_base_url=_OLLAMA_URL))
        assert client.base_url.host == "ollama"
        assert client.base_url.port == 11434
        # Ollama ignoriert den Key, der Header darf aber nicht leer sein
        assert client.api_key

    def test_local_text_client_never_sends_the_openai_key(self) -> None:
        """Der OpenAI-Key gehört nicht an einen fremden Endpunkt."""
        client = create_text_client(
            _settings(llm_base_url=_OLLAMA_URL, openai_api_key="sk-secret-value")
        )
        assert client.api_key != "sk-secret-value"

    def test_dedicated_llm_key_wins(self) -> None:
        client = create_text_client(_settings(llm_base_url=_OLLAMA_URL, llm_api_key="local-key"))
        assert client.api_key == "local-key"

    def test_text_client_uses_configured_timeout(self) -> None:
        client = create_text_client(
            _settings(llm_timeout_seconds=300.0, openai_api_key="sk-test-key")
        )
        assert client.timeout == 300.0

    def test_openai_client_ignores_local_base_url(self) -> None:
        """Moderation/Sicherheit/Bilder bleiben bei OpenAI, egal wohin Text läuft."""
        client = create_openai_client(
            _settings(llm_base_url=_OLLAMA_URL, openai_api_key="sk-test-key")
        )
        assert client.base_url.host == "api.openai.com"
        assert client.api_key == "sk-test-key"


def _embedding_response(vectors: list[list[float]]) -> MagicMock:
    response = MagicMock()
    response.data = [MagicMock(embedding=v) for v in vectors]
    return response


class TestAdapterOnCentralClient:
    @pytest.mark.asyncio
    async def test_embed_uses_configured_model(self) -> None:
        client = MagicMock()
        client.embeddings.create = AsyncMock(return_value=_embedding_response([[0.1, 0.2]]))
        adapter = OpenAIAdapter(
            client=client,
            default_model="qwen3:8b",
            embedding_model="bge-m3",
            embedding_dimensions=2,
        )

        result = await adapter.embed(["Hallo"])

        assert result == [[0.1, 0.2]]
        assert client.embeddings.create.call_args.kwargs["model"] == "bge-m3"

    @pytest.mark.asyncio
    async def test_embed_rejects_wrong_dimension(self) -> None:
        """Modellwechsel ohne Neuindizierung muss laut scheitern, nicht still kaputte Vektoren speichern."""
        client = MagicMock()
        client.embeddings.create = AsyncMock(return_value=_embedding_response([[0.1] * 768]))
        adapter = OpenAIAdapter(
            client=client,
            default_model="qwen3:8b",
            embedding_model="nomic-embed-text",
            embedding_dimensions=1536,
        )

        with pytest.raises(EmbeddingDimensionError, match="768"):
            await adapter.embed(["Hallo"])

    @pytest.mark.asyncio
    async def test_chat_falls_back_to_default_model(self) -> None:
        completion = MagicMock()
        completion.choices = [MagicMock(message=MagicMock(content="Hallo"))]
        client = MagicMock()
        client.chat.completions.create = AsyncMock(return_value=completion)
        adapter = OpenAIAdapter(client=client, default_model="qwen3:8b")

        stream = await adapter.chat_completion([{"role": "user", "content": "Hi"}], model="")
        parts = [p async for p in stream]

        assert parts == ["Hallo"]
        assert client.chat.completions.create.call_args.kwargs["model"] == "qwen3:8b"
