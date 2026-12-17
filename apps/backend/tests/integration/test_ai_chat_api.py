"""Integration tests for the /ai/chat endpoint — written FIRST (TDD RED phase).

The template chat must stream real OpenAI deltas as SSE instead of the old
placeholder — authenticated, with a server-side model allowlist and a message
length cap, gated by the ENABLE_AI feature flag.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from src.adapters.input.api.dependencies import get_user_repository
from src.adapters.input.api.v1.ai import (
    MAX_COMPLETION_TOKENS,
    MAX_CONCURRENT_STREAMS_PER_USER,
    get_ai_client,
    get_ai_usage_repository,
    get_current_user,
    stream_limiter,
)
from src.adapters.input.api.v1.ai import router as ai_router
from src.core.domain.entities.ai_usage import AIUsage
from src.core.domain.entities.user import User, UserRole, UserStatus
from src.infrastructure.config import settings
from src.infrastructure.security import create_access_token

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeAIClient:
    """IAIClient stand-in that records calls and yields canned deltas.

    With fail_after_first_delta=True the stream raises mid-way, simulating a
    provider error after tokens were already produced (and paid for).
    """

    def __init__(self, deltas: list[str], fail_after_first_delta: bool = False) -> None:
        self._deltas = deltas
        self._fail_after_first_delta = fail_after_first_delta
        self.calls: list[dict] = []

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        model: str,
        stream: bool = False,
        max_tokens: int | None = None,
    ) -> AsyncGenerator[str, None]:
        self.calls.append(
            {"messages": messages, "model": model, "stream": stream, "max_tokens": max_tokens}
        )

        async def _gen() -> AsyncGenerator[str, None]:
            for i, delta in enumerate(self._deltas):
                yield delta
                if self._fail_after_first_delta and i == 0:
                    raise RuntimeError("provider stream broke")

        return _gen()

    async def embed(self, texts: list[str], model: str = "") -> list[list[float]]:
        raise NotImplementedError

    async def count_tokens(self, text: str, model: str) -> int:
        return max(1, len(text) // 4)


class FakeUsageRepository:
    def __init__(self, daily_cost_usd: float = 0.0, fail_saves: bool = False) -> None:
        self._daily_cost_usd = daily_cost_usd
        self._fail_saves = fail_saves
        self.saved: list[AIUsage] = []

    async def save(self, usage: AIUsage) -> AIUsage:
        if self._fail_saves:
            raise IntegrityError("INSERT INTO ai_usage ...", {}, Exception("fk violation"))
        self.saved.append(usage)
        return usage

    async def get_daily_cost_usd(self, user_id: str) -> float:
        return self._daily_cost_usd


class OneUserRepository:
    def __init__(self, role: UserRole) -> None:
        self.role = role

    async def get_by_id(self, user_id: str) -> User:
        return User(
            id=user_id,
            email="a@example.com",
            name="A",
            role=self.role,
            status=UserStatus.ACTIVE,
        )


def _make_client(
    fake: FakeAIClient,
    authenticated: bool = True,
    usage_repo: FakeUsageRepository | None = None,
    role: UserRole = UserRole.ADMIN,
) -> TestClient:
    app = FastAPI()
    app.include_router(ai_router, prefix="/api/v1")
    app.dependency_overrides[get_ai_client] = lambda: fake
    app.dependency_overrides[get_ai_usage_repository] = lambda: (
        usage_repo if usage_repo is not None else FakeUsageRepository()
    )
    app.dependency_overrides[get_user_repository] = lambda: OneUserRepository(role)
    if authenticated:
        app.dependency_overrides[get_current_user] = lambda: "user-1"
    return TestClient(app)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestChatEndpoint:
    def test_chat_streams_deltas_as_sse(self) -> None:
        fake = FakeAIClient(deltas=["Hallo", " Welt"])
        client = _make_client(fake)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Sag hallo", "space_id": "space-1"},
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "data: Hallo\n\n" in response.text
        assert "data:  Welt\n\n" in response.text
        assert response.text.endswith("data: [DONE]\n\n")

    def test_chat_passes_message_and_model_to_ai_client(self) -> None:
        fake = FakeAIClient(deltas=["ok"])
        client = _make_client(fake)

        client.post(
            "/api/v1/ai/chat",
            json={"message": "Wie geht's?", "space_id": "space-1", "model": "gpt-4.1"},
        )

        assert len(fake.calls) == 1
        call = fake.calls[0]
        assert call["model"] == "gpt-4.1"
        assert call["stream"] is True
        assert call["messages"][-1] == {"role": "user", "content": "Wie geht's?"}
        assert call["max_tokens"] == MAX_COMPLETION_TOKENS

    def test_chat_returns_404_when_ai_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "enable_ai", False)
        fake = FakeAIClient(deltas=["nie gesendet"])
        client = _make_client(fake)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Hallo", "space_id": "space-1"},
        )

        assert response.status_code == 404
        assert fake.calls == []

    def test_chat_requires_authentication(self) -> None:
        """Without a bearer token the endpoint must reject with 401 — paid
        OpenAI calls must never be reachable anonymously."""
        fake = FakeAIClient(deltas=["nie gesendet"])
        client = _make_client(fake, authenticated=False)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Hallo", "space_id": "space-1"},
        )

        assert response.status_code == 401
        assert fake.calls == []

    def test_chat_is_closed_for_normal_accounts(self) -> None:
        """Der Chat ist nicht moderiert und kostet Geld — auf einer Seite für
        Kinder gehört er nur Admins."""
        fake = FakeAIClient(deltas=["nie gesendet"])
        client = _make_client(fake, role=UserRole.MEMBER)

        response = client.post("/api/v1/ai/chat", json={"message": "Hallo", "space_id": "space-1"})

        assert response.status_code == 403
        assert fake.calls == []

    def test_rag_documents_and_agents_are_closed_for_normal_accounts(self) -> None:
        client = _make_client(FakeAIClient(deltas=[]), role=UserRole.MEMBER)
        base = "/api/v1/ai"
        codes = [
            client.post(f"{base}/rag", json={"query": "q", "space_id": "s"}).status_code,
            client.get(f"{base}/documents?space_id=s").status_code,
            client.post(f"{base}/agents/run", json={"task": "t", "space_id": "s"}).status_code,
            client.get(f"{base}/agents/r1").status_code,
        ]
        assert codes == [403, 403, 403, 403]

    def test_chat_rejects_model_outside_allowlist(self) -> None:
        """Client-controlled model ids must be checked against a server-side
        allowlist — otherwise callers escalate to arbitrary expensive models."""
        fake = FakeAIClient(deltas=["nie gesendet"])
        client = _make_client(fake)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Hallo", "space_id": "space-1", "model": "gpt-999-ultra"},
        )

        assert response.status_code == 400
        assert fake.calls == []

    def test_chat_rejects_overlong_message(self) -> None:
        """Message length is capped to bound per-request token spend."""
        fake = FakeAIClient(deltas=["nie gesendet"])
        client = _make_client(fake)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "x" * 4001, "space_id": "space-1"},
        )

        assert response.status_code == 422
        assert fake.calls == []


class TestChatJwtValidation:
    """Without a dependency override the endpoint must validate real JWTs."""

    def test_chat_accepts_valid_jwt(self) -> None:
        fake = FakeAIClient(deltas=["ok"])
        client = _make_client(fake, authenticated=False)
        token = create_access_token("user-7")

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Hallo", "space_id": "space-1"},
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 200

    def test_chat_rejects_forged_jwt(self) -> None:
        fake = FakeAIClient(deltas=["nie gesendet"])
        client = _make_client(fake, authenticated=False)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Hallo", "space_id": "space-1"},
            headers={"Authorization": "Bearer not.a.real-token"},
        )

        assert response.status_code == 401
        assert fake.calls == []


class TestChatCostLimit:
    def test_chat_returns_429_when_daily_cost_limit_reached(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ai_cost_limit_usd_per_day", 5.0)
        fake = FakeAIClient(deltas=["nie gesendet"])
        usage_repo = FakeUsageRepository(daily_cost_usd=5.0)
        client = _make_client(fake, usage_repo=usage_repo)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Hallo", "space_id": "space-1"},
        )

        assert response.status_code == 429
        assert fake.calls == []
        assert usage_repo.saved == []

    def test_chat_reserves_prompt_cost_before_provider_and_records_completion(self) -> None:
        """Fail-closed accounting: prompt cost is written BEFORE the provider
        call (reservation), completion cost after the stream."""
        fake = FakeAIClient(deltas=["Hallo", " Welt"])
        usage_repo = FakeUsageRepository(daily_cost_usd=0.0)
        client = _make_client(fake, usage_repo=usage_repo)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Sag hallo", "space_id": "space-1", "model": "gpt-4.1"},
        )

        assert response.status_code == 200
        assert len(usage_repo.saved) == 2
        reservation, completion = usage_repo.saved
        for usage in (reservation, completion):
            assert usage.user_id == "user-1"
            assert usage.space_id == "space-1"
            assert usage.model == "gpt-4.1"
            assert usage.feature == "chat"
            assert usage.total_tokens == usage.prompt_tokens + usage.completion_tokens
        assert reservation.prompt_tokens > 0
        assert reservation.completion_tokens == 0
        assert reservation.cost_usd > 0
        assert completion.prompt_tokens == 0
        assert completion.completion_tokens > 0
        assert completion.cost_usd > 0

    def test_chat_rejects_before_provider_when_usage_reservation_fails(self) -> None:
        """An invalid space_id (FK violation) must abort BEFORE any paid
        provider call — never stream for free."""
        fake = FakeAIClient(deltas=["nie gesendet"])
        usage_repo = FakeUsageRepository(fail_saves=True)
        client = _make_client(fake, usage_repo=usage_repo)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Hallo", "space_id": "space-does-not-exist"},
        )

        assert response.status_code == 400
        assert fake.calls == []
        assert stream_limiter._active.get("user-1", 0) == 0

    def test_chat_returns_429_when_user_has_too_many_concurrent_streams(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Concurrent streams per user are capped to bound parallel spend."""
        fake = FakeAIClient(deltas=["nie gesendet"])
        client = _make_client(fake)
        monkeypatch.setitem(stream_limiter._active, "user-1", MAX_CONCURRENT_STREAMS_PER_USER)

        response = client.post(
            "/api/v1/ai/chat",
            json={"message": "Hallo", "space_id": "space-1"},
        )

        assert response.status_code == 429
        assert fake.calls == []

    def test_chat_releases_stream_slot_after_completion(self) -> None:
        """The concurrency slot must be freed on every exit path."""
        fake = FakeAIClient(deltas=["ok"])
        client = _make_client(fake)

        for _ in range(MAX_CONCURRENT_STREAMS_PER_USER + 1):
            response = client.post(
                "/api/v1/ai/chat",
                json={"message": "Hallo", "space_id": "space-1"},
            )
            assert response.status_code == 200

        assert stream_limiter._active.get("user-1", 0) == 0

    def test_chat_records_usage_even_when_stream_breaks_midway(self) -> None:
        """Provider errors mid-stream must not lose the usage already paid for."""
        fake = FakeAIClient(deltas=["Hallo", " Welt"], fail_after_first_delta=True)
        usage_repo = FakeUsageRepository(daily_cost_usd=0.0)
        client = _make_client(fake, usage_repo=usage_repo)

        with pytest.raises(RuntimeError, match="provider stream broke"):
            client.post(
                "/api/v1/ai/chat",
                json={"message": "Sag hallo", "space_id": "space-1"},
            )

        # Reservation (prompt cost) plus the partial completion record
        assert len(usage_repo.saved) == 2
        reservation, completion = usage_repo.saved
        assert reservation.prompt_tokens > 0
        assert reservation.cost_usd > 0
        assert completion.completion_tokens > 0


