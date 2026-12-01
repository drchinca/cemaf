"""Integration: an independent JavaScript verifier agrees with CEMAF's on the vectors and on mutated packs.

The JavaScript verifier was written from SPEC-29, not from the Python code. Both are
run for real: Node in a subprocess, Python in process. Skipped when Node is not installed.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from cemaf.run_evidence import verify_run_evidence

_REPOSITORY = Path(__file__).resolve().parents[2]
_JAVASCRIPT = _REPOSITORY / "standalone" / "run-evidence-verifier-js"
_VECTORS_DIR = _REPOSITORY / "docs" / "run-evidence" / "v0.1"
_NODE = shutil.which("node")
_SEED = 20261201
_CASES_PER_KIND = 250
_ODD_VALUES = (
    b"null", b"true", b"-1", b"1.0", b"1e3", b"9007199254740992", b"9007199254740991",
    b'""', b'"\\ud800"', b'"\\u00e9"', b"[]", b"{}", b"0", b"00", b"-0", b'"x"',
)  # fmt: skip

pytestmark = pytest.mark.skipif(_NODE is None, reason="Node is not installed")


def _vector_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "second_verifier_build_vectors", _VECTORS_DIR / "build_vectors.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _edited(*, data: bytes, rng: random.Random, inserts: bytes) -> bytes:
    edited = bytearray(data)
    for _ in range(rng.choice((1, 1, 2))):
        index = rng.randrange(len(edited))
        choice = rng.random()
        if choice < 0.5:
            edited[index] = rng.randrange(256)
        elif choice < 0.75:
            del edited[index]
        else:
            edited.insert(index, rng.choice(inserts))
    return bytes(edited)


def _mutated_packs(*, builder: ModuleType) -> list[bytes]:
    """Packs changed three ways: signed payload byte edits, envelope byte edits, and odd JSON values."""
    rng = random.Random(_SEED)  # noqa: S311 - reproducible test data, not a secret
    good = builder._good_pack()
    envelope = good.to_json()
    spots = [match.span() for match in re.finditer(rb'(?<=:)("[^"]*"|\d+|null|\{[^{}]*\})', good.payload)]
    packs: list[bytes] = []
    for _ in range(_CASES_PER_KIND):
        payload = _edited(data=good.payload, rng=rng, inserts=b'{}[]",:0123456789.eE-ntf \\u\x00\xff')
        packs.append(builder._signed(payload=payload))
        packs.append(_edited(data=envelope, rng=rng, inserts=b'{}[]",:=+/-_ \n'))
        start, end = rng.choice(spots)
        packs.append(
            builder._signed(payload=good.payload[:start] + rng.choice(_ODD_VALUES) + good.payload[end:])
        )
    return packs


def test_the_javascript_verifier_passes_every_vector_that_does_not_need_rfc3161() -> None:
    result = subprocess.run(  # noqa: S603 - fixed program, repository paths
        [str(_NODE), str(_JAVASCRIPT / "check_vectors.mjs"), str(_VECTORS_DIR / "vectors.json")],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "28 vectors checked, 6 skipped (rfc3161), 0 mismatches" in result.stdout


def test_both_verifiers_report_the_same_findings_for_hundreds_of_mutated_packs(tmp_path: Path) -> None:
    builder = _vector_builder()
    packs = _mutated_packs(builder=builder)
    cases_file = tmp_path / "cases.json"
    cases_file.write_text(
        json.dumps(
            {
                "key": builder.SIGNER.public_key.hex(),
                "sources": {
                    name: base64.b64encode(content).decode() for name, content in builder.SOURCES.items()
                },
                "output": base64.b64encode(builder.OUTPUT).decode(),
                "packs": [base64.b64encode(pack).decode() for pack in packs],
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(  # noqa: S603 - fixed program, test-controlled input
        [str(_NODE), str(_JAVASCRIPT / "compare.mjs"), str(cases_file)],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr
    from_javascript = json.loads(result.stdout)

    assert len(from_javascript) == len(packs) == 3 * _CASES_PER_KIND
    trusted = 0
    for pack, theirs in zip(packs, from_javascript, strict=True):
        report = verify_run_evidence(
            pack=pack, public_key=builder.SIGNER.public_key, sources=builder.SOURCES, output=builder.OUTPUT
        )
        ours = {finding.check.value: finding.status.value for finding in report.findings}
        assert theirs["findings"] == ours, base64.b64encode(pack).decode()
        assert theirs["trusted"] is report.trusted
        trusted += report.trusted
    assert 0 < trusted < len(packs)
