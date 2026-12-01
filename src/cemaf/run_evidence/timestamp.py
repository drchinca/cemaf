"""RFC 3161 timestamps for run evidence packs: request, attach and read (SPEC-30).

This is the only module that touches rfc3161-client and HTTP. Install the
`timestamp` extra to use it; packs without timestamps never import it.
"""

from __future__ import annotations

import hashlib
import urllib.error
import urllib.request
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Final, Protocol

from cryptography import x509
from rfc3161_client import (
    HashAlgorithm,
    TimestampRequestBuilder,
    VerificationError,
    VerifierBuilder,
    decode_timestamp_response,
)

from cemaf.run_evidence.envelope import SealedPack

_REQUEST_CONTENT_TYPE: Final[str] = "application/timestamp-query"
_HTTP_SCHEMES: Final[tuple[str, ...]] = ("https://", "http://")
_GRANTED: Final[int] = 0
DEFAULT_TIMEOUT_SECONDS: Final[float] = 30.0


class TimestampUnavailable(RuntimeError):
    """The authority did not return a usable timestamp for this request."""


class TimestampRejected(ValueError):
    """A timestamp does not verify, or does not cover the bytes it is offered for."""


class TimestampAuthority(Protocol):
    """Returns a DER RFC 3161 response stating that SHA-256(message) existed now."""

    def timestamp(self, *, message: bytes) -> bytes: ...


class Rfc3161TimestampAuthority:
    """Asks an RFC 3161 service over HTTP; only a digest of the message leaves the process."""

    def __init__(self, *, url: str, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        if not url.startswith(_HTTP_SCHEMES):
            raise ValueError("a timestamp authority URL starts with https:// or http://")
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
                response: bytes = reply.read()
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise TimestampUnavailable(
                f"timestamp authority {self._url} could not be reached: {error}"
            ) from error
        try:
            decoded = decode_timestamp_response(response)
        except ValueError as error:
            raise TimestampUnavailable(
                f"timestamp authority {self._url} sent an unreadable answer"
            ) from error
        if decoded.status != _GRANTED or decoded.tst_info.nonce != request.nonce:
            raise TimestampUnavailable(f"timestamp authority {self._url} did not grant this request")
        if bytes(decoded.tst_info.message_imprint.message) != hashlib.sha256(message).digest():
            raise TimestampUnavailable(f"timestamp authority {self._url} answered for other bytes")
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
    """Return the pack with a timestamp over its signature; payload and signatures are untouched."""
    if len(pack.signatures) != 1:
        raise TimestampUnavailable("a pack must carry exactly one signature to be timestamped")
    try:
        response = authority.timestamp(message=pack.signatures[0].signature)
    except TimestampUnavailable:
        raise
    except Exception as error:
        raise TimestampUnavailable(f"the timestamp authority failed: {error}") from error
    return replace(pack, timestamps=(*pack.timestamps, response))


def read_timestamp(*, response: bytes, message: bytes, certificates: bytes) -> TimestampReading:
    """Verify a timestamp over the message under the caller's certificates; raises TimestampRejected."""
    try:
        trusted = x509.load_pem_x509_certificates(certificates)
    except ValueError as error:
        raise TimestampRejected("the supplied timestamp certificates are not PEM certificates") from error
    roots = [certificate for certificate in trusted if certificate.subject == certificate.issuer]
    if not roots:
        raise TimestampRejected("the supplied timestamp certificates hold no self-signed root")
    try:
        decoded = decode_timestamp_response(response)
        embedded = [x509.load_der_x509_certificate(raw) for raw in decoded.signed_data.certificates]
        builder = VerifierBuilder()
        for root in roots:
            builder = builder.add_root_certificate(root)
        for certificate in trusted:
            if certificate not in roots and certificate not in embedded:
                builder = builder.add_intermediate_certificate(certificate)
        builder.build().verify(decoded, hashlib.sha256(message).digest())
    except VerificationError as error:
        raise TimestampRejected(_plain_reason(error=error)) from error
    except ValueError as error:
        raise TimestampRejected("the timestamp is not a readable RFC 3161 response") from error
    signer = embedded[0].subject.rfc4514_string() if embedded else roots[0].subject.rfc4514_string()
    moment: datetime = decoded.tst_info.gen_time
    return TimestampReading(time=moment.astimezone(UTC), authority=signer)


def _plain_reason(*, error: VerificationError) -> str:
    text = str(error)
    if "Mismatch between messages" in text:
        return "does not cover this pack's signature"
    return f"does not verify under the supplied certificates ({text})"
