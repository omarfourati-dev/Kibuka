"""Schutz des Sandbox-Skripts: nie Live-Schlüssel, nie fremde Webhooks auslösen."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.stripe_sandbox_check import SandboxRefused, load_test_key, refuse_foreign_webhooks


def _file(tmp_path: Path, data: object) -> Path:
    path = tmp_path / "store.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_accepts_a_test_key(tmp_path: Path) -> None:
    store = _file(tmp_path, {"stripe_test": {"secret_key": "sk_test_abc"}})
    assert load_test_key(store) == "sk_test_abc"


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"stripe_test": "sk_test_abc"},
        {"stripe_test": {"secret_key": ""}},
        {"stripe_test": {"secret_key": "sk_live_geheim"}},
        {"stripe_test": {"secret_key": "rk_live_geheim"}},
        {"stripe_test": {"secret_key": "irgendwas_geheim"}},
    ],
)
def test_refuses_everything_else_without_leaking_it(tmp_path: Path, data: object) -> None:
    with pytest.raises(SandboxRefused) as refused:
        load_test_key(_file(tmp_path, data))
    assert "geheim" not in str(refused.value)


def test_refuses_when_the_store_is_missing(tmp_path: Path) -> None:
    with pytest.raises(SandboxRefused):
        load_test_key(tmp_path / "missing.json")


def test_refuses_a_sandbox_that_is_wired_to_a_server() -> None:
    """Sonst landen die Testkäufe im Webhook der laufenden Website."""
    refuse_foreign_webhooks([("https://example.com/hook", "disabled")])
    with pytest.raises(SandboxRefused):
        refuse_foreign_webhooks([("https://kibuka.example/hook", "enabled")])


def test_ignores_spaces_around_the_key(tmp_path: Path) -> None:
    store = _file(tmp_path, {"stripe_test": {"secret_key": " sk_test_abc\n"}})
    assert load_test_key(store) == "sk_test_abc"


@pytest.mark.parametrize(
    ("key", "kind"),
    [
        ("sk_live_geheim", "LIVE"),
        ("rk_live_geheim", "LIVE"),
        ("pk_live_geheim", "veröffentlichbar"),
        ("pk_test_geheim", "veröffentlichbar"),
        ("rk_test_geheim", "eingeschränkt"),
        ("whsec_geheim", "Webhook"),
        ("geheim", "unbekannt"),
    ],
)
def test_says_which_kind_of_key_was_stored(tmp_path: Path, key: str, kind: str) -> None:
    with pytest.raises(SandboxRefused, match=kind) as refused:
        load_test_key(_file(tmp_path, {"stripe_test": {"secret_key": key}}))
    assert "geheim" not in str(refused.value)