class TestChatModelFromConfig:
    """Das Chat-Modell kommt aus der LLM-Config — auch ein lokales Ollama-Modell."""

    def test_chat_without_model_uses_configured_chat_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "llm_chat_model", "gpt-4.1")
        fake = FakeAIClient(deltas=["ok"])

        _make_client(fake).post("/api/v1/ai/chat", json={"message": "Hi", "space_id": "s-1"})

        assert fake.calls[0]["model"] == "gpt-4.1"

    def test_local_chat_model_is_allowed_and_free(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "llm_base_url", "http://ollama:11434/v1")
        monkeypatch.setattr(settings, "llm_chat_model", "qwen3:8b")
        fake = FakeAIClient(deltas=["Hallo"])
        usage_repo = FakeUsageRepository()

        response = _make_client(fake, usage_repo=usage_repo).post(
            "/api/v1/ai/chat", json={"message": "Hi", "space_id": "s-1"}
        )

        assert response.status_code == 200
        assert fake.calls[0]["model"] == "qwen3:8b"
        assert usage_repo.saved
        assert all(u.model == "qwen3:8b" and u.cost_usd == 0.0 for u in usage_repo.saved)

    def test_local_mode_rejects_openai_models(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Im lokalen Modus gibt es keinen bezahlten Umweg über OpenAI-Modelle."""
        monkeypatch.setattr(settings, "llm_base_url", "http://ollama:11434/v1")
        monkeypatch.setattr(settings, "llm_chat_model", "qwen3:8b")
        fake = FakeAIClient(deltas=["nie"])

        response = _make_client(fake).post(
            "/api/v1/ai/chat", json={"message": "Hi", "space_id": "s-1", "model": "gpt-4.1"}
        )

        assert response.status_code == 400
        assert fake.calls == []

    def test_ai_client_is_built_on_central_text_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from src.adapters.input.api.v1 import ai as ai_module
        from src.adapters.output.ai.openai_adapter import OpenAIAdapter

        sentinel = object()
        monkeypatch.setattr(ai_module, "get_text_client", lambda: sentinel)
        ai_module.get_ai_client.cache_clear()
        try:
            adapter = ai_module.get_ai_client()
        finally:
            ai_module.get_ai_client.cache_clear()

        assert isinstance(adapter, OpenAIAdapter)
        assert adapter._client is sentinel
