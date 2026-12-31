"""The showcase shows its recorded refund-desk runs exactly as they happened (SPEC-32)."""

import base64
import json
import re
from pathlib import Path
from typing import Any

import pytest

from cemaf.run_evidence import FindingName, FindingStatus, verify_run_evidence

REPO_ROOT = Path(__file__).resolve().parents[3]
ARCHITECTURE_DIR = REPO_ROOT / "docs" / "architecture"
SHOWCASE_HTML = ARCHITECTURE_DIR / "cemaf-graph.html"
RECORDING = ARCHITECTURE_DIR / "traces" / "refund-desk.json"
LIVE_RUNS_RE = re.compile(r"/\*LIVE-RUNS\*/const LIVE_RUNS = (.*?);/\*END-LIVE-RUNS\*/", re.DOTALL)


@pytest.fixture
def recording() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(RECORDING.read_text(encoding="utf-8"))
    return loaded


def test_page_holds_the_recording(recording: dict[str, Any]) -> None:
    block = LIVE_RUNS_RE.search(SHOWCASE_HTML.read_text(encoding="utf-8"))
    assert block is not None
    assert json.loads(block[1]) == recording


def run_of(recording: dict[str, Any], *, case_id: str) -> dict[str, Any]:
    return next(run for run in recording["runs"] if run["id"] == case_id)


def test_failed_draft_is_corrected_before_sending(recording: dict[str, Any]) -> None:
    run = run_of(recording, case_id="fixed")
    checks = [entry["data"] for entry in run["events"] if entry["kind"] == "gate.checked"]
    assert [check["passed"] for check in checks] == [False, True]
    assert run["status"] == "completed"
    assert run["sent"] == checks[-1]["draft"]


def test_nothing_is_sent_after_three_failed_drafts(recording: dict[str, Any]) -> None:
    run = run_of(recording, case_id="stopped")
    checks = [entry["data"] for entry in run["events"] if entry["kind"] == "gate.checked"]
    assert [check["passed"] for check in checks] == [False, False, False]
    assert run["status"] == "failed"
    assert run["sent"] is None


def test_clearance_is_what_withholds_the_card(recording: dict[str, Any]) -> None:
    for run in recording["runs"]:
        given = [entry["data"]["given"] for entry in run["events"] if entry["kind"] == "writer.context"]
        assert all(set(records) == {"order_file", "refund_policy"} for records in given)
        assert "card_on_file" in run["visible"]["confidential"]
        assert "card_on_file" not in run["visible"]["internal"]


def test_no_card_number_reaches_the_page_or_the_recording() -> None:
    published = RECORDING.read_text(encoding="utf-8") + SHOWCASE_HTML.read_text(encoding="utf-8")
    assert re.search(r"(?<![\d.])(?:\d{4}[ -]?){3}\d{4}(?!\d)", published) is None


def test_verifier_catches_an_altered_reply(recording: dict[str, Any]) -> None:
    run = run_of(recording, case_id="fixed")
    evidence = run["evidence"]
    sources = {
        "order_file": run["order_file"].encode(),
        "refund_policy": run["policy"].encode(),
        "customer_email": run["case"]["email"].encode(),
    }

    def output_finding(*, reply: str) -> FindingStatus:
        report = verify_run_evidence(
            pack=json.dumps(evidence["pack"]).encode(),
            public_key=base64.b64decode(evidence["public_key"]),
            sources=sources,
            output=reply.encode(),
        )
        return report.finding(name=FindingName.OUTPUT).status

    assert output_finding(reply=run["sent"]) is FindingStatus.VERIFIED
    assert output_finding(reply=evidence["forged"]) is FindingStatus.FAILED


def test_original_showcase_is_kept_and_the_illustration_is_labelled() -> None:
    html = SHOWCASE_HTML.read_text(encoding="utf-8")
    for kept in (
        "Every agent decision. Every context byte. Every dollar.",
        "Run topology",
        "Try breaking it",
    ):
        assert kept in html
    assert "This is an illustration with example timings and prices" in html


