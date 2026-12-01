"""Run evidence statement: record types and canonical writing (SPEC-29).

Imports only the standard library so the verifier can ship on its own.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

FORMAT_VERSION: Final[str] = "0.1"
STATEMENT_TYPE: Final[str] = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE: Final[str] = "https://github.com/drchinca/cemaf/tree/main/docs/run-evidence/v0.1"
PAYLOAD_TYPE: Final[str] = "application/vnd.in-toto+json"
SUBJECT_NAME: Final[str] = "run-output"
DIGEST_ALGORITHM: Final[str] = "sha256"
DEFAULT_MEDIA_TYPE: Final[str] = "text/plain; charset=utf-8"
MAX_FREE_TEXT_LENGTH: Final[int] = 512
MAX_SAFE_INTEGER: Final[int] = 2**53 - 1


class MalformedRunEvidence(ValueError):
    """The bytes are not a well-formed run evidence pack."""


class CheckKind(StrEnum):
    GATE = "gate"
    VOTE = "vote"
    VERIFIER = "verifier"
    CLEARANCE = "clearance"


class CheckVerdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NOT_RUN = "not_run"


def sha256_hex(*, content: bytes) -> str:
    """SHA-256 of the bytes as lowercase hex."""
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True, slots=True)
class SourceRecord:
    """The digest and size of bytes the run was given."""

    source_id: str
    digest: str
    size_bytes: int
    locator: str
    media_type: str


@dataclass(frozen=True, slots=True)
class ByteSpan:
    """Byte offsets into a source, end exclusive."""

    start: int
    end: int


@dataclass(frozen=True, slots=True)
class CitationRecord:
    """A citation bound to the digest of its source and, when quoted, to a byte span."""

    citation_id: str
    source_id: str
    source_digest: str
    span: ByteSpan | None
    quote_digest: str | None


@dataclass(frozen=True, slots=True)
class CheckRecord:
    """A verdict the emitter says a check produced."""

    check_id: str
    kind: CheckKind
    verdict: CheckVerdict
    checker_name: str
    checker_version: str
    subject_digest: str | None
    detail: str


@dataclass(frozen=True, slots=True)
class Coverage:
    """How many units of the output the emitter says carry a citation."""

    unit: str
    total: int
    cited: int


@dataclass(frozen=True, slots=True)
class RunEvidence:
    """Everything a pack states about one run."""

    run_id: str
    sealed_at: str
    emitter_name: str
    emitter_version: str
    output_digest: str
    sources: tuple[SourceRecord, ...]
    citations: tuple[CitationRecord, ...]
    checks: tuple[CheckRecord, ...]
    coverage: Coverage | None

    def to_statement_bytes(self) -> bytes:
        """Write the in-toto statement once, as sorted compact UTF-8 JSON."""
        statement = {
            "_type": STATEMENT_TYPE,
            "subject": [{"name": SUBJECT_NAME, "digest": _digest_object(digest=self.output_digest)}],
            "predicateType": PREDICATE_TYPE,
            "predicate": {
                "run": {
                    "run_id": self.run_id,
                    "sealed_at": self.sealed_at,
                    "emitter": {"name": self.emitter_name, "version": self.emitter_version},
                },
                "sources": [
                    {
                        "source_id": source.source_id,
                        "digest": _digest_object(digest=source.digest),
                        "size_bytes": source.size_bytes,
                        "locator": source.locator,
                        "media_type": source.media_type,
                    }
                    for source in self.sources
                ],
                "citations": [
                    {
                        "citation_id": citation.citation_id,
                        "source_id": citation.source_id,
                        "source_digest": _digest_object(digest=citation.source_digest),
                        "span": None
                        if citation.span is None
                        else {"start": citation.span.start, "end": citation.span.end},
                        "quote_digest": None
                        if citation.quote_digest is None
                        else _digest_object(digest=citation.quote_digest),
                    }
                    for citation in self.citations
                ],
                "checks": [
                    {
                        "check_id": check.check_id,
                        "kind": check.kind.value,
                        "verdict": check.verdict.value,
                        "checker": {"name": check.checker_name, "version": check.checker_version},
                        "subject_digest": None
                        if check.subject_digest is None
                        else _digest_object(digest=check.subject_digest),
                        "detail": check.detail,
                    }
                    for check in self.checks
                ],
                "coverage": None
                if self.coverage is None
                else {
                    "unit": self.coverage.unit,
                    "total": self.coverage.total,
                    "cited": self.coverage.cited,
                },
            },
        }
        text = json.dumps(
            statement, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        return text.encode("utf-8")


def load_json_strictly(*, data: bytes) -> Any:
    """Parse JSON, rejecting invalid UTF-8, lone surrogates, duplicate keys, floats, NaN and Infinity."""
    try:
        text = data.decode("utf-8", errors="strict")
        value = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_float=_reject_number,
            parse_constant=_reject_number,
        )
        _reject_lone_surrogates(value=value)
        return value
    except MalformedRunEvidence:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise MalformedRunEvidence(f"not valid JSON: {error}") from error


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise MalformedRunEvidence(f"duplicate key {key!r}")
        result[key] = value
    return result


def _reject_lone_surrogates(*, value: Any) -> None:
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise MalformedRunEvidence(
                "a string holds a lone surrogate and cannot be written as UTF-8"
            ) from error
    elif isinstance(value, dict):
        for key, item in value.items():
            _reject_lone_surrogates(value=key)
            _reject_lone_surrogates(value=item)
    elif isinstance(value, list):
        for item in value:
            _reject_lone_surrogates(value=item)


def _reject_number(text: str) -> Any:
    raise MalformedRunEvidence(f"number {text!r} is not allowed; signed fields hold integers only")


def _digest_object(*, digest: str) -> dict[str, str]:
    return {DIGEST_ALGORITHM: digest}
