"""SPEC-29: the signing envelope refuses weak keys and non-canonical input."""

from __future__ import annotations

import base64
import json

import pytest

from cemaf.run_evidence import (
    PAYLOAD_TYPE,
    Ed25519PackSigner,
    MalformedRunEvidence,
    PackSignature,
    SealedPack,
    key_fingerprint,
)
from cemaf.run_evidence.envelope import is_weak_public_key, signature_problem
from tests.unit.run_evidence.conftest import SMALL_ORDER_KEYS, sample_sealed_bytes, sample_signer

_STANDARD_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


@pytest.mark.parametrize("key_hex", SMALL_ORDER_KEYS)
def test_a_small_order_or_non_canonical_public_key_is_weak_with_either_sign_bit(key_hex: str) -> None:
    key = bytearray.fromhex(key_hex)

    assert is_weak_public_key(public_key=bytes(key))
    key[31] |= 0x80
    assert is_weak_public_key(public_key=bytes(key))


def test_real_public_keys_are_not_weak() -> None:
    assert not is_weak_public_key(public_key=sample_signer().public_key)
    for _ in range(20):
        assert not is_weak_public_key(public_key=Ed25519PackSigner.generate().public_key)


def test_a_forged_signature_does_not_hold_under_the_identity_point_key() -> None:
    identity_key = bytes.fromhex(SMALL_ORDER_KEYS[0])
    forged = SealedPack(
        payload_type=PAYLOAD_TYPE,
        payload=b'{"anything":"never signed"}',
        signatures=(
            PackSignature(
                key_id=key_fingerprint(public_key=identity_key), signature=identity_key + bytes(32)
            ),
        ),
    )

    problem = signature_problem(pack=forged, public_key=identity_key)

    assert problem is not None
    assert "small-order" in problem


def test_base64_with_stray_trailing_bits_is_refused() -> None:
    envelope = json.loads(sample_sealed_bytes())
    signature = envelope["signatures"][0]["sig"]
    assert signature.endswith("==")
    flipped = _STANDARD_ALPHABET[_STANDARD_ALPHABET.index(signature[-3]) ^ 1]
    envelope["signatures"][0]["sig"] = signature[:-3] + flipped + "=="

    with pytest.raises(MalformedRunEvidence, match="canonical"):
        SealedPack.from_json(data=json.dumps(envelope).encode("utf-8"))


@pytest.mark.parametrize("spoiled", ["{sig} ", "{sig}\n", "{unpadded}"])
def test_base64_with_whitespace_or_without_padding_is_refused(spoiled: str) -> None:
    envelope = json.loads(sample_sealed_bytes())
    signature = envelope["signatures"][0]["sig"]
    envelope["signatures"][0]["sig"] = spoiled.format(sig=signature, unpadded=signature.rstrip("="))

    with pytest.raises(MalformedRunEvidence):
        SealedPack.from_json(data=json.dumps(envelope).encode("utf-8"))


def test_a_url_safe_envelope_without_a_keyid_holds_under_the_signer_key() -> None:
    sealed = SealedPack.from_json(data=sample_sealed_bytes())
    envelope = {
        "payloadType": sealed.payload_type,
        "payload": base64.urlsafe_b64encode(sealed.payload).decode("ascii"),
        "signatures": [{"sig": base64.urlsafe_b64encode(sealed.signatures[0].signature).decode("ascii")}],
        "futureEnvelopeField": "ignored",
    }

    reread = SealedPack.from_json(data=json.dumps(envelope).encode("utf-8"))

    assert reread.payload == sealed.payload
    assert signature_problem(pack=reread, public_key=sample_signer().public_key) is None


def test_a_keyid_that_names_another_key_does_not_hold() -> None:
    sealed = SealedPack.from_json(data=sample_sealed_bytes())
    mislabelled = SealedPack(
        payload_type=sealed.payload_type,
        payload=sealed.payload,
        signatures=(PackSignature(key_id="0" * 64, signature=sealed.signatures[0].signature),),
    )

    assert signature_problem(pack=mislabelled, public_key=sample_signer().public_key) == (
        "keyid is not the fingerprint of the supplied public key"
    )


@pytest.mark.parametrize(
    "data",
    [
        b"[]",
        b'{"payloadType":"\\ud800","payload":"","signatures":[]}',
        b'{"payloadType":"x","payload":"","signatures":[1]}',
        b'{"payloadType":"x","payload":"","signatures":[{"keyid":1,"sig":""}]}',
        b'{"payloadType":"x","payload":null,"signatures":[]}',
        b'{"payloadType":"x","payload":"","signatures":[],"payloadType":"y"}',
    ],
)
def test_bytes_that_are_not_an_envelope_are_refused(data: bytes) -> None:
    with pytest.raises(MalformedRunEvidence):
        SealedPack.from_json(data=data)
