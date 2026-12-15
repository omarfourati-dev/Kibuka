"""Zentrale Fabrik für alle KI-Clients.

Zwei Rollen, bewusst getrennt:

* **Text-Client** — Story, Übersetzungen, Chat, RAG, Agents, Embeddings.
  Zeigt auf OpenAI oder, per ``LLM_BASE_URL``, auf ein selbst gehostetes
  OpenAI-kompatibles Modell (Ollama).
* **OpenAI-Client** — Moderation, Sicherheitsurteil, Bilder, (TTS läuft über
  Google). Bleibt immer bei OpenAI: Kindersicherheit hängt nie allein an einem
  kleinen lokalen Modell, und ohne GPU ist lokale Bilderzeugung zu langsam.

Kein Modul legt mehr eine eigene ``AsyncOpenAI()``-Instanz an.
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, Any

from openai import AsyncOpenAI

# Module import (not the names): settings is read at call time, so tests can
# swap or monkeypatch it and nothing is evaluated at import.
from ....infrastructure import config as _config

if TYPE_CHECKING:
    from ....infrastructure.config import Settings

#: Platzhalter-Key für lokale Endpunkte: Ollama prüft ihn nicht, das SDK
#: verlangt aber einen nicht-leeren Wert.
_LOCAL_PLACEHOLDER_KEY = "local-llm"


class EmbeddingDimensionError(RuntimeError):
    """Embedding-Modell liefert eine andere Dimension als die Vektor-Spalte."""


def check_embedding_dimensions(vectors: list[list[float]], expected: int) -> list[list[float]]:
    """Fail loud when the model's vector size does not fit the pgvector column."""
    for vector in vectors:
        if len(vector) != expected:
            raise EmbeddingDimensionError(
                f"Embedding-Modell liefert {len(vector)} Dimensionen, die "
                f"Vektor-Spalte erwartet {expected}. Vor einem Modellwechsel "
                "Spalte migrieren und alle Chunks neu indizieren "
                "(docs/architecture/decisions/ADR-007-self-hosted-text-llm.md)."
            )
    return vectors


def create_text_client(cfg: Settings) -> AsyncOpenAI:
    """Client für Text-KI — OpenAI oder lokaler OpenAI-kompatibler Endpunkt."""
    if cfg.llm_is_local:
        # Der OpenAI-Key verlässt nie den Weg zu OpenAI.
        api_key = cfg.llm_api_key or _LOCAL_PLACEHOLDER_KEY
        return AsyncOpenAI(
            base_url=cfg.llm_base_url, api_key=api_key, timeout=cfg.llm_timeout_seconds
        )
    return AsyncOpenAI(
        base_url=cfg.llm_base_url or None,
        api_key=cfg.llm_api_key or cfg.openai_api_key,
        timeout=cfg.llm_timeout_seconds,
    )


def create_openai_client(cfg: Settings) -> AsyncOpenAI:
    """Client für alles, was bei OpenAI bleiben muss (Moderation, Sicherheit, Bilder)."""
    return AsyncOpenAI(api_key=cfg.openai_api_key)


@cache
def get_text_client() -> AsyncOpenAI:
    """Prozessweit geteilter Text-Client (ein Connection-Pool)."""
    return create_text_client(_config.settings)


def text_call_options() -> dict[str, Any]:
    """Zusatzparameter für Aufrufe an den Text-Client (nie an OpenAI-Pflichtteile)."""
    if _config.settings.llm_reasoning_effort:
        return {"reasoning_effort": _config.settings.llm_reasoning_effort}
    return {}


async def embed_with(client: AsyncOpenAI, texts: list[str]) -> list[list[float]]:
    """Embeddings mit dem konfigurierten Modell, Dimension geprüft."""
    cfg = _config.settings
    response = await client.embeddings.create(input=texts, model=cfg.llm_embedding_model)
    vectors = [item.embedding for item in response.data]
    return check_embedding_dimensions(vectors, cfg.llm_embedding_dimensions)
