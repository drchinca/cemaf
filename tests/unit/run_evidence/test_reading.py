"""SPEC-29: strict reading of a run evidence statement."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from cemaf.run_evidence import MalformedRunEvidence, SealedPack
from cemaf.run_evidence.reading import read_statement
from tests.unit.run_evidence.conftest import SOURCE_A, sample_sealed_bytes, statement_json


def _payload(statement: dict[str, Any]) -> bytes:
    return json.dumps(statement, sort_keys=True, separators=(",", ":")).encode("utf-8")


def test_a_sealed_statement_reads_back_as_its_records() -> None:
    evidence = read_statement(payload=SealedPack.from_json(data=sample_sealed_bytes()).payload)

    first = evidence.citations[0]
    assert (first.span.start, first.span.end) == (11, 19)
    assert first.source_digest == evidence.sources[0].digest
    assert evidence.sources[0].size_bytes == len(SOURCE_A)
    assert [check.check_id for check in evidence.checks] == ["g1"]
    assert (evidence.coverage.total, evidence.coverage.cited) == (2, 2)
    assert evidence.sealed_at == "2026-12-01T00:00:00Z"


@pytest.mark.parametrize(
    ("mutate", "expected_detail"),
    [
        (lambda s: s["predicate"].__setitem__("extra", 1), "unknown fields"),
        (lambda s: s["predicate"].pop("checks"), "missing fields"),
        (
            lambda s: s.__setitem__("predicateType", "https://example.org/other/v9"),
            "unsupported predicate type",
        ),
        (lambda s: s["predicate"]["sources"][0].__setitem__("size_bytes", True), "non-negative integer"),
        (lambda s: s["predicate"]["sources"].append(dict(s["predicate"]["sources"][0])), "not unique"),
        (
            lambda s: s["predicate"]["citations"][0].__setitem__("quote_digest", None),
            "both be set or both be null",
        ),
        (lambda s: s["predicate"]["citations"][0]["span"].__setitem__("end", 3), "start < end"),
        (lambda s: s["predicate"]["citations"][0]["span"].__setitem__("end", 10**30), "at most 2"),
        (lambda s: s["predicate"]["citations"][0]["span"].__setitem__("end", 29), "ends past its source"),
        (lambda s: s["predicate"]["coverage"].__setitem__("cited", 9), "greater than coverage.total"),
        (lambda s: s["predicate"]["checks"][0].__setitem__("verdict", "maybe"), "unknown kind or verdict"),
        (lambda s: s["predicate"]["checks"][0].__setitem__("detail", "x" * 513), "longer than 512"),
        (lambda s: s["predicate"]["sources"][0].__setitem__("media_type", "x" * 513), "longer than 512"),
        (lambda s: s["predicate"]["sources"][0]["digest"].__setitem__("sha256", "ABC"), "SHA-256 hex digest"),
        (
            lambda s: s["predicate"]["run"].__setitem__("sealed_at", "2026-12-01T00:00:00+00:00"),
            "ending in Z",
        ),
        (lambda s: s["predicate"]["run"].__setitem__("sealed_at", "9999-99-99T99:99:99Z"), "ending in Z"),
        (lambda s: s["predicate"]["run"].__setitem__("sealed_at", "٢٠٢٦-١٢-٠١T٠٠:٠٠:٠٠Z"), "ending in Z"),
        (lambda s: s["predicate"]["run"].__setitem__("sealed_at", "2026-12-01T00:00:00.5Z"), "ending in Z"),
        (lambda s: s["subject"].append(dict(s["subject"][0])), "exactly one entry"),
    ],
)
def test_a_statement_that_breaks_a_field_rule_is_refused(
    mutate: Callable[[dict[str, Any]], object], expected_detail: str
) -> None:
    statement = statement_json(sample_sealed_bytes())
    mutate(statement)

    with pytest.raises(MalformedRunEvidence, match=expected_detail):
        read_statement(payload=_payload(statement))


def test_a_duplicate_key_is_refused() -> None:
    payload = SealedPack.from_json(data=sample_sealed_bytes()).payload
    duplicated = payload.replace(b'"coverage":', b'"coverage":null,"coverage":', 1)

    with pytest.raises(MalformedRunEvidence, match="duplicate key"):
        read_statement(payload=duplicated)


@pytest.mark.parametrize(
    "payload",
    [b"\xff\xfe", b"[]", b'{"_type":"x"}', b'{"a":NaN}', b'{"a":1.5}', b'{"a":"\\ud800"}', b"{} trailing"],
)
def test_bytes_that_are_not_a_statement_are_refused(payload: bytes) -> None:
    with pytest.raises(MalformedRunEvidence):
        read_statement(payload=payload)


def test_unknown_fields_outside_the_predicate_are_ignored() -> None:
    statement = statement_json(sample_sealed_bytes())
    statement["futureField"] = {"anything": 1}
    statement["subject"][0]["annotations"] = {"note": "ignored"}

    assert read_statement(payload=_payload(statement)).run_id == "run-0001"