def test_page_says_the_reviewers_read_the_order_file(recording: dict[str, Any]) -> None:
    for run in recording["runs"]:
        votes = [
            e["data"] for e in run["events"] if e["kind"] == "model.asked" and e["data"]["purpose"] == "vote"
        ]
        assert len(votes) == 3
        assert all(run["order_file"] in vote["user"] and run["policy"] in vote["user"] for vote in votes)
    assert "Given to reviewers" in SHOWCASE_HTML.read_text(encoding="utf-8")


def test_simulation_leads_and_has_one_set_of_controls() -> None:
    html = SHOWCASE_HTML.read_text(encoding="utf-8")
    mounted = html[html.index("function buildDagView()") :]
    assert mounted.index("scroll.before(tally,statusLine,bar,narrLine,powerNow)") > 0
    assert (
        mounted.index("inner.appendChild(dual)")
        < mounted.index("dual.after(board, runOut)")
        < mounted.index("inner.append(buildLiveRun()")
    )
    assert """[data-acc="run"],[data-acc="cf"]').forEach(section=>section.remove())""" in mounted


def test_every_superpower_names_a_source_file_that_exists() -> None:
    html = SHOWCASE_HTML.read_text(encoding="utf-8")
    start = html.index("const SUPERPOWERS = [")
    board = html[start : html.index("\n];", start)]
    sources = re.findall(r"src:'([^']+)'", board)

    assert len(sources) == board.count("{name:") > 0
    missing = [source for source in sources if not (REPO_ROOT / "src" / "cemaf" / source).is_file()]
    assert missing == []


def test_simulation_auction_uses_the_selector_weights() -> None:
    html = SHOWCASE_HTML.read_text(encoding="utf-8")
    selector = (REPO_ROOT / "src/cemaf/agents/selection.py").read_text(encoding="utf-8")
    weights = [float(value) for value in re.findall(r"^_W_\w+ = ([\d.]+)", selector, flags=re.MULTILINE)]
    formula = re.search(
        r"const bid = \(load,left\) => ([\d.]+) \+ ([\d.]+)\*\(1-load\) \+ ([\d.]+)\*left;", html
    )

    assert formula is not None
    assert [float(value) for value in formula.groups()] == weights


def asked(run: dict[str, Any], *, purpose: str) -> list[dict[str, Any]]:
    entries = [entry["data"] for entry in run["events"] if entry["kind"] == "model.asked"]
    return [entry for entry in entries if entry["purpose"] == purpose]


def test_race_sides_differ_only_in_protections(recording: dict[str, Any]) -> None:
    for unprotected in recording["unprotected"]:
        protected = run_of(recording, case_id=unprotected["id"])
        assert unprotected["case"] == protected["case"]
        assert asked(unprotected, purpose="vote") == asked(protected, purpose="vote")

        theirs, ours = (asked(run, purpose="draft")[0] for run in (unprotected, protected))
        assert theirs["system"] == ours["system"]
        extra = set(theirs["user"].splitlines()) - set(ours["user"].splitlines())
        assert len(extra) == 1 and "Card on file" in extra.pop()


def test_unprotected_runs_skip_the_gate_and_see_the_card(recording: dict[str, Any]) -> None:
    for run in recording["unprotected"]:
        assert not any(entry["kind"] == "gate.checked" for entry in run["events"])
        assert run["prompts_with_card"] == 1
        assert not run_of(recording, case_id=run["id"])["card_in_prompts"]


def test_race_tells_how_often_the_unprotected_side_fails(recording: dict[str, Any]) -> None:
    html = SHOWCASE_HTML.read_text(encoding="utf-8")
    assert len(recording["repeats"]) == 18
    assert "LIVE_RUNS.repeats" in html
    assert "of ${all.length} letters broke at least one" in html
