"""Integration: a real gated DAG run becomes a run evidence pack that the real command line checks.

Real executor, real CitationTracker, real GateEvalInterceptor with the citation
membership evaluator, real Ed25519 key, and `cemaf evidence verify` run in a
subprocess against files on disk. The pack is then edited and checked again.
No mocks (SPEC-29 §10).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel

from cemaf.agents.base import AgentContext, AgentResult, AgentState
from cemaf.agents.registry import AgentRegistry
from cemaf.bootstrap import create_executor
from cemaf.citation.eval import CitationMembershipEvaluator
from cemaf.citation.models import Citation
from cemaf.citation.registry import StaticSourceRegistry
from cemaf.citation.tracker import CitationTracker
from cemaf.context.patch import SecurityLevel
from cemaf.core.types import AgentID, NodeID
from cemaf.interceptors import GateEvalInterceptor, create_interceptor_pipeline
from cemaf.orchestration.dag import DAG, Node
from cemaf.orchestration.executor import ExecutorConfig
from cemaf.orchestration.results import ExecutionResult, NodeResult
from cemaf.orchestration.services import RuntimeServices
from cemaf.retrieval.protocols import Document, SearchResult
from cemaf.run_evidence import (
    CheckVerdict,
    Ed25519PackSigner,
    RunEvidencePack,
    SealedPack,
    verify_run_evidence,
)
from cemaf.run_evidence.from_run import (
    MissingSourceContent,
    add_tracked_citations,
    record_gate_results,
    retrieved_content,
    seal_run,
)
from cemaf.run_evidence.reading import read_statement

POLICY_TEXT = "The cap is 40 units per day. Requests above the cap need written approval."
MEMO_TEXT = "El límite se revisó por última vez en marzo."
ANSWER_TEXT = "The daily cap is 40 units; going above it needs written approval."
GATE_ID = "gate_eval:answer"
RETRIEVED = (
    SearchResult(document=Document(id="policy-7", content=POLICY_TEXT), score=0.9, rank=1),
    SearchResult(document=Document(id="memo-12", content=MEMO_TEXT), score=0.6, rank=2),
)


class _AnswerGoal(BaseModel):
    pass


class _Answer:
    """Answers with the citations it was handed."""

    def __init__(self, citations: list[Citation]) -> None:
        self._citations = citations

    @property
    def id(self) -> AgentID:
        return AgentID("answer")

    @property
    def description(self) -> str:
        return "answers with citations"

    @property
    def skills(self) -> tuple[()]:
        return ()

    async def run(self, goal: _AnswerGoal, context: AgentContext) -> AgentResult[dict[str, object]]:
        payload = {"answer": ANSWER_TEXT, "citations": [citation.to_dict() for citation in self._citations]}
        return AgentResult.ok(output=payload, state=AgentState())


async def _run_gated(*, cited: list[Citation]) -> ExecutionResult:
    registry = AgentRegistry()
    registry.register_agent(agent_instance=_Answer(cited), goal_type=_AnswerGoal)
    gate = GateEvalInterceptor(
        evaluators=(
            CitationMembershipEvaluator(registry=StaticSourceRegistry.from_iterable(["policy-7", "memo-12"])),
        ),
        node_pattern="answer",
        threshold=0.5,
    )
    executor = create_executor(
        clearance=SecurityLevel.CONFIDENTIAL,
        agent_registry=registry,
        config=ExecutorConfig(enable_events=False),
        services=RuntimeServices(interceptor_pipeline=create_interceptor_pipeline(interceptors=(gate,))),
    )
    node = Node.agent(id="answer", name="answer", agent_id="answer", output_key="final")
    return await executor.run(
        dag=DAG(name="gated_answer", nodes=(node,), edges=(), entry_node=NodeID("answer"))
    )


async def _run_gated_answer(*, cited: list[Citation]) -> NodeResult:
    run = await _run_gated(cited=cited)
    return next(result for result in run.node_results if result.node_id == NodeID("answer"))


def _output_bytes(node_result: NodeResult) -> bytes:
    return json.dumps(node_result.output, sort_keys=True, ensure_ascii=False).encode("utf-8")


def _verify_on_the_command_line(
    *, arguments: list[str], as_json: bool = True, environment: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed interpreter and module, test-controlled arguments
        [
            sys.executable,
            "-m",
            "cemaf.cli",
            "evidence",
            "verify",
            *arguments,
            *(["--json"] if as_json else []),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        env=None if environment is None else {**os.environ, **environment},
    )


@pytest.mark.asyncio
async def test_a_gated_run_becomes_a_pack_the_command_line_trusts_until_it_is_edited(tmp_path: Path) -> None:
    tracker = CitationTracker()
    tracked = tracker.track_search_results(list(RETRIEVED))
    node_result = await _run_gated_answer(cited=tracked)
    assert node_result.success is True

    signer = Ed25519PackSigner.generate()
    answer = _output_bytes(node_result)
    pack = RunEvidencePack(run_id="corrida-0001-año", emitter_name="cemaf", emitter_version="test")
    bound = add_tracked_citations(
        pack=pack,
        citations=tracker.registry.get_all_citations(),
        source_content=retrieved_content(results=RETRIEVED),
    )
    checks = record_gate_results(pack=pack, node_result=node_result, gate_ids=(GATE_ID,), subject=answer)
    pack.set_output(content=answer)
    sealed = pack.seal(signer=signer, sealed_at=datetime.now(tz=UTC))

    assert [record.source_digest for record in bound] == [citation.source_digest for citation in tracked]
    assert [check.verdict for check in checks] == [CheckVerdict.PASS]
    assert [check.check_id for check in checks] == [f"answer:{GATE_ID}"]
    assert [(record.span.start, record.span.end) for record in bound] == [
        (0, len(POLICY_TEXT.encode("utf-8"))),
        (0, len(MEMO_TEXT.encode("utf-8"))),
    ]
    assert POLICY_TEXT not in sealed.payload.decode("utf-8")

    pack_file = tmp_path / "run.evidence.json"
    key_file = tmp_path / "signer.pub"
    policy_file = tmp_path / "policy-7.txt"
    memo_file = tmp_path / "memo-12.txt"
    answer_file = tmp_path / "answer.txt"
    pack_file.write_bytes(sealed.to_json())
    key_file.write_bytes(signer.public_key)
    policy_file.write_bytes(POLICY_TEXT.encode("utf-8"))
    memo_file.write_bytes(MEMO_TEXT.encode("utf-8"))
    answer_file.write_bytes(answer)
    arguments = [
        str(pack_file),
        "--public-key",
        str(key_file),
        "--source",
        f"policy-7={policy_file}",
        "--source",
        f"memo-12={memo_file}",
        "--output",
        str(answer_file),
    ]

    trusted = _verify_on_the_command_line(arguments=arguments)

    report = json.loads(trusted.stdout)
    statuses = {finding["check"]: finding["status"] for finding in report["findings"]}
    assert trusted.returncode == 0, trusted.stdout + trusted.stderr
    assert report["trusted"] is True
    assert statuses == {
        "signature": "verified",
        "statement": "verified",
        "citation_binding": "verified",
        "source_bytes": "verified",
        "output": "verified",
        "recorded_checks": "not_checked",
        "anchor": "not_checked",
    }

    plain = _verify_on_the_command_line(
        arguments=arguments, as_json=False, environment={"PYTHONIOENCODING": "ascii"}
    )

    assert plain.returncode == 0, plain.stdout + plain.stderr
    assert plain.stdout.splitlines()[0].split()[:2] == ["signature", "verified"]
    assert plain.stdout.splitlines()[-1].split() == ["trusted", "yes"]

    statement = json.loads(sealed.payload)
    statement["predicate"]["checks"][0]["verdict"] = "fail"
    edited = SealedPack(
        payload_type=sealed.payload_type,
        payload=json.dumps(statement, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        signatures=sealed.signatures,
    )
    pack_file.write_bytes(edited.to_json())

    rejected = _verify_on_the_command_line(arguments=arguments)

    edited_report = json.loads(rejected.stdout)
    edited_statuses = {finding["check"]: finding["status"] for finding in edited_report["findings"]}
    assert rejected.returncode == 1
    assert edited_report["trusted"] is False
    assert edited_statuses["signature"] == "failed"
    assert edited_statuses["source_bytes"] == "not_checked"

    policy_file.write_bytes(b"The cap is 90 units per day.")
    pack_file.write_bytes(sealed.to_json())

    swapped = _verify_on_the_command_line(arguments=arguments)

    assert swapped.returncode == 1
    swapped_statuses = {
        finding["check"]: finding["status"] for finding in json.loads(swapped.stdout)["findings"]
    }
    assert swapped_statuses["signature"] == "verified"
    assert swapped_statuses["source_bytes"] == "failed"


@pytest.mark.asyncio
async def test_a_rejected_gate_is_recorded_as_a_failed_check() -> None:
    tracker = CitationTracker()
    tracked = tracker.track_search_results(list(RETRIEVED))
    fabricated = Citation(id="cite-made-up", source_id="never-retrieved", source_type="document", title="x")

    node_result = await _run_gated_answer(cited=[*tracked, fabricated])
    assert node_result.success is False

    pack = RunEvidencePack(run_id="run-0002", emitter_name="cemaf", emitter_version="test")
    add_tracked_citations(
        pack=pack,
        citations=tracker.registry.get_all_citations(),
        source_content=retrieved_content(results=RETRIEVED),
    )
    record_gate_results(pack=pack, node_result=node_result, gate_ids=(GATE_ID,))
    pack.set_output(content=b"")
    sealed = pack.seal(signer=Ed25519PackSigner.generate(), sealed_at=datetime.now(tz=UTC))

    evidence = read_statement(payload=sealed.payload)
    assert [check.verdict for check in evidence.checks] == [CheckVerdict.FAIL]
    assert evidence.checks[0].check_id == f"answer:{GATE_ID}"
    assert "never-retrieved" in evidence.checks[0].detail
    assert [citation.citation_id for citation in evidence.citations] == [citation.id for citation in tracked]


@pytest.mark.asyncio
async def test_one_call_seals_a_finished_run_and_the_verifier_trusts_it() -> None:
    tracker = CitationTracker()
    tracked = tracker.track_search_results(list(RETRIEVED))
    run = await _run_gated(cited=tracked)
    answer = _output_bytes(run.node_results[0])
    signer = Ed25519PackSigner.generate()

    sealed = seal_run(
        result=run,
        signer=signer,
        output=answer,
        citations=tracker.registry.get_all_citations(),
        source_content=retrieved_content(results=RETRIEVED),
        gate_ids_by_node={"answer": (GATE_ID,)},
    )

    evidence = read_statement(payload=sealed.payload)
    assert evidence.run_id == str(run.run_id)
    assert [check.check_id for check in evidence.checks] == [f"answer:{GATE_ID}"]
    assert [check.verdict for check in evidence.checks] == [CheckVerdict.PASS]
    assert sorted(source.source_id for source in evidence.sources) == ["memo-12", "policy-7"]
    report = verify_run_evidence(
        pack=sealed.to_json(),
        public_key=signer.public_key,
        sources=retrieved_content(results=RETRIEVED),
        output=answer,
    )
    assert report.trusted
    assert {finding.check.value: finding.status.value for finding in report.findings} == {
        "signature": "verified",
        "statement": "verified",
        "citation_binding": "verified",
        "source_bytes": "verified",
        "output": "verified",
        "recorded_checks": "not_checked",
        "anchor": "not_checked",
    }


@pytest.mark.asyncio
async def test_sealing_a_rejected_run_records_the_failure_without_being_told_the_gate() -> None:
    tracker = CitationTracker()
    tracked = tracker.track_search_results(list(RETRIEVED))
    fabricated = Citation(id="cite-made-up", source_id="never-retrieved", source_type="document", title="x")
    run = await _run_gated(cited=[*tracked, fabricated])
    assert run.node_results[0].success is False

    sealed = seal_run(result=run, signer=Ed25519PackSigner.generate(), output=b"")

    evidence = read_statement(payload=sealed.payload)
    assert [(check.check_id, check.verdict) for check in evidence.checks] == [
        (f"answer:{GATE_ID}", CheckVerdict.FAIL)
    ]
    assert evidence.sources == ()


@pytest.mark.asyncio
async def test_sealing_with_citations_but_no_retrieved_bytes_is_refused() -> None:
    tracker = CitationTracker()
    tracked = tracker.track_search_results(list(RETRIEVED))
    run = await _run_gated(cited=tracked)

    with pytest.raises(MissingSourceContent):
        seal_run(
            result=run,
            signer=Ed25519PackSigner.generate(),
            output=b"x",
            citations=tracker.registry.get_all_citations(),
        )
