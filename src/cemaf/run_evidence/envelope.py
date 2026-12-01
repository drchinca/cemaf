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
_FIELD_PRIME: Final[int] = 2**255 - 19
_CURVE_D: Final[int] = (-121665 * pow(121666, -1, _FIELD_PRIME)) % _FIELD_PRIME
_SQRT_MINUS_ONE: Final[int] = pow(2, (_FIELD_PRIME - 1) // 4, _FIELD_PRIME)
_SIGN_BIT: Final[int] = 1 << 255
_COFACTOR_DOUBLINGS: Final[int] = 3
_URL_SAFE_ALPHABET: Final[bytes] = b"-_"
_TIMESTAMPS_FIELD: Final[str] = "timestamps"
_RFC3161_KIND: Final[str] = "rfc3161"
MAX_TIMESTAMPS: Final[int] = 8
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
    timestamps: tuple[bytes, ...] = ()

    def to_json(self) -> bytes:
        """Write the DSSE envelope as UTF-8 JSON; timestamps appear only when there are any."""
        envelope: dict[str, object] = {
            "payloadType": self.payload_type,
            "payload": base64.b64encode(self.payload).decode("ascii"),
            "signatures": [
                {"keyid": signature.key_id, "sig": base64.b64encode(signature.signature).decode("ascii")}
                for signature in self.signatures
            ],
        }
        if self.timestamps:
            envelope[_TIMESTAMPS_FIELD] = [
                {_RFC3161_KIND: base64.b64encode(timestamp).decode("ascii")} for timestamp in self.timestamps
            ]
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
            key_id = raw.get("keyid", "") if isinstance(raw, dict) else None
            if not isinstance(raw, dict) or not isinstance(key_id, str):
                raise MalformedRunEvidence("each signature is an object with a sig and an optional keyid")
            signatures.append(
                PackSignature(key_id=key_id, signature=_decode_base64(value=raw.get("sig"), where="sig"))
            )
        return cls(
            payload_type=payload_type,
            payload=_decode_base64(value=envelope.get("payload"), where="payload"),
            signatures=tuple(signatures),
            timestamps=_read_timestamps(value=envelope.get(_TIMESTAMPS_FIELD)),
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
    if is_weak_public_key(public_key=public_key):
        return "public key is not a usable Ed25519 key (invalid, non-canonical or small-order)"
    if len(pack.signatures) != 1:
        return f"envelope holds {len(pack.signatures)} signatures, expected exactly one"
    signature = pack.signatures[0]
    if signature.key_id and signature.key_id != key_fingerprint(public_key=public_key):
        return "keyid is not the fingerprint of the supplied public key"
    message = pre_authentication_encoding(payload_type=pack.payload_type, payload=pack.payload)
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature.signature, message)
    except (InvalidSignature, ValueError):
        return "signature does not verify"
    return None


def is_weak_public_key(*, public_key: bytes) -> bool:
    """True for bytes that are not a canonical Ed25519 point, or a point whose order divides 8.

    Under a small-order key a signature can be forged for any message, so such a key proves nothing.
    """
    encoded = int.from_bytes(public_key, "little")
    y = encoded & (_SIGN_BIT - 1)
    if y >= _FIELD_PRIME:
        return True
    numerator = (y * y - 1) % _FIELD_PRIME
    denominator = (_CURVE_D * y * y + 1) % _FIELD_PRIME
    x_squared = numerator * pow(denominator, -1, _FIELD_PRIME) % _FIELD_PRIME
    x = pow(x_squared, (_FIELD_PRIME + 3) // 8, _FIELD_PRIME)
    if (x * x - x_squared) % _FIELD_PRIME:
        x = x * _SQRT_MINUS_ONE % _FIELD_PRIME
    if (x * x - x_squared) % _FIELD_PRIME:
        return True
    if x == 0 and encoded & _SIGN_BIT:
        return True
    point = (x, y)
    for _ in range(_COFACTOR_DOUBLINGS):
        point = _double(point=point)
    return point == (0, 1)


def _double(*, point: tuple[int, int]) -> tuple[int, int]:
    x, y = point
    product = _CURVE_D * x * x * y * y % _FIELD_PRIME
    doubled_x = 2 * x * y * pow(1 + product, -1, _FIELD_PRIME) % _FIELD_PRIME
    doubled_y = (y * y + x * x) * pow(1 - product, -1, _FIELD_PRIME) % _FIELD_PRIME
    return doubled_x, doubled_y


def _read_timestamps(*, value: object) -> tuple[bytes, ...]:
    """Read RFC 3161 timestamps; entries of an unknown kind are ignored."""
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > MAX_TIMESTAMPS:
        raise MalformedRunEvidence(f"envelope timestamps is not an array of at most {MAX_TIMESTAMPS} entries")
    timestamps: list[bytes] = []
    for entry in value:
        if not isinstance(entry, dict):
            raise MalformedRunEvidence("each timestamp is an object")
        if _RFC3161_KIND in entry:
            timestamps.append(_decode_base64(value=entry[_RFC3161_KIND], where="timestamp"))
    return tuple(timestamps)


def _decode_base64(*, value: object, where: str) -> bytes:
    if not isinstance(value, str):
        raise MalformedRunEvidence(f"envelope {where} is not a base64 string")
    for alphabet, encode in ((None, base64.b64encode), (_URL_SAFE_ALPHABET, base64.urlsafe_b64encode)):
        try:
            decoded = base64.b64decode(value, altchars=alphabet, validate=True)
        except (binascii.Error, ValueError):
            continue
        if encode(decoded).decode("ascii") == value:
            return decoded
    raise MalformedRunEvidence(f"envelope {where} is not canonical padded base64 (standard or URL-safe)")
