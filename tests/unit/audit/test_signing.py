"""Unit tests for cemaf.audit.signing and cemaf.audit.models_v2."""

from __future__ import annotations

import base64
import os
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _gen_ed25519_seed() -> bytes:
    """Generate a fresh random 32-byte Ed25519 seed."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: PLC0415

    key = Ed25519PrivateKey.generate()
    return key.private_bytes_raw()


def _seed_to_b64(seed: bytes) -> str:
    return base64.b64encode(seed).decode()


@pytest.fixture
def env_key_provider(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Provide a live EnvKeyProvider backed by a freshly generated key."""
    from cemaf.audit.signing import EnvKeyProvider  # noqa: PLC0415

    seed = _gen_ed25519_seed()
    monkeypatch.setenv("CEMAF_SIGNING_KEY_TESTKEY", _seed_to_b64(seed))
    return EnvKeyProvider("testkey")


@pytest.fixture
def sample_entry() -> Any:
    """Return a minimal AuditEntry for testing."""
    from cemaf.audit.models import AuditEntry, AuditEntryType  # noqa: PLC0415

    return AuditEntry.create(
        type=AuditEntryType.NODE_EXECUTED,
        run_id="run_test_001",
        source="test_agent",
        payload={"node": "step_1", "status": "ok"},
        metadata={"env": "test"},
    )


@pytest.fixture
def registry(env_key_provider: Any) -> Any:
    """Return a SigningKeyRegistry with a single provider."""
    from cemaf.audit.signing import SigningKeyRegistry  # noqa: PLC0415

    return SigningKeyRegistry(
        providers={"testkey": env_key_provider},
        current_key_id="testkey",
    )


# ---------------------------------------------------------------------------
# EnvKeyProvider
# ---------------------------------------------------------------------------


def test_env_provider_signs_and_verifies(env_key_provider: Any, sample_entry: Any) -> None:
    from cemaf.audit.signing import _canonical_payload  # noqa: PLC0415

    payload = _canonical_payload(sample_entry)
    sig = env_key_provider.sign(payload)

    assert isinstance(sig, bytes)
    assert len(sig) == 64
    assert env_key_provider.verify(payload, sig) is True


def test_tampered_payload_fails(env_key_provider: Any, sample_entry: Any) -> None:
    from cemaf.audit.signing import _canonical_payload  # noqa: PLC0415

    payload = _canonical_payload(sample_entry)
    sig = env_key_provider.sign(payload)

    tampered = payload[:-1] + bytes([payload[-1] ^ 0xFF])
    assert env_key_provider.verify(tampered, sig) is False


def test_tampered_signature_fails(env_key_provider: Any, sample_entry: Any) -> None:
    from cemaf.audit.signing import _canonical_payload  # noqa: PLC0415

    payload = _canonical_payload(sample_entry)
    sig = env_key_provider.sign(payload)

    bad_sig = bytes([b ^ 0x01 for b in sig])
    assert env_key_provider.verify(payload, bad_sig) is False


def test_env_provider_raises_without_env_var() -> None:
    from cemaf.audit.signing import EnvKeyProvider  # noqa: PLC0415

    env_var = "CEMAF_SIGNING_KEY_NONEXISTENT_XYZ"
    os.environ.pop(env_var, None)  # ensure absent

    with pytest.raises(EnvironmentError, match="CEMAF_SIGNING_KEY_NONEXISTENT_XYZ"):
        EnvKeyProvider("nonexistent_xyz")


# ---------------------------------------------------------------------------
# SigningKeyRegistry
# ---------------------------------------------------------------------------


def test_registry_signs_audit_entry(registry: Any, sample_entry: Any) -> None:
    from cemaf.audit.models_v2 import SignedAuditEntry  # noqa: PLC0415

    signed = registry.sign(sample_entry)

    assert isinstance(signed, SignedAuditEntry)
    assert signed.signature != b""
    assert len(signed.signature) == 64
    assert signed.signer_key_id == "testkey"
    assert signed.id == sample_entry.id


def test_registry_verify_valid_entry(registry: Any, sample_entry: Any) -> None:
    signed = registry.sign(sample_entry)
    assert registry.verify(signed) is True


def test_registry_verify_tampered_fails(registry: Any, sample_entry: Any) -> None:
    from cemaf.audit.models_v2 import SignedAuditEntry  # noqa: PLC0415

    signed = registry.sign(sample_entry)
    # Flip one bit of the signature
    bad_sig = bytes([b ^ 0x01 for b in signed.signature])
    tampered = SignedAuditEntry.from_audit_entry(
        entry=signed.to_audit_entry(),
        signature=bad_sig,
        signer_key_id=signed.signer_key_id,
    )
    assert registry.verify(tampered) is False


def test_registry_verify_unknown_key_id_returns_false(registry: Any, sample_entry: Any) -> None:
    from cemaf.audit.models_v2 import SignedAuditEntry  # noqa: PLC0415

    signed = registry.sign(sample_entry)
    # Replace signer_key_id with an unknown key
    mismatched = SignedAuditEntry.from_audit_entry(
        entry=signed.to_audit_entry(),
        signature=signed.signature,
        signer_key_id="unknown_key_xyz",
    )
    assert registry.verify(mismatched) is False


