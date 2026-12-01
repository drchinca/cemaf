"""Offline check of a run evidence pack with only a public key (SPEC-29).

Imports only the standard library and the sibling format, reading and envelope modules.
Every finding is verified, failed or not checked; a missing input is never a pass.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from cemaf.run_evidence.envelope import SealedPack, signature_problem
from cemaf.run_evidence.format import (
    FORMAT_VERSION,
    PAYLOAD_TYPE,
    MalformedRunEvidence,
    RunEvidence,
    sha256_hex,
)
from cemaf.run_evidence.reading import read_statement

_SEALED_AT_FORMAT: Final[str] = "%Y-%m-%dT%H:%M:%SZ"
_CLOCK_TOLERANCE: Final[timedelta] = timedelta(minutes=5)


class FindingName(StrEnum):
    SIGNATURE = "signature"
    STATEMENT = "statement"
    CITATION_BINDING = "citation_binding"
    SOURCE_BYTES = "source_bytes"
    OUTPUT = "output"
    RECORDED_CHECKS = "recorded_checks"
    ANCHOR = "anchor"


class FindingStatus(StrEnum):
    VERIFIED = "verified"
    FAILED = "failed"
    NOT_CHECKED = "not_checked"


@dataclass(frozen=True, slots=True)
class Finding:
    """The result of one check on a pack."""

    check: FindingName
    status: FindingStatus
    detail: str


@dataclass(frozen=True, slots=True)
class VerificationReport:
    """Every finding for one pack, in a fixed order."""

    findings: tuple[Finding, ...]

    @property
    def failed(self) -> bool:
        """True when any finding failed."""
        return any(finding.status is FindingStatus.FAILED for finding in self.findings)

    @property
    def trusted(self) -> bool:
        """True only when the signature verified and nothing failed."""
        return self.finding(name=FindingName.SIGNATURE).status is FindingStatus.VERIFIED and not self.failed

    def finding(self, *, name: FindingName) -> Finding:
        """Return the finding with this name."""
        return next(finding for finding in self.findings if finding.check is name)

    def to_dict(self) -> dict[str, Any]:
        """A JSON-ready summary: format version, trusted flag and each finding."""
        return {
            "format_version": FORMAT_VERSION,
            "trusted": self.trusted,
            "findings": [
                {"check": finding.check.value, "status": finding.status.value, "detail": finding.detail}
                for finding in self.findings
            ],
        }


def verify_run_evidence(
    *,
    pack: bytes,
    public_key: bytes | None = None,
    sources: Mapping[str, bytes] | None = None,
    output: bytes | None = None,
    timestamp_certificates: bytes | None = None,
    max_timestamp_delay: timedelta | None = None,
) -> VerificationReport:
    """Check a pack offline; content and anchor findings are only verified under a verified signature."""
    try:
        sealed = SealedPack.from_json(data=pack)
    except MalformedRunEvidence as error:
        return _unreadable_report(reason=f"envelope could not be read: {error}")

    signature = _check_signature(sealed=sealed, public_key=public_key)
    evidence, statement = _check_statement(sealed=sealed)

    if signature.status is not FindingStatus.VERIFIED or evidence is None:
        reason = (
            "the statement is not well-formed"
            if evidence is None
            else "the signature did not verify, so the content could have been written by anyone"
        )
        content = tuple(
            _not_checked(name=name, detail=reason)
            for name in (FindingName.CITATION_BINDING, FindingName.SOURCE_BYTES, FindingName.OUTPUT)
        )
        anchor = _not_checked(name=FindingName.ANCHOR, detail=reason)
    else:
        anchor = _check_anchor(
            sealed=sealed,
            evidence=evidence,
            certificates=timestamp_certificates,
            max_delay=max_timestamp_delay,
        )
        content = (
            _check_citation_binding(evidence=evidence),
            _check_source_bytes(evidence=evidence, sources=sources),
            _check_output(evidence=evidence, output=output),
        )

    checks_recorded = 0 if evidence is None else len(evidence.checks)
    return VerificationReport(
        findings=(
            signature,
            statement,
            *content,
            _not_checked(
                name=FindingName.RECORDED_CHECKS,
                detail=f"{checks_recorded} check(s) asserted by the emitter; not re-run",
            ),
            anchor,
        )
    )


def _check_anchor(
    *,
    sealed: SealedPack,
    evidence: RunEvidence,
    certificates: bytes | None,
    max_delay: timedelta | None,
) -> Finding:
    count = len(sealed.timestamps)
    if not count:
        return _not_checked(name=FindingName.ANCHOR, detail="the pack carries no timestamp")
    if certificates is None:
        detail = f"{count} timestamp(s) present; no timestamp authority certificates were supplied"
        return _not_checked(name=FindingName.ANCHOR, detail=detail)
    try:
        from cemaf.run_evidence.timestamp import TimestampRejected, read_timestamp  # noqa: PLC0415
    except ImportError:
        detail = f"{count} timestamp(s) present; install the timestamp extra (rfc3161-client) to check them"
        return _not_checked(name=FindingName.ANCHOR, detail=detail)

    sealed_at = datetime.strptime(evidence.sealed_at, _SEALED_AT_FORMAT).replace(tzinfo=UTC)
    signature = sealed.signatures[0].signature
    details: list[str] = []
    for position, response in enumerate(sealed.timestamps, start=1):
        try:
            reading = read_timestamp(response=response, message=signature, certificates=certificates)
        except TimestampRejected as error:
            return Finding(
                check=FindingName.ANCHOR, status=FindingStatus.FAILED, detail=f"timestamp {position} {error}"
            )
        gap = reading.time - sealed_at
        if gap < -_CLOCK_TOLERANCE:
            problem = f"timestamp {position} predates sealed_at by {int(-gap.total_seconds())} s"
            return Finding(check=FindingName.ANCHOR, status=FindingStatus.FAILED, detail=problem)
        if max_delay is not None and gap > max_delay:
            problem = (
                f"timestamp {position} is {int(gap.total_seconds())} s after sealed_at, "
                f"more than the {int(max_delay.total_seconds())} s allowed"
            )
            return Finding(check=FindingName.ANCHOR, status=FindingStatus.FAILED, detail=problem)
        moment = reading.time.strftime(_SEALED_AT_FORMAT)
        details.append(
            f"timestamped {moment} by {reading.authority}; {int(gap.total_seconds())} s after sealed_at"
        )
    return Finding(check=FindingName.ANCHOR, status=FindingStatus.VERIFIED, detail="; ".join(details))


def _not_checked(*, name: FindingName, detail: str) -> Finding:
    return Finding(check=name, status=FindingStatus.NOT_CHECKED, detail=detail)


def _unreadable_report(*, reason: str) -> VerificationReport:
    failed = tuple(
        Finding(check=name, status=FindingStatus.FAILED, detail=reason)
        for name in (FindingName.SIGNATURE, FindingName.STATEMENT)
    )
    skipped = tuple(
        _not_checked(name=name, detail="the pack could not be read")
        for name in (
            FindingName.CITATION_BINDING,
            FindingName.SOURCE_BYTES,
            FindingName.OUTPUT,
            FindingName.RECORDED_CHECKS,
            FindingName.ANCHOR,
        )
    )
    return VerificationReport(findings=(*failed, *skipped))


def _check_signature(*, sealed: SealedPack, public_key: bytes | None) -> Finding:
    if public_key is None:
        return _not_checked(name=FindingName.SIGNATURE, detail="no public key was supplied")
    problem = signature_problem(pack=sealed, public_key=public_key)
    if problem is not None:
        return Finding(check=FindingName.SIGNATURE, status=FindingStatus.FAILED, detail=problem)
    return Finding(
        check=FindingName.SIGNATURE, status=FindingStatus.VERIFIED, detail="signed by the supplied public key"
    )


def _check_statement(*, sealed: SealedPack) -> tuple[RunEvidence | None, Finding]:
    if sealed.payload_type != PAYLOAD_TYPE:
        detail = f"payload type is {sealed.payload_type!r}, expected {PAYLOAD_TYPE!r}"
        return None, Finding(check=FindingName.STATEMENT, status=FindingStatus.FAILED, detail=detail)
    try:
        evidence = read_statement(payload=sealed.payload)
    except MalformedRunEvidence as error:
        return None, Finding(check=FindingName.STATEMENT, status=FindingStatus.FAILED, detail=str(error))
    detail = f"well-formed v{FORMAT_VERSION} statement for run {evidence.run_id!r}"
    return evidence, Finding(check=FindingName.STATEMENT, status=FindingStatus.VERIFIED, detail=detail)


def _check_citation_binding(*, evidence: RunEvidence) -> Finding:
    if not evidence.citations:
        return _not_checked(name=FindingName.CITATION_BINDING, detail="the pack has no citations")
    sources = {source.source_id: source for source in evidence.sources}
    problems: list[str] = []
    for citation in evidence.citations:
        source = sources.get(citation.source_id)
        if source is None:
            problems.append(f"{citation.citation_id}: source {citation.source_id!r} is not recorded")
        elif source.digest != citation.source_digest:
            problems.append(f"{citation.citation_id}: digest differs from source {citation.source_id!r}")
        elif citation.span is not None and citation.span.end > source.size_bytes:
            problems.append(f"{citation.citation_id}: span ends past the source")
    if problems:
        return Finding(
            check=FindingName.CITATION_BINDING, status=FindingStatus.FAILED, detail="; ".join(problems)
        )
    return Finding(
        check=FindingName.CITATION_BINDING,
        status=FindingStatus.VERIFIED,
        detail=f"{len(evidence.citations)} citation(s) bound to a recorded source",
    )


def _check_source_bytes(*, evidence: RunEvidence, sources: Mapping[str, bytes] | None) -> Finding:
    supplied = sources or {}
    if not evidence.sources:
        return _not_checked(name=FindingName.SOURCE_BYTES, detail="the pack records no sources")
    problems: list[str] = []
    missing = 0
    for source in evidence.sources:
        content = supplied.get(source.source_id)
        if content is None:
            missing += 1
        elif len(content) != source.size_bytes or sha256_hex(content=content) != source.digest:
            problems.append(f"{source.source_id}: supplied bytes do not match the recorded digest and size")
    recorded = {source.source_id: source for source in evidence.sources}
    for citation in evidence.citations:
        content = supplied.get(citation.source_id)
        cited_source = recorded.get(citation.source_id)
        if content is None or cited_source is None or citation.span is None:
            continue
        if sha256_hex(content=content) != cited_source.digest:
            continue
        quoted = content[citation.span.start : citation.span.end]
        if sha256_hex(content=quoted) != citation.quote_digest:
            problems.append(f"{citation.citation_id}: bytes at the span do not match the quote digest")
    unrecorded = len(supplied.keys() - recorded.keys())
    if unrecorded:
        problems.append(f"{unrecorded} supplied source id(s) are not recorded in the pack")
    if problems:
        return Finding(
            check=FindingName.SOURCE_BYTES, status=FindingStatus.FAILED, detail="; ".join(problems)
        )
    if missing:
        detail = f"bytes for {missing} of {len(evidence.sources)} source(s) were not supplied"
        return _not_checked(name=FindingName.SOURCE_BYTES, detail=detail)
    return Finding(
        check=FindingName.SOURCE_BYTES,
        status=FindingStatus.VERIFIED,
        detail=f"bytes for {len(evidence.sources)} source(s) match their digests and quoted spans",
    )


def _check_output(*, evidence: RunEvidence, output: bytes | None) -> Finding:
    if output is None:
        return _not_checked(name=FindingName.OUTPUT, detail="no output was supplied")
    if sha256_hex(content=output) != evidence.output_digest:
        return Finding(
            check=FindingName.OUTPUT,
            status=FindingStatus.FAILED,
            detail="supplied output does not match the subject digest",
        )
    return Finding(
        check=FindingName.OUTPUT,
        status=FindingStatus.VERIFIED,
        detail="supplied output matches the subject digest",
    )
