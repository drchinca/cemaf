"""Strict reading of a run evidence statement (SPEC-29).

Imports only the standard library and the sibling format module.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Final

from cemaf.run_evidence.format import (
    DIGEST_ALGORITHM,
    MAX_FREE_TEXT_LENGTH,
    MAX_SAFE_INTEGER,
    PREDICATE_TYPE,
    STATEMENT_TYPE,
    SUBJECT_NAME,
    ByteSpan,
    CheckKind,
    CheckRecord,
    CheckVerdict,
    CitationRecord,
    Coverage,
    MalformedRunEvidence,
    RunEvidence,
    SourceRecord,
    load_json_strictly,
)

_DIGEST_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-f0-9]{64}$")
_TIMESTAMP_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"
)
_TIMESTAMP_FORMAT: Final[str] = "%Y-%m-%dT%H:%M:%SZ"

_PREDICATE_FIELDS: Final[frozenset[str]] = frozenset({"run", "sources", "citations", "checks", "coverage"})
_RUN_FIELDS: Final[frozenset[str]] = frozenset({"run_id", "sealed_at", "emitter"})
_NAMED_VERSION_FIELDS: Final[frozenset[str]] = frozenset({"name", "version"})
_SOURCE_FIELDS: Final[frozenset[str]] = frozenset(
    {"source_id", "digest", "size_bytes", "locator", "media_type"}
)
_CITATION_FIELDS: Final[frozenset[str]] = frozenset(
    {"citation_id", "source_id", "source_digest", "span", "quote_digest"}
)
_SPAN_FIELDS: Final[frozenset[str]] = frozenset({"start", "end"})
_CHECK_FIELDS: Final[frozenset[str]] = frozenset(
    {"check_id", "kind", "verdict", "checker", "subject_digest", "detail"}
)
_COVERAGE_FIELDS: Final[frozenset[str]] = frozenset({"unit", "total", "cited"})
_DIGEST_FIELDS: Final[frozenset[str]] = frozenset({DIGEST_ALGORITHM})


def read_statement(*, payload: bytes) -> RunEvidence:
    """Read a statement strictly; raises MalformedRunEvidence on any deviation."""
    statement = _as_object(value=load_json_strictly(data=payload), where="statement")
    if statement.get("_type") != STATEMENT_TYPE:
        raise MalformedRunEvidence("statement _type is not an in-toto Statement v1")
    if statement.get("predicateType") != PREDICATE_TYPE:
        raise MalformedRunEvidence("unsupported predicate type")
    predicate = _exact_object(value=statement.get("predicate"), fields=_PREDICATE_FIELDS, where="predicate")
    run = _exact_object(value=predicate["run"], fields=_RUN_FIELDS, where="run")
    emitter = _exact_object(value=run["emitter"], fields=_NAMED_VERSION_FIELDS, where="run.emitter")
    sealed_at = _text(value=run["sealed_at"], where="run.sealed_at")
    if not _is_utc_timestamp(text=sealed_at):
        raise MalformedRunEvidence("run.sealed_at is not an RFC 3339 UTC time in whole seconds ending in Z")
    evidence = RunEvidence(
        run_id=_text(value=run["run_id"], where="run.run_id"),
        sealed_at=sealed_at,
        emitter_name=_text(value=emitter["name"], where="run.emitter.name"),
        emitter_version=_text(value=emitter["version"], where="run.emitter.version"),
        output_digest=_read_subject(value=statement.get("subject")),
        sources=tuple(
            _read_source(value=item) for item in _as_list(value=predicate["sources"], where="sources")
        ),
        citations=tuple(
            _read_citation(value=item) for item in _as_list(value=predicate["citations"], where="citations")
        ),
        checks=tuple(_read_check(value=item) for item in _as_list(value=predicate["checks"], where="checks")),
        coverage=_read_coverage(value=predicate["coverage"]),
    )
    _require_unique(ids=[source.source_id for source in evidence.sources], where="source_id")
    _require_unique(ids=[citation.citation_id for citation in evidence.citations], where="citation_id")
    _require_unique(ids=[check.check_id for check in evidence.checks], where="check_id")
    _require_spans_inside_sources(evidence=evidence)
    return evidence


def _as_object(*, value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise MalformedRunEvidence(f"{where} is not an object")
    return value


def _as_list(*, value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise MalformedRunEvidence(f"{where} is not an array")
    return value


def _exact_object(*, value: Any, fields: frozenset[str], where: str) -> dict[str, Any]:
    found = _as_object(value=value, where=where)
    if found.keys() != fields:
        missing = sorted(fields - found.keys())
        unknown = sorted(found.keys() - fields)
        raise MalformedRunEvidence(f"{where} has missing fields {missing} or unknown fields {unknown}")
    return found


def _text(*, value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise MalformedRunEvidence(f"{where} is not a string")
    if len(value) > MAX_FREE_TEXT_LENGTH:
        raise MalformedRunEvidence(f"{where} is longer than {MAX_FREE_TEXT_LENGTH} characters")
    return value


def _is_utc_timestamp(*, text: str) -> bool:
    if not _TIMESTAMP_PATTERN.fullmatch(text):
        return False
    try:
        datetime.strptime(text, _TIMESTAMP_FORMAT)  # noqa: DTZ007 - the pattern already requires Z
    except ValueError:
        return False
    return True


def _require_spans_inside_sources(*, evidence: RunEvidence) -> None:
    sizes = {source.source_id: source.size_bytes for source in evidence.sources}
    for citation in evidence.citations:
        size = sizes.get(citation.source_id)
        if citation.span is not None and size is not None and citation.span.end > size:
            raise MalformedRunEvidence(
                f"citation {citation.citation_id!r} has a span that ends past its source"
            )


def _whole_number(*, value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_SAFE_INTEGER:
        raise MalformedRunEvidence(f"{where} is not a non-negative integer of at most 2^53 - 1")
    return int(value)


def _digest(*, value: Any, where: str) -> str:
    found = _exact_object(value=value, fields=_DIGEST_FIELDS, where=where)
    digest = _text(value=found[DIGEST_ALGORITHM], where=where)
    if not _DIGEST_PATTERN.fullmatch(digest):
        raise MalformedRunEvidence(f"{where} is not a lowercase SHA-256 hex digest")
    return digest


def _require_unique(*, ids: list[str], where: str) -> None:
    if len(set(ids)) != len(ids):
        raise MalformedRunEvidence(f"{where} values are not unique")


def _read_subject(*, value: Any) -> str:
    subjects = _as_list(value=value, where="subject")
    if len(subjects) != 1:
        raise MalformedRunEvidence("subject must hold exactly one entry")
    subject = _as_object(value=subjects[0], where="subject[0]")
    if subject.get("name") != SUBJECT_NAME:
        raise MalformedRunEvidence(f"subject name is not {SUBJECT_NAME!r}")
    return _digest(value=subject.get("digest"), where="subject[0].digest")


def _read_source(*, value: Any) -> SourceRecord:
    found = _exact_object(value=value, fields=_SOURCE_FIELDS, where="source")
    return SourceRecord(
        source_id=_text(value=found["source_id"], where="source.source_id"),
        digest=_digest(value=found["digest"], where="source.digest"),
        size_bytes=_whole_number(value=found["size_bytes"], where="source.size_bytes"),
        locator=_text(value=found["locator"], where="source.locator"),
        media_type=_text(value=found["media_type"], where="source.media_type"),
    )


def _read_citation(*, value: Any) -> CitationRecord:
    found = _exact_object(value=value, fields=_CITATION_FIELDS, where="citation")
    span: ByteSpan | None = None
    if found["span"] is not None:
        raw_span = _exact_object(value=found["span"], fields=_SPAN_FIELDS, where="citation.span")
        span = ByteSpan(
            start=_whole_number(value=raw_span["start"], where="citation.span.start"),
            end=_whole_number(value=raw_span["end"], where="citation.span.end"),
        )
        if span.start >= span.end:
            raise MalformedRunEvidence("citation.span must satisfy start < end")
    quote_digest = (
        None
        if found["quote_digest"] is None
        else _digest(value=found["quote_digest"], where="citation.quote_digest")
    )
    if (span is None) != (quote_digest is None):
        raise MalformedRunEvidence("citation.span and citation.quote_digest must both be set or both be null")
    return CitationRecord(
        citation_id=_text(value=found["citation_id"], where="citation.citation_id"),
        source_id=_text(value=found["source_id"], where="citation.source_id"),
        source_digest=_digest(value=found["source_digest"], where="citation.source_digest"),
        span=span,
        quote_digest=quote_digest,
    )


def _read_check(*, value: Any) -> CheckRecord:
    found = _exact_object(value=value, fields=_CHECK_FIELDS, where="check")
    checker = _exact_object(value=found["checker"], fields=_NAMED_VERSION_FIELDS, where="check.checker")
    try:
        kind = CheckKind(_text(value=found["kind"], where="check.kind"))
        verdict = CheckVerdict(_text(value=found["verdict"], where="check.verdict"))
    except ValueError as error:
        raise MalformedRunEvidence(f"check has an unknown kind or verdict: {error}") from error
    return CheckRecord(
        check_id=_text(value=found["check_id"], where="check.check_id"),
        kind=kind,
        verdict=verdict,
        checker_name=_text(value=checker["name"], where="check.checker.name"),
        checker_version=_text(value=checker["version"], where="check.checker.version"),
        subject_digest=None
        if found["subject_digest"] is None
        else _digest(value=found["subject_digest"], where="check.subject_digest"),
        detail=_text(value=found["detail"], where="check.detail"),
    )


def _read_coverage(*, value: Any) -> Coverage | None:
    if value is None:
        return None
    found = _exact_object(value=value, fields=_COVERAGE_FIELDS, where="coverage")
    coverage = Coverage(
        unit=_text(value=found["unit"], where="coverage.unit"),
        total=_whole_number(value=found["total"], where="coverage.total"),
        cited=_whole_number(value=found["cited"], where="coverage.cited"),
    )
    if coverage.cited > coverage.total:
        raise MalformedRunEvidence("coverage.cited is greater than coverage.total")
    return coverage
