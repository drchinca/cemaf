"""RFC 3161 timestamps for run evidence packs: request, attach and read (SPEC-30).

This is the only module that touches rfc3161-client and HTTP. Install the
`timestamp` extra to use it; packs without timestamps never import it.
"""

from __future__ import annotations

import hashlib
import http.client
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Final, Protocol

from cryptography import x509
from rfc3161_client import (
    HashAlgorithm,
    TimestampRequestBuilder,
    TimeStampResponse,
    VerificationError,
    VerifierBuilder,
    decode_timestamp_response,
)

from cemaf.run_evidence.envelope import SealedPack

_REQUEST_CONTENT_TYPE: Final[str] = "application/timestamp-query"
_HTTP_SCHEMES: Final[frozenset[str]] = frozenset({"https", "http"})
_GRANTED: Final[int] = 0
_NOT_STRICT_DER_MARKER: Final[str] = "InvalidSetOrdering"
DEFAULT_TIMEOUT_SECONDS: Final[float] = 30.0
MAX_RESPONSE_BYTES: Final[int] = 1_048_576


class TimestampUnavailable(RuntimeError):
    """The authority did not return a usable timestamp for this request."""


class TimestampRejected(ValueError):
    """A timestamp does not verify, or does not cover the bytes it is offered for."""


class TimestampAuthority(Protocol):
    """Returns a DER RFC 3161 response stating that SHA-256(message) existed now."""

    def timestamp(self, *, message: bytes) -> bytes: ...


class Rfc3161TimestampAuthority:
    """Asks an RFC 3161 service over HTTP; only a digest of the message leaves the process.

    The timeout applies to each network operation, not to the whole exchange.
    """

    def __init__(self, *, url: str, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        try:
            parsed = urllib.parse.urlsplit(url)
            usable = parsed.scheme.lower() in _HTTP_SCHEMES and bool(parsed.hostname)
        except ValueError:
            usable = False
        if not usable:
            raise ValueError("a timestamp authority URL is an http:// or https:// address with a host")
        self._url = url
        self._timeout_seconds = timeout_seconds

    def timestamp(self, *, message: bytes) -> bytes:
        """Request a timestamp and confirm the answer is for this request."""
        request = (
            TimestampRequestBuilder()
            .data(message)
            .hash_algorithm(HashAlgorithm.SHA256)
            .nonce(nonce=True)
            .cert_request(cert_request=True)
            .build()
        )
        http_request = urllib.request.Request(  # noqa: S310 - scheme checked in __init__
            self._url,
            data=request.as_bytes(),
            headers={"Content-Type": _REQUEST_CONTENT_TYPE},
            method="POST",
        )
        try:
            with urllib.request.urlopen(http_request, timeout=self._timeout_seconds) as reply:  # noqa: S310  # nosec B310
                response: bytes = reply.read(MAX_RESPONSE_BYTES + 1)
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError) as error:
            raise TimestampUnavailable(
                f"timestamp authority {self._url} could not be reached: {error}"
            ) from error
        if len(response) > MAX_RESPONSE_BYTES:
            raise TimestampUnavailable(
                f"timestamp authority {self._url} sent more than {MAX_RESPONSE_BYTES} bytes"
            )
        decoded = _granted_response_for(message=message, response=response)
        if decoded.tst_info.nonce != request.nonce:
            raise TimestampUnavailable(f"timestamp authority {self._url} answered another request")
        return response


class RecordedTimestampAuthority:
    """Returns a response captured earlier, or fails on demand; for tests and replays."""

    def __init__(self, *, response: bytes | None = None, failure: Exception | None = None) -> None:
        self._response = response
        self._failure = failure

    def timestamp(self, *, message: bytes) -> bytes:
        """Return the recorded response, or raise the configured failure."""
        if self._failure is not None:
            raise self._failure
        if self._response is None:
            raise TimestampUnavailable("no response was recorded")
        return self._response


@dataclass(frozen=True, slots=True)
class TimestampReading:
    """What a verified timestamp states."""

    time: datetime
    authority: str


