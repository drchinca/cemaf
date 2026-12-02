"""Fill and seal a run evidence pack from a CEMAF run: citations, gate results, output (SPEC-29).

Nothing here is inferred. Source bytes are the ones the caller retrieved, never a
citation's quote, and a gate is recorded only under an id the caller names.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from cemaf import __version__
from cemaf.citation.models import Citation
from cemaf.core.utils import utc_now
from cemaf.orchestration.results import ExecutionResult, NodeResult
from cemaf.retrieval.protocols import SearchResult
from cemaf.run_evidence.envelope import PackSigner, SealedPack
from cemaf.run_evidence.format import (
    MAX_FREE_TEXT_LENGTH,
    CheckKind,
    CheckRecord,
    CheckVerdict,
    CitationRecord,
    sha256_hex,
)
from cemaf.run_evidence.pack import DuplicateRecord, RunEvidencePack

_TEXT_ENCODING = "utf-8"
_INTERCEPTORS_KEY = "interceptors"
_GATE_REJECTED_KEY = "gate_rejected"
_REJECTED_BY_KEY = "rejected_by"
_REJECTED_OUTPUT_KEY = "rejected_output"
_REASON_KEY = "reason"
_UNNAMED_GATE = "unnamed-gate"
_EMITTER_NAME = "cemaf"


class MissingSourceContent(LookupError):
    """A citation names a source whose retrieved bytes were not supplied."""


class SourceContentChanged(ValueError):
    """The supplied bytes for a source are not the bytes a citation was made from."""


def retrieved_content(*, results: Iterable[SearchResult]) -> dict[str, bytes]:
    """Map each retrieved document id to its content as UTF-8 bytes."""
    return {result.document.id: result.document.content.encode(_TEXT_ENCODING) for result in results}


def add_tracked_citations(
    *,
    pack: RunEvidencePack,
    citations: Iterable[Citation],
    source_content: Mapping[str, bytes],
) -> tuple[CitationRecord, ...]:
    """Add each cited source from the retrieved bytes and bind every citation to it.

    A citation's quote becomes a byte span when it occurs in the source; otherwise the
    citation is bound to the source digest alone. Nothing is added unless all can be.
    """
    tracked = tuple(citations)
    citation_ids = [citation.id for citation in tracked]
    if len(set(citation_ids)) != len(citation_ids):
        raise DuplicateRecord("the same citation id appears more than once")
    for citation in tracked:
        content = source_content.get(citation.source_id)
        if content is None:
            raise MissingSourceContent(citation.source_id)
        digest = sha256_hex(content=content)
        recorded = pack.source(source_id=citation.source_id)
        if citation.source_digest not in (None, digest) or (
            recorded is not None and recorded.digest != digest
        ):
            raise SourceContentChanged(
                f"bytes supplied for source {citation.source_id!r} are not the bytes "
                f"citation {citation.id!r} was made from"
            )

    records: list[CitationRecord] = []
    for citation in tracked:
        content = source_content[citation.source_id]
        if pack.source(source_id=citation.source_id) is None:
            locator = (citation.url or "")[:MAX_FREE_TEXT_LENGTH]
            pack.add_source(source_id=citation.source_id, content=content, locator=locator)
        quote = citation.quote.encode(_TEXT_ENCODING)
        quoted = quote if quote and quote in content else None
        records.append(pack.cite(citation_id=citation.id, source_id=citation.source_id, quote=quoted))
    return tuple(records)


def record_gate_results(
    *,
    pack: RunEvidencePack,
    node_result: NodeResult,
    gate_ids: Sequence[str],
    subject: bytes | None = None,
) -> tuple[CheckRecord, ...]:
    """Record the outcome of the named gates for one node.

    A gate rejection records one failure under the id of the gate that rejected. A node
    that succeeded passed every gate in its pipeline, so each named gate is a pass. A node
    that failed for another reason records each named gate as not run.
    """
    gates = (node_result.metadata or {}).get(_INTERCEPTORS_KEY)
    block = gates if isinstance(gates, dict) else {}
    node_id = str(node_result.node_id)
    if block.get(_GATE_REJECTED_KEY):
        rejected = _record(
            pack=pack,
            node_id=node_id,
            gate_id=str(block.get(_REJECTED_BY_KEY) or _UNNAMED_GATE),
            verdict=CheckVerdict.FAIL,
            subject=subject if subject is not None else _text_bytes(value=block.get(_REJECTED_OUTPUT_KEY)),
            detail=str(block.get(_REASON_KEY) or ""),
        )
        return (rejected,)
    verdict = CheckVerdict.PASS if node_result.success else CheckVerdict.NOT_RUN
    checked = subject if subject is not None else _text_bytes(value=node_result.output)
    return tuple(
        _record(
            pack=pack,
            node_id=node_id,
            gate_id=gate_id,
            verdict=verdict,
            subject=checked if node_result.success else None,
            detail="",
        )
        for gate_id in gate_ids
    )


def seal_run(
    *,
    result: ExecutionResult,
    signer: PackSigner,
    output: bytes,
    citations: Iterable[Citation] = (),
    source_content: Mapping[str, bytes] | None = None,
    gate_ids_by_node: Mapping[str, Sequence[str]] | None = None,
) -> SealedPack:
    """Seal one finished run: its citations, the gate outcome of every node, and the output's digest.

    A node a gate rejected is always recorded. A gate that accepted is recorded only when
    it is named for its node in gate_ids_by_node.
    """
    pack = RunEvidencePack(run_id=str(result.run_id), emitter_name=_EMITTER_NAME, emitter_version=__version__)
    add_tracked_citations(pack=pack, citations=citations, source_content=source_content or {})
    named = gate_ids_by_node or {}
    for node_result in result.node_results:
        record_gate_results(
            pack=pack, node_result=node_result, gate_ids=named.get(str(node_result.node_id), ())
        )
    pack.set_output(content=output)
    return pack.seal(signer=signer, sealed_at=utc_now())


def _text_bytes(*, value: object) -> bytes | None:
    return value.encode(_TEXT_ENCODING, errors="replace") if isinstance(value, str) else None


def _record(
    *,
    pack: RunEvidencePack,
    node_id: str,
    gate_id: str,
    verdict: CheckVerdict,
    subject: bytes | None,
    detail: str,
) -> CheckRecord:
    return pack.record_check(
        check_id=f"{node_id}:{gate_id}",
        kind=CheckKind.GATE,
        verdict=verdict,
        checker_name=gate_id,
        checker_version=f"cemaf {__version__}",
        subject=subject,
        detail=detail.encode(_TEXT_ENCODING, errors="replace").decode(_TEXT_ENCODING)[:MAX_FREE_TEXT_LENGTH],
    )