# ---------------------------------------------------------------------------
# verify_any — key rotation
# ---------------------------------------------------------------------------


def test_verify_any_survives_key_rotation(
    monkeypatch: pytest.MonkeyPatch,
    sample_entry: Any,
) -> None:
    """Old entry signed by key_A can still be verified when key_B is the current key."""
    from cemaf.audit.signing import EnvKeyProvider, SigningKeyRegistry  # noqa: PLC0415

    seed_a = _gen_ed25519_seed()
    seed_b = _gen_ed25519_seed()

    monkeypatch.setenv("CEMAF_SIGNING_KEY_KEY_A", _seed_to_b64(seed_a))
    monkeypatch.setenv("CEMAF_SIGNING_KEY_KEY_B", _seed_to_b64(seed_b))

    provider_a = EnvKeyProvider("key_a")
    provider_b = EnvKeyProvider("key_b")

    # Registry with key_a as current signer
    registry_old = SigningKeyRegistry(
        providers={"key_a": provider_a},
        current_key_id="key_a",
    )
    old_entry = registry_old.sign(sample_entry)

    # After rotation: both keys registered, key_b is now current
    registry_new = SigningKeyRegistry(
        providers={"key_a": provider_a, "key_b": provider_b},
        current_key_id="key_b",
    )

    # verify() uses the signer_key_id from the entry — still works
    assert registry_new.verify(old_entry) is True
    # verify_any() also works
    assert registry_new.verify_any(old_entry) is True


# ---------------------------------------------------------------------------
# Canonical serialization determinism
# ---------------------------------------------------------------------------


def test_canonical_serialization_deterministic(sample_entry: Any) -> None:
    """_canonical_payload must produce identical bytes on repeated calls."""
    from cemaf.audit.signing import _canonical_payload  # noqa: PLC0415

    payload_1 = _canonical_payload(sample_entry)
    payload_2 = _canonical_payload(sample_entry)

    assert payload_1 == payload_2
    assert isinstance(payload_1, bytes)


def test_canonical_serialization_is_valid_json(sample_entry: Any) -> None:
    """The canonical payload must be valid UTF-8 JSON with expected keys."""
    import json  # noqa: PLC0415

    from cemaf.audit.signing import _canonical_payload  # noqa: PLC0415

    payload = _canonical_payload(sample_entry)
    doc = json.loads(payload.decode("utf-8"))

    expected_keys = {"id", "type", "timestamp", "run_id", "source", "correlation_id", "payload", "metadata"}
    assert expected_keys == set(doc.keys())


# ---------------------------------------------------------------------------
# SignedAuditEntry.from_audit_entry round-trip
# ---------------------------------------------------------------------------


def test_signed_audit_entry_roundtrip(registry: Any, sample_entry: Any) -> None:
    signed = registry.sign(sample_entry)
    restored = signed.to_audit_entry()

    assert restored.id == sample_entry.id
    assert restored.type == sample_entry.type
    assert restored.run_id == sample_entry.run_id
    assert restored.payload == sample_entry.payload


# ---------------------------------------------------------------------------
# What the signature covers
# ---------------------------------------------------------------------------


def _fixed_entry(*, actor: Any = None, payload: Any = None) -> Any:
    from datetime import UTC, datetime

    from cemaf.audit.models import AuditEntry, AuditEntryType

    return AuditEntry(
        id="audit_fixed",
        type=AuditEntryType.NODE_EXECUTED,
        timestamp=datetime(2026, 12, 1, tzinfo=UTC),
        run_id="run-1",
        source="dag_executor",
        correlation_id="run-1",
        payload={"node_id": "draft"} if payload is None else payload,
        metadata={},
        actor=actor,
    )


def test_an_entry_without_an_actor_keeps_the_form_signed_before_actors_were_covered() -> None:
    from cemaf.audit.signing import _canonical_payload

    assert _canonical_payload(_fixed_entry()) == (
        b'{"correlation_id":"run-1","id":"audit_fixed","metadata":{},"payload":{"node_id":"draft"},'
        b'"run_id":"run-1","source":"dag_executor","timestamp":"2026-12-01T00:00:00+00:00",'
        b'"type":"node.executed"}'
    )


def test_the_actor_is_covered_by_the_signature(registry: Any) -> None:
    from dataclasses import replace

    from cemaf.audit.models import Actor, ActorKind

    drafter = Actor(kind=ActorKind.AGENT, id="drafter", resolved_from="payload.agent_id")
    signed = registry.sign(_fixed_entry(actor=drafter))

    assert signed.actor == drafter
    assert registry.verify(signed)
    assert signed.to_audit_entry().actor == drafter
    reattributed = replace(signed, actor=replace(drafter, id="someone-else"))
    assert not registry.verify(reattributed)
    assert not registry.verify(replace(signed, actor=None))
    assert not registry.verify(replace(registry.sign(_fixed_entry()), actor=drafter))