def add_timestamp(*, pack: SealedPack, authority: TimestampAuthority) -> SealedPack:
    """Return the pack with a granted timestamp over its signature; payload and signatures are untouched."""
    if len(pack.signatures) != 1:
        raise TimestampUnavailable("a pack must carry exactly one signature to be timestamped")
    signature = pack.signatures[0].signature
    try:
        response = authority.timestamp(message=signature)
    except TimestampUnavailable:
        raise
    except Exception as error:
        raise TimestampUnavailable(f"the timestamp authority failed: {error}") from error
    _granted_response_for(message=signature, response=response)
    return replace(pack, timestamps=(*pack.timestamps, response))


def read_timestamp(*, response: bytes, message: bytes, certificates: bytes) -> TimestampReading:
    """Verify a timestamp over the message under the caller's certificates; raises TimestampRejected."""
    roots, intermediates = _trusted_certificates(certificates=certificates)
    try:
        decoded = decode_timestamp_response(response)
        embedded = [x509.load_der_x509_certificate(raw) for raw in decoded.signed_data.certificates]
        builder = VerifierBuilder()
        for root in roots:
            builder = builder.add_root_certificate(root)
        for certificate in intermediates:
            if certificate not in embedded:
                builder = builder.add_intermediate_certificate(certificate)
        builder.build().verify(decoded, hashlib.sha256(message).digest())
        signers = list(decoded.signed_data.signer_infos)
        moment: datetime = decoded.tst_info.gen_time
    except VerificationError as error:
        raise TimestampRejected(_plain_reason(text=str(error))) from error
    except Exception as error:  # noqa: BLE001 - a crafted timestamp must never crash the verifier
        raise TimestampRejected(_unreadable_reason(text=str(error))) from error
    return TimestampReading(
        time=moment.astimezone(UTC),
        authority=_signer_name(
            issuer=signers[0].issuer, serial=signers[0].serial_number, trusted=[*intermediates, *roots]
        ),
    )


def _granted_response_for(*, message: bytes, response: bytes) -> TimeStampResponse:
    """Decode a response and require that it grants a timestamp over SHA-256(message)."""
    try:
        decoded = decode_timestamp_response(response)
        granted = decoded.status == _GRANTED
        imprint = bytes(decoded.tst_info.message_imprint.message) if granted else b""
    except Exception as error:  # noqa: BLE001 - any unreadable answer is the same outcome
        raise TimestampUnavailable(
            f"the authority's answer is unusable: {_unreadable_reason(text=str(error))}"
        ) from error
    if not granted:
        raise TimestampUnavailable("the authority did not grant the timestamp")
    if imprint != hashlib.sha256(message).digest():
        raise TimestampUnavailable("the authority answered for other bytes")
    return decoded


def _trusted_certificates(*, certificates: bytes) -> tuple[list[x509.Certificate], list[x509.Certificate]]:
    """Split the caller's PEM bundle into self-signed roots and the rest, without duplicates."""
    try:
        loaded = x509.load_pem_x509_certificates(certificates)
    except Exception as error:  # noqa: BLE001 - malformed PEM surfaces as several exception types
        raise TimestampRejected("the supplied timestamp certificates are not PEM certificates") from error
    roots: list[x509.Certificate] = []
    others: list[x509.Certificate] = []
    for certificate in loaded:
        target = roots if _is_self_signed(certificate=certificate) else others
        if certificate not in target:
            target.append(certificate)
    if not roots:
        raise TimestampRejected("the supplied timestamp certificates hold no self-signed root")
    return roots, others


def _is_self_signed(*, certificate: x509.Certificate) -> bool:
    if certificate.subject != certificate.issuer:
        return False
    try:
        certificate.verify_directly_issued_by(certificate)
    except Exception:  # noqa: BLE001 - any failure means it is not a usable root
        return False
    return True


def _signer_name(*, issuer: x509.Name, serial: int, trusted: list[x509.Certificate]) -> str:
    """Name the signer from signed fields only: a caller-supplied certificate, or the issuer and serial."""
    for certificate in trusted:
        if certificate.issuer == issuer and certificate.serial_number == serial:
            subject: str = certificate.subject.rfc4514_string()
            return subject
    return f"certificate {serial:x} issued by {issuer.rfc4514_string()}"


def _unreadable_reason(*, text: str) -> str:
    if _NOT_STRICT_DER_MARKER in text:
        return "is not strict DER; responses from this authority are not supported"
    return "is not a readable RFC 3161 response"


def _plain_reason(*, text: str) -> str:
    if "Mismatch between messages" in text:
        return "does not cover this pack's signature"
    return f"does not verify under the supplied certificates ({text})"
