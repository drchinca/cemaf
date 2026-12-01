"""SPEC-29: filling a pack from tracked citations and node results."""

from __future__ import annotations

import hashlib

import pytest

from cemaf.citation.models import Citation
from cemaf.citation.tracker import CitationTracker
from cemaf.core.types import NodeID
from cemaf.orchestration.results import NodeResult
from cemaf.retrieval.protocols import Document, SearchResult
from cemaf.run_evidence import CheckKind, CheckVerdict, DuplicateRecord, RunEvidencePack
from cemaf.run_evidence.from_run import (
    MissingSourceContent,
    SourceContentChanged,
    add_tracked_citations,
    record_gate_results,
    retrieved_content,
)

TEXT = "Límite: 40 unidades por día. Más requiere aprobación."
RESULT = SearchResult(document=Document(id="doc-a", content=TEXT), score=0.8, rank=1)
CONTENT = {"doc-a": TEXT.encode("utf-8")}
GATE = "gate_eval:draft"


def _pack() -> RunEvidencePack:
    return RunEvidencePack(run_id="run-0001", emitter_name="cemaf", emitter_version="test")


def _cited(*, citation_id: str, quote: str = "", url: str | None = "kb://doc-a") -> Citation:
    return Citation(id=citation_id, source_id="doc-a", source_type="document", quote=quote, url=url)


def test_a_citation_built_from_a_search_result_carries_the_digest_of_its_content() -> None:
    citation = Citation.from_search_result(RESULT)

    assert citation.source_digest == hashlib.sha256(TEXT.encode("utf-8")).hexdigest()
    assert Citation.from_dict(citation.to_dict()).source_digest == citation.source_digest
    assert "source_digest" not in _cited(citation_id="c0").to_dict()


def test_retrieved_content_maps_each_document_id_to_its_bytes() -> None:
    assert retrieved_content(results=[RESULT]) == CONTENT


def test_a_tracked_search_result_is_bound_to_the_retrieved_bytes_with_a_whole_source_span() -> None:
    tracker = CitationTracker()
    citation = tracker.track_search_result(RESULT)
    pack = _pack()

    (record,) = add_tracked_citations(
        pack=pack,
        citations=tracker.registry.get_all_citations(),
        source_content=retrieved_content(results=[RESULT]),
    )

    assert record.source_digest == citation.source_digest
    assert (record.span.start, record.span.end) == (0, len(CONTENT["doc-a"]))
    assert pack.source(source_id="doc-a").size_bytes == len(CONTENT["doc-a"])


def test_a_short_quote_becomes_a_span_inside_the_real_source_not_the_source_itself() -> None:
    pack = _pack()

    (record,) = add_tracked_citations(
        pack=pack, citations=[_cited(citation_id="c1", quote="40 unidades")], source_content=CONTENT
    )

    assert record.source_digest == hashlib.sha256(CONTENT["doc-a"]).hexdigest()
    assert CONTENT["doc-a"][record.span.start : record.span.end] == b"40 unidades"


def test_an_empty_or_unmatched_quote_binds_to_the_source_without_a_span() -> None:
    records = add_tracked_citations(
        pack=_pack(),
        citations=[_cited(citation_id="c1"), _cited(citation_id="c2", quote="RELATES_TO")],
        source_content=CONTENT,
    )

    assert [record.span for record in records] == [None, None]
    assert records[0].source_digest == records[1].source_digest


def test_a_citation_whose_source_bytes_were_not_supplied_is_refused_and_adds_nothing() -> None:
    pack = _pack()

    with pytest.raises(MissingSourceContent, match="doc-a"):
        add_tracked_citations(pack=pack, citations=[_cited(citation_id="c1")], source_content={})

    assert pack.source(source_id="doc-a") is None


def test_bytes_that_differ_from_the_ones_a_citation_was_made_from_are_refused() -> None:
    citation = Citation.from_search_result(RESULT)
    pack = _pack()

    with pytest.raises(SourceContentChanged, match="doc-a"):
        add_tracked_citations(pack=pack, citations=[citation], source_content={"doc-a": b"Otro texto."})

    assert pack.source(source_id="doc-a") is None


def test_a_repeated_citation_id_is_refused_before_anything_is_added() -> None:
    pack = _pack()

    with pytest.raises(DuplicateRecord):
        add_tracked_citations(
            pack=pack, citations=[_cited(citation_id="c1"), _cited(citation_id="c1")], source_content=CONTENT
        )

    assert pack.source(source_id="doc-a") is None


def test_a_locator_longer_than_the_cap_is_shortened() -> None:
    pack = _pack()

    add_tracked_citations(
        pack=pack, citations=[_cited(citation_id="c1", url="kb://" + "x" * 600)], source_content=CONTENT
    )

    assert len(pack.source(source_id="doc-a").locator) == 512


def test_a_node_that_succeeded_passed_each_named_gate_and_only_those() -> None:
    result = NodeResult(
        node_id=NodeID("draft"),
        success=True,
        output="the draft",
        metadata={"interceptors": {"pii_annotator": {"note": "not a gate"}, "reason": {"x": 1}}},
    )

    (check,) = record_gate_results(pack=_pack(), node_result=result, gate_ids=(GATE,))

    assert check.check_id == f"draft:{GATE}"
    assert (check.kind, check.verdict) == (CheckKind.GATE, CheckVerdict.PASS)
    assert check.subject_digest == hashlib.sha256(b"the draft").hexdigest()


def test_a_rejection_records_one_failure_bound_to_the_rejected_output() -> None:
    result = NodeResult(
        node_id=NodeID("draft"),
        success=False,
        metadata={
            "interceptors": {
                "rejected_by": GATE,
                "reason": "r" * 600,
                "rejected_output": "too short",
                "gate_rejected": True,
            }
        },
    )

    (check,) = record_gate_results(pack=_pack(), node_result=result, gate_ids=(GATE, "second_gate"))

    assert check.verdict is CheckVerdict.FAIL
    assert check.checker_name == GATE
    assert len(check.detail) == 512
    assert check.subject_digest == hashlib.sha256(b"too short").hexdigest()


def test_a_node_that_failed_before_its_gates_records_them_as_not_run() -> None:
    result = NodeResult(node_id=NodeID("draft"), success=False, error="agent raised")

    checks = record_gate_results(pack=_pack(), node_result=result, gate_ids=(GATE, "second_gate"))

    assert [check.verdict for check in checks] == [CheckVerdict.NOT_RUN, CheckVerdict.NOT_RUN]
    assert [check.subject_digest for check in checks] == [None, None]


def test_no_named_gate_records_nothing_for_a_node_that_was_not_rejected() -> None:
    result = NodeResult(node_id=NodeID("draft"), success=True, output="x")

    assert record_gate_results(pack=_pack(), node_result=result, gate_ids=()) == ()


def test_recording_the_same_node_twice_is_refused() -> None:
    pack = _pack()
    result = NodeResult(node_id=NodeID("draft"), success=True, output="x")
    record_gate_results(pack=pack, node_result=result, gate_ids=(GATE,))

    with pytest.raises(DuplicateRecord):
        record_gate_results(pack=pack, node_result=result, gate_ids=(GATE,))