def test_a_rewritten_signer_key_id_fails_verification_under_that_key(
    env_key_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    from cemaf.audit.signing import EnvKeyProvider, SigningKeyRegistry

    monkeypatch.setenv("CEMAF_SIGNING_KEY_SECOND", _seed_to_b64(_gen_ed25519_seed()))
    both = SigningKeyRegistry(
        providers={env_key_provider.key_id: env_key_provider, "second": EnvKeyProvider("second")},
        current_key_id=env_key_provider.key_id,
    )
    signed = both.sign(_fixed_entry())
    relabelled = replace(signed, signer_key_id="second")

    assert both.verify(signed)
    assert not both.verify(relabelled)
    assert both.verify_any(relabelled)  # verify_any ignores the key id; verify_chain no longer uses it


@pytest.mark.parametrize(
    "payload",
    [
        {"score": float("nan")},
        {"score": float("inf")},
        {1: "integer key"},
        {"when": __import__("datetime").datetime(2026, 12, 1)},
        {"tags": {"a", "b"}},
        {"nested": [{"deep": object()}]},
    ],
    ids=["nan", "infinity", "integer-key", "datetime", "set", "object"],
)
def test_a_payload_with_no_single_json_form_cannot_be_signed(registry: Any, payload: Any) -> None:
    from cemaf.audit.exceptions import UnsignablePayload

    with pytest.raises(UnsignablePayload):
        registry.sign(_fixed_entry(payload=payload))


def test_values_a_database_rewrites_are_signed_in_the_form_they_come_back_in() -> None:
    from cemaf.audit.signing import _canonical_payload

    as_written = _fixed_entry(
        payload={"big": 1e20, "inexact": 1e23, "edge": 1e16, "zero": -0.0, "small": 1e-7, "plain": 1.5}
    )
    as_read_back = _fixed_entry(
        payload={"big": 10**20, "inexact": 10**23, "edge": 10**16, "zero": 0.0, "small": 1e-7, "plain": 1.5}
    )

    assert _canonical_payload(as_written) == _canonical_payload(as_read_back)


def test_the_same_instant_in_another_time_zone_signs_the_same() -> None:
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta, timezone

    from cemaf.audit.signing import _canonical_payload

    utc = _fixed_entry()
    plus_two = replace(utc, timestamp=datetime(2026, 12, 1, 2, tzinfo=timezone(timedelta(hours=2))))

    assert plus_two.timestamp == utc.timestamp
    assert _canonical_payload(plus_two) == _canonical_payload(utc)
    assert utc.timestamp.tzinfo is UTC


@pytest.mark.parametrize(
    "payload",
    [
        {"n": 10**5000},
        {"text": "a\x00b"},
        {"text": "\ud800"},
        {"\ud800": "key"},
        [],
        "not an object",
    ],
    ids=["five-thousand-digits", "nul", "lone-surrogate", "surrogate-key", "list", "string"],
)
def test_an_entry_that_cannot_be_stored_or_read_back_cannot_be_signed(registry: Any, payload: Any) -> None:
    from cemaf.audit.exceptions import UnsignablePayload

    with pytest.raises(UnsignablePayload):
        registry.sign(_fixed_entry(payload=payload))


def test_a_cyclic_or_bottomless_payload_cannot_be_signed(registry: Any) -> None:
    from cemaf.audit.exceptions import UnsignablePayload

    cyclic: dict[str, Any] = {}
    cyclic["self"] = cyclic

    with pytest.raises(UnsignablePayload):
        registry.sign(_fixed_entry(payload=cyclic))


def test_a_timestamp_without_a_time_zone_or_a_non_text_actor_field_cannot_be_signed(registry: Any) -> None:
    from dataclasses import replace
    from datetime import datetime

    from cemaf.audit.exceptions import UnsignablePayload
    from cemaf.audit.models import Actor, ActorKind

    with pytest.raises(UnsignablePayload, match="time zone"):
        registry.sign(replace(_fixed_entry(), timestamp=datetime(2026, 12, 1)))  # noqa: DTZ001
    with pytest.raises(UnsignablePayload, match="actor"):
        registry.sign(_fixed_entry(actor=Actor(kind=ActorKind.AGENT, id=1, resolved_from="x")))  # type: ignore[arg-type]


def test_an_actor_is_read_back_only_from_exactly_its_three_text_fields() -> None:
    from cemaf.audit.models import Actor, ActorKind

    good = {"kind": "agent", "id": "drafter", "resolved_from": "payload.agent_id"}

    assert Actor.from_dict(good) == Actor(
        kind=ActorKind.AGENT, id="drafter", resolved_from="payload.agent_id"
    )
    for damaged in (
        {**good, "display": "someone-else"},
        {"kind": "agent"},
        {**good, "kind": "root"},
        [1],
        "x",
    ):
        with pytest.raises(ValueError):  # noqa: PT011
            Actor.from_dict(damaged)
