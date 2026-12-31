"""Replaying the showcase's recorded answers through the engine changes nothing (SPEC-32)."""

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "docs/architecture/scripts/record_refund_runs.py"


@pytest.fixture(scope="module")
def recorder() -> ModuleType:
    """Import record_refund_runs.py from the docs directory."""
    spec = importlib.util.spec_from_file_location(name="record_refund_runs", location=SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def recording(recorder: ModuleType) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(recorder.RECORDING.read_text(encoding="utf-8"))
    return loaded


def run_of(recording: dict[str, Any], *, case_id: str) -> dict[str, Any]:
    return next(run for run in recording["runs"] if run["id"] == case_id)


def test_page_holds_the_recording(recorder: ModuleType, recording: dict[str, Any]) -> None:
    assert recorder.read_inlined() == recording


async def test_replaying_the_recorded_answers_changes_nothing(
    recorder: ModuleType, recording: dict[str, Any]
) -> None:
    assert await recorder.find_drift(recording=recording) == []


async def test_replay_names_the_run_that_drifted(recorder: ModuleType, recording: dict[str, Any]) -> None:
    changed = copy.deepcopy(recording)
    run_of(changed, case_id="fixed")["events"].pop()
    assert await recorder.find_drift(recording=changed) == ["Maya's run: entries differs"]


async def test_replay_names_the_unprotected_run_that_drifted(
    recorder: ModuleType, recording: dict[str, Any]
) -> None:
    changed = copy.deepcopy(recording)
    changed["unprotected"][0]["events"].pop()
    assert await recorder.find_drift(recording=changed) == ["Maya's unprotected run: entries differs"]
