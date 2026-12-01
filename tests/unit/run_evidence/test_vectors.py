"""SPEC-29: the published conformance vectors hold for CEMAF's own verifier."""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from cemaf.run_evidence import FindingName, verify_run_evidence

_VECTORS_DIR = Path(__file__).resolve().parents[3] / "docs" / "run-evidence" / "v0.1"
_DOCUMENT = json.loads((_VECTORS_DIR / "vectors.json").read_text(encoding="utf-8"))
_VECTORS: list[dict[str, Any]] = _DOCUMENT["vectors"]


def _decode(value: str | None) -> bytes | None:
    return None if value is None else base64.b64decode(value, validate=True)


@pytest.mark.parametrize("vector", _VECTORS, ids=[vector["name"] for vector in _VECTORS])
def test_a_published_vector_gets_exactly_its_expected_findings(vector: dict[str, Any]) -> None:
    given = vector["given"]
    sources = given["sources_base64"]
    certificates = given["timestamp_certificates_pem"]
    delay = given["max_timestamp_delay_seconds"]

    report = verify_run_evidence(
        pack=base64.b64decode(vector["pack_base64"], validate=True),
        public_key=None if given["public_key_hex"] is None else bytes.fromhex(given["public_key_hex"]),
        sources=None
        if sources is None
        else {source_id: _decode(text) for source_id, text in sources.items()},
        output=_decode(given["output_base64"]),
        timestamp_certificates=None if certificates is None else certificates.encode("ascii"),
        max_timestamp_delay=None if delay is None else timedelta(seconds=delay),
    )

    findings = {finding.check.value: finding.status.value for finding in report.findings}
    assert findings == vector["expected"]["findings"]
    assert report.trusted is vector["expected"]["trusted"]


def test_the_vectors_cover_every_finding_in_every_status_it_can_take() -> None:
    seen = {(name, status) for vector in _VECTORS for name, status in vector["expected"]["findings"].items()}
    always_not_checked = {FindingName.RECORDED_CHECKS.value}

    for name in FindingName:
        if name.value in always_not_checked:
            assert {status for found, status in seen if found == name.value} == {"not_checked"}
        elif name is FindingName.STATEMENT:
            assert {status for found, status in seen if found == name.value} == {"verified", "failed"}
        else:
            assert {status for found, status in seen if found == name.value} == {
                "verified",
                "failed",
                "not_checked",
            }


def test_the_published_file_is_what_the_generator_writes() -> None:
    spec = importlib.util.spec_from_file_location(
        "run_evidence_build_vectors", _VECTORS_DIR / "build_vectors.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        assert (_VECTORS_DIR / "vectors.json").read_text(encoding="utf-8") == module.render()
    finally:
        sys.modules.pop(spec.name, None)
