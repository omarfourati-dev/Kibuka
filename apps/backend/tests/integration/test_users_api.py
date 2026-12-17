"""TDD RED: /users/me war ein NotImplementedError-Platzhalter (Live-500).

Settings-Seite und die DSGVO-Pflichten (Art. 17 Löschung, Art. 20 Export)
brauchen echte Routen: get/patch/delete /users/me + /users/me/export.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.adapters.input.api.dependencies import get_current_user, get_user_repository
from src.adapters.input.api.v1.billing import get_billing_adapter, get_subscription_repository
from src.adapters.input.api.v1.users import get_personal_data_repository
from src.adapters.input.api.v1.users import router as users_router
from src.core.domain.entities.purchase import BookSubscription, BookSubscriptionStatus
from src.core.domain.entities.user import User, UserRole, UserStatus

USER_ID = "user-1"


class FakeUserRepo:
    def __init__(self) -> None:
        self.users: dict[str, User] = {
            USER_ID: User(
                id=USER_ID,
                email="omar@example.com",
                name="Omar",
                role=UserRole.MEMBER,
                status=UserStatus.ACTIVE,
                avatar_url=None,
            )
        }
        self.deleted: list[str] = []
        self.anonymized: list[str] = []

    async def get_by_id(self, user_id: str) -> User | None:
        user = self.users.get(user_id)
        if user and user.deleted_at is None:
            return user
        return None

    async def save(self, user: User) -> User:
        self.users[user.id] = user
        return user

    async def delete(self, user_id: str) -> None:
        self.deleted.append(user_id)

    async def anonymize(self, user_id: str) -> None:
        self.anonymized.append(user_id)


class FakeSubscriptionRepo:
    def __init__(self, sub: BookSubscription | None = None) -> None:
        self.sub = sub

    async def get_current_for_user(self, user_id: str) -> BookSubscription | None:
        return self.sub if self.sub and self.sub.user_id == user_id else None


class FakeCanceller:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.cancelled: list[str] = []

    async def cancel_at_period_end(self, stripe_subscription_id: str) -> datetime | None:
        if self.fail:
            raise RuntimeError("stripe down")
        self.cancelled.append(stripe_subscription_id)
        return None


class FakePersonalData:
    def __init__(self) -> None:
        self.erased: list[str] = []

    async def erase(self, user_id: str) -> None:
        self.erased.append(user_id)

    async def export(self, user_id: str) -> dict[str, list[dict[str, object]]]:
        return {"child_profiles": [{"name": "Mia", "owner": user_id}]}


def _active_sub(**overrides: object) -> BookSubscription:
    data: dict[str, object] = {
        "id": "sub-row-1",
        "user_id": USER_ID,
        "plan": "monthly",
        "status": BookSubscriptionStatus.ACTIVE,
        "stripe_subscription_id": "sub_123",
        "current_period_end": datetime.now(UTC) + timedelta(days=10),
    }
    data.update(overrides)
    return BookSubscription(**data)  # type: ignore[arg-type]


def _build_client(
    repo: FakeUserRepo | None = None,
    authenticated: bool = True,
    subs: FakeSubscriptionRepo | None = None,
    canceller: FakeCanceller | None = None,
    personal: FakePersonalData | None = None,
) -> tuple[TestClient, FakeUserRepo]:
    repo = repo or FakeUserRepo()
    subs = subs or FakeSubscriptionRepo()
    canceller = canceller or FakeCanceller()
    personal = personal or FakePersonalData()
    app = FastAPI()
    app.include_router(users_router, prefix="/api/v1")
    app.dependency_overrides[get_user_repository] = lambda: repo
    app.dependency_overrides[get_subscription_repository] = lambda: subs
    app.dependency_overrides[get_billing_adapter] = lambda: canceller
    app.dependency_overrides[get_personal_data_repository] = lambda: personal
    if authenticated:
        app.dependency_overrides[get_current_user] = lambda: USER_ID
    return TestClient(app, raise_server_exceptions=False), repo


class TestGetMe:
    def test_requires_auth(self) -> None:
        client, _ = _build_client(authenticated=False)
        assert client.get("/api/v1/users/me").status_code == 401

    def test_returns_profile(self) -> None:
        client, _ = _build_client()
        response = client.get("/api/v1/users/me")
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == USER_ID
        assert data["email"] == "omar@example.com"
        assert data["name"] == "Omar"
        assert data["role"] == "member"

    def test_unknown_user_gets_401(self) -> None:
        repo = FakeUserRepo()
        repo.users.clear()
        client, _ = _build_client(repo=repo)
        assert client.get("/api/v1/users/me").status_code == 401


class TestUpdateMe:
    def test_updates_name_and_avatar(self) -> None:
        client, repo = _build_client()
        response = client.patch(
            "/api/v1/users/me",
            json={"name": "Omar F.", "avatar_url": "https://cdn.example.com/a.png"},
        )
        assert response.status_code == 200
        assert response.json()["name"] == "Omar F."
        assert repo.users[USER_ID].name == "Omar F."
        assert repo.users[USER_ID].avatar_url == "https://cdn.example.com/a.png"

    def test_partial_update_keeps_other_fields(self) -> None:
        client, repo = _build_client()
        client.patch("/api/v1/users/me", json={"name": "Nur Name"})
        assert repo.users[USER_ID].name == "Nur Name"
        assert repo.users[USER_ID].email == "omar@example.com"


class TestDeleteMe:
    def test_soft_deletes_and_anonymizes(self) -> None:
        client, repo = _build_client()
        response = client.delete("/api/v1/users/me")
        assert response.status_code == 204
        assert USER_ID in repo.anonymized
        assert USER_ID in repo.deleted

    def test_erases_child_profiles_chats_and_the_rest(self) -> None:
        personal = FakePersonalData()
        client, _ = _build_client(personal=personal)
        assert client.delete("/api/v1/users/me").status_code == 204
        assert personal.erased == [USER_ID]

    def test_keeps_personal_data_when_the_account_stays(self) -> None:
        personal = FakePersonalData()
        client, _ = _build_client(
            subs=FakeSubscriptionRepo(_active_sub()),
            canceller=FakeCanceller(fail=True),
            personal=personal,
        )
        assert client.delete("/api/v1/users/me").status_code == 502
        assert personal.erased == []

    def test_cancels_active_stripe_subscription_before_deleting(self) -> None:
        """Vorher lief die Abbuchung nach dem Löschen weiter — und weil das
        Konto anonymisiert war, fand auch der Kündigungsbutton das Abo nicht mehr."""
        canceller = FakeCanceller()
        client, repo = _build_client(subs=FakeSubscriptionRepo(_active_sub()), canceller=canceller)

        response = client.delete("/api/v1/users/me")

        assert response.status_code == 204
        assert canceller.cancelled == ["sub_123"]
        assert USER_ID in repo.deleted

    def test_keeps_account_when_stripe_cancellation_fails(self) -> None:
        """Lieber Löschung ablehnen (Nutzer kann erneut versuchen) als ein
        nicht mehr kündbares Abo hinterlassen."""
        client, repo = _build_client(
            subs=FakeSubscriptionRepo(_active_sub()), canceller=FakeCanceller(fail=True)
        )

        response = client.delete("/api/v1/users/me")

        assert response.status_code == 502
        assert repo.anonymized == []
        assert repo.deleted == []

    def test_skips_stripe_when_subscription_already_ends(self) -> None:
        canceller = FakeCanceller()
        client, repo = _build_client(
            subs=FakeSubscriptionRepo(_active_sub(cancel_at_period_end=True)),
            canceller=canceller,
        )

        response = client.delete("/api/v1/users/me")

        assert response.status_code == 204
        assert canceller.cancelled == []
        assert USER_ID in repo.deleted

    def test_inactive_subscription_is_not_touched(self) -> None:
        canceller = FakeCanceller()
        client, _ = _build_client(
            subs=FakeSubscriptionRepo(_active_sub(status=BookSubscriptionStatus.CANCELED)),
            canceller=canceller,
        )

        assert client.delete("/api/v1/users/me").status_code == 204
        assert canceller.cancelled == []


class TestExportMe:
    def test_exports_profile_as_json(self) -> None:
        client, _ = _build_client()
        response = client.get("/api/v1/users/me/export")
        assert response.status_code == 200
        data = response.json()
        assert data["user"]["email"] == "omar@example.com"
        assert data["user"]["id"] == USER_ID

    def test_exports_child_profiles_too(self) -> None:
        client, _ = _build_client()
        data = client.get("/api/v1/users/me/export").json()
        assert data["child_profiles"] == [{"name": "Mia", "owner": USER_ID}]
