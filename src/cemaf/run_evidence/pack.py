"""Build and seal a run evidence pack from any Python agent loop (SPEC-29)."""

from __future__ import annotations

from datetime import UTC, datetime

from cemaf.run_evidence.envelope import PackSigner, SealedPack, seal_statement
from cemaf.run_evidence.format import (
    DEFAULT_MEDIA_TYPE,
    MAX_FREE_TEXT_LENGTH,
    PAYLOAD_TYPE,
    ByteSpan,
    CheckKind,
    CheckRecord,
    CheckVerdict,
    CitationRecord,
    Coverage,
    MalformedRunEvidence,
    RunEvidence,
    SourceRecord,
    sha256_hex,
)
from cemaf.run_evidence.reading import read_statement

_SEALED_AT_FORMAT = (
    "{moment.year:04d}-{moment.month:02d}-{moment.day:02d}"
    "T{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}Z"
)


class UnknownSource(LookupError):
    """A citation named a source that was not added to the pack."""


class QuoteNotInSource(ValueError):
    """A quoted passage is not a byte substring of its source."""


class DuplicateRecord(ValueError):
    """A record id is already in use in this pack."""


class IncompleteRunEvidence(ValueError):
    """The pack cannot be sealed because the run's output was never set."""


class RunEvidencePack:
    """Collects what one run was given, cited and checked, then seals it into one signed file."""

    def __init__(self, *, run_id: str, emitter_name: str, emitter_version: str) -> None:
        self._run_id = run_id
        self._emitter_name = emitter_name
        self._emitter_version = emitter_version
        self._sources: dict[str, SourceRecord] = {}
        self._source_content: dict[str, bytes] = {}
        self._citations: dict[str, CitationRecord] = {}
        self._checks: dict[str, CheckRecord] = {}
        self._coverage: Coverage | None = None
        self._output_digest: str | None = None

    def add_source(
        self,
        *,
        source_id: str,
        content: bytes,
        locator: str = "",
        media_type: str = DEFAULT_MEDIA_TYPE,
    ) -> SourceRecord:
        """Record the digest and size of bytes the run was given; the bytes are not written to the pack."""
        if source_id in self._sources:
            raise DuplicateRecord(f"source {source_id!r} was already added")
        _require_short(text=source_id, name="source_id")
        _require_short(text=locator, name="locator")
        _require_short(text=media_type, name="media_type")
        record = SourceRecord(
            source_id=source_id,
            digest=sha256_hex(content=content),
            size_bytes=len(content),
            locator=locator,
            media_type=media_type,
        )
        self._sources[source_id] = record
        self._source_content[source_id] = content
        return record

    def source(self, *, source_id: str) -> SourceRecord | None:
        """Return the record of an added source, or None."""
        return self._sources.get(source_id)

    def cite(self, *, citation_id: str, source_id: str, quote: bytes | None = None) -> CitationRecord:
        """Bind a citation to an added source and, when a quote is given, to its first byte span."""
        if citation_id in self._citations:
            raise DuplicateRecord(f"citation {citation_id!r} was already recorded")
        _require_short(text=citation_id, name="citation_id")
        source = self._sources.get(source_id)
        if source is None:
            raise UnknownSource(source_id)
        span: ByteSpan | None = None
        quote_digest: str | None = None
        if quote is not None:
            start = self._source_content[source_id].find(quote) if quote else -1
            if start < 0:
                raise QuoteNotInSource(f"quote for {citation_id!r} is not in source {source_id!r}")
            span = ByteSpan(start=start, end=start + len(quote))
            quote_digest = sha256_hex(content=quote)
        record = CitationRecord(
            citation_id=citation_id,
            source_id=source_id,
            source_digest=source.digest,
            span=span,
            quote_digest=quote_digest,
        )
        self._citations[citation_id] = record
        return record

    def record_check(
        self,
        *,
        check_id: str,
        kind: CheckKind,
        verdict: CheckVerdict,
        checker_name: str,
        checker_version: str,
        subject: bytes | None = None,
        detail: str = "",
    ) -> CheckRecord:
        """Record the verdict a check produced; a verifier reports it as the emitter's claim."""
        if check_id in self._checks:
            raise DuplicateRecord(f"check {check_id!r} was already recorded")
        for name, text in (
            ("check_id", check_id),
            ("checker_name", checker_name),
            ("checker_version", checker_version),
            ("detail", detail),
        ):
            _require_short(text=text, name=name)
        record = CheckRecord(
            check_id=check_id,
            kind=kind,
            verdict=verdict,
            checker_name=checker_name,
            checker_version=checker_version,
            subject_digest=None if subject is None else sha256_hex(content=subject),
            detail=detail,
        )
        self._checks[check_id] = record
        return record

    def set_coverage(self, *, unit: str, total: int, cited: int) -> None:
        """Record how many units of the output carry a citation."""
        if isinstance(total, bool) or isinstance(cited, bool) or not 0 <= cited <= total:
            raise ValueError("coverage needs integers with 0 <= cited <= total")
        self._coverage = Coverage(unit=unit, total=total, cited=cited)

    def set_output(self, *, content: bytes) -> None:
        """Record the digest of the run's output; the pack is about this artifact."""
        self._output_digest = sha256_hex(content=content)

    def seal(self, *, signer: PackSigner, sealed_at: datetime) -> SealedPack:
        """Write the statement once, confirm it reads back, and sign those exact bytes."""
        if self._output_digest is None:
            raise IncompleteRunEvidence("set_output() must be called before seal()")
        if sealed_at.tzinfo is None:
            raise ValueError("sealed_at must carry a time zone")
        try:
            moment = sealed_at.astimezone(UTC)
        except OverflowError as error:
            raise ValueError("sealed_at is outside the supported range") from error
        evidence = RunEvidence(
            run_id=self._run_id,
            sealed_at=_SEALED_AT_FORMAT.format(moment=moment),
            emitter_name=self._emitter_name,
            emitter_version=self._emitter_version,
            output_digest=self._output_digest,
            sources=tuple(self._sources.values()),
            citations=tuple(self._citations.values()),
            checks=tuple(self._checks.values()),
            coverage=self._coverage,
        )
        try:
            payload = evidence.to_statement_bytes()
        except (UnicodeEncodeError, ValueError) as error:
            raise MalformedRunEvidence(f"the pack cannot be written: {error}") from error
        read_statement(payload=payload)
        return seal_statement(payload_type=PAYLOAD_TYPE, payload=payload, signer=signer)


def _require_short(*, text: str, name: str) -> None:
    if len(text) > MAX_FREE_TEXT_LENGTH:
        raise ValueError(f"{name} is longer than {MAX_FREE_TEXT_LENGTH} characters")
