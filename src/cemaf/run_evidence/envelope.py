"""DSSE envelope for a run evidence statement: sealing, reading and signature checks (SPEC-29).

Imports only the standard library, cryptography and the sibling format module.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from typing import Final, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from cemaf.run_evidence.format import MalformedRunEvidence, load_json_strictly, sha256_hex

ED25519_KEY_LENGTH: Final[int] = 32
_DSSE_PREFIX: Final[bytes] = b"DSSEv1"


def pre_authentication_encoding(*, payload_type: str, payload: bytes) -> bytes:
    """The exact bytes a DSSE signature covers: type and raw payload, length-prefixed."""
    type_bytes = payload_type.encode("utf-8")
    return b" ".join(
        (
            _DSSE_PREFIX,
            str(len(type_bytes)).encode("ascii"),
            type_bytes,
            str(len(payload)).encode("ascii"),
            payload,
        )
    )


def key_fingerprint(*, public_key: bytes) -> str:
    """SHA-256 hex of the 32 raw Ed25519 public key bytes."""
    return sha256_hex(content=public_key)


class PackSigner(Protocol):
    """Signs a pack; a managed key service implements this without exposing the key."""

    @property
    def key_id(self) -> str: ...

    def sign(self, *, message: bytes) -> bytes: ...


class Ed25519PackSigner:
    """Signs packs with an Ed25519 key held in this process."""

    def __init__(self, *, private_key: Ed25519PrivateKey) -> None:
        self._private_key = private_key
        self._public_key: bytes = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
        )

    @classmethod
    def from_seed(cls, *, seed: bytes) -> Ed25519PackSigner:
        """Build a signer from a 32-byte Ed25519 seed."""
        if len(seed) != ED25519_KEY_LENGTH:
            raise ValueError(f"an Ed25519 seed is {ED25519_KEY_LENGTH} bytes, got {len(seed)}")
        return cls(private_key=Ed25519PrivateKey.from_private_bytes(seed))

    @classmethod
    def generate(cls) -> Ed25519PackSigner:
        """Build a signer with a fresh random key."""
        return cls(private_key=Ed25519PrivateKey.generate())

    @property
    def public_key(self) -> bytes:
        return self._public_key

    @property
    def key_id(self) -> str:
        return key_fingerprint(public_key=self._public_key)

    def sign(self, *, message: bytes) -> bytes:
        """Return the 64-byte Ed25519 signature of the message."""
        signature: bytes = self._private_key.sign(message)
        return signature


@dataclass(frozen=True, slots=True)
class PackSignature:
    """One signature on a pack and the fingerprint of the key that made it."""

    key_id: str
    signature: bytes


@dataclass(frozen=True, slots=True)
class SealedPack:
    """A signed run evidence statement, held as the exact bytes that were signed."""

    payload_type: str
    payload: bytes
    signatures: tuple[PackSignature, ...]

    def to_json(self) -> bytes:
        """Write the DSSE envelope as UTF-8 JSON."""
        envelope = {
            "payloadType": self.payload_type,
            "payload": base64.b64encode(self.payload).decode("ascii"),
            "signatures": [
                {"keyid": signature.key_id, "sig": base64.b64encode(signature.signature).decode("ascii")}
                for signature in self.signatures
            ],
        }
        return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")

    @classmethod
    def from_json(cls, *, data: bytes) -> SealedPack:
        """Read a DSSE envelope, ignoring fields it does not know; raises MalformedRunEvidence."""
        envelope = load_json_strictly(data=data)
        if not isinstance(envelope, dict):
            raise MalformedRunEvidence("envelope is not an object")
        payload_type = envelope.get("payloadType")
        raw_signatures = envelope.get("signatures")
        if not isinstance(payload_type, str) or not isinstance(raw_signatures, list):
            raise MalformedRunEvidence("envelope needs a payloadType string and a signatures array")
        signatures: list[PackSignature] = []
        for raw in raw_signatures:
            if not isinstance(raw, dict) or not isinstance(raw.get("keyid"), str):
                raise MalformedRunEvidence("each signature needs a keyid string and a sig")
            signatures.append(
                PackSignature(
                    key_id=raw["keyid"], signature=_decode_base64(value=raw.get("sig"), where="sig")
                )
            )
        return cls(
            payload_type=payload_type,
            payload=_decode_base64(value=envelope.get("payload"), where="payload"),
            signatures=tuple(signatures),
        )


def seal_statement(*, payload_type: str, payload: bytes, signer: PackSigner) -> SealedPack:
    """Sign the exact payload bytes and wrap them in an envelope."""
    message = pre_authentication_encoding(payload_type=payload_type, payload=payload)
    signature = PackSignature(key_id=signer.key_id, signature=signer.sign(message=message))
    return SealedPack(payload_type=payload_type, payload=payload, signatures=(signature,))


def signature_problem(*, pack: SealedPack, public_key: bytes) -> str | None:
    """Say why the pack's signature does not hold under this public key, or None when it does."""
    if len(public_key) != ED25519_KEY_LENGTH:
        return f"public key is {len(public_key)} bytes, expected {ED25519_KEY_LENGTH}"
    if len(pack.signatures) != 1:
        return f"envelope holds {len(pack.signatures)} signatures, expected exactly one"
    signature = pack.signatures[0]
    if signature.key_id != key_fingerprint(public_key=public_key):
        return "keyid is not the fingerprint of the supplied public key"
    message = pre_authentication_encoding(payload_type=pack.payload_type, payload=pack.payload)
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature.signature, message)
    except InvalidSignature:
        return "signature does not verify"
    return None


def _decode_base64(*, value: object, where: str) -> bytes:
    if not isinstance(value, str):
        raise MalformedRunEvidence(f"envelope {where} is not a base64 string")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise MalformedRunEvidence(f"envelope {where} is not standard base64") from error
