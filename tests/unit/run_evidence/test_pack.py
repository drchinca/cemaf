"""SPEC-29: building and sealing a run evidence pack."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

import pytest

from cemaf.run_evidence import (
    PREDICATE_TYPE,
    CheckKind,
    CheckVerdict,
    DuplicateRecord,
    Ed25519PackSigner,
    IncompleteRunEvidence,
    MalformedRunEvidence,
    QuoteNotInSource,
    RunEvidencePack,
    SealedPack,
    UnknownSource,
    key_fingerprint,
    pre_authentication_encoding,
)
from cemaf.run_evidence.envelope import signature_problem
from tests.unit.run_evidence.conftest import (
    OUTPUT,
    SEALED_AT,
    SOURCE_A,
    sample_pack,
    sample_sealed_bytes,
    sample_signer,
    statement_json,
)


def test_the_statement_records_digests_spans_and_no_content() -> None:
    sealed = sample_sealed_bytes()
    statement = statement_json(sealed)
    predicate = statement["predicate"]

    first = predicate["citations"][0]
    assert first["span"] == {"start": 11, "end": 19}
    assert SOURCE_A[11:19] == b"40 units"
    assert first["source_digest"] == predicate["sources"][0]["digest"]
    assert first["quote_digest"] == {"sha256": hashlib.sha256(b"40 units").hexdigest()}
    assert predicate["sources"][0]["size_bytes"] == len(SOURCE_A)
    assert predicate["run"]["sealed_at"] == "2026-12-01T00:00:00Z"
    assert statement["subject"] == [
        {"name": "run-output", "digest": {"sha256": hashlib.sha256(OUTPUT).hexdigest()}}
    ]
    assert statement["predicateType"] == PREDICATE_TYPE
    payload_text = SealedPack.from_json(data=sealed).payload.decode("utf-8")
    assert "40 units" not in payload_text
    assert "daily cap" not in payload_text


def test_the_statement_is_written_as_sorted_compact_json() -> None:
    payload = SealedPack.from_json(data=sample_sealed_bytes()).payload

    assert payload == json.dumps(json.loads(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")


def test_a_sealed_pack_holds_under_its_own_key_and_no_other() -> None:
    sealed = SealedPack.from_json(data=sample_sealed_bytes())

    assert signature_problem(pack=sealed, public_key=sample_signer().public_key) is None
    assert signature_problem(pack=sealed, public_key=Ed25519PackSigner.generate().public_key) is not None
    edited = SealedPack(
        payload_type=sealed.payload_type, payload=sealed.payload + b" ", signatures=sealed.signatures
    )
    assert (
        signature_problem(pack=edited, public_key=sample_signer().public_key) == "signature does not verify"
    )


def test_a_float_anywhere_in_the_envelope_is_rejected() -> None:
    with pytest.raises(MalformedRunEvidence, match="not allowed"):
        SealedPack.from_json(data=b'{"payloadType":"x","payload":"","signatures":[],"n":1.5}')


def test_the_signed_message_is_the_dsse_pre_authentication_encoding() -> None:
    assert pre_authentication_encoding(
        payload_type="http://example.com/HelloWorld", payload=b"hello world"
    ) == (b"DSSEv1 29 http://example.com/HelloWorld 11 hello world")


def test_the_key_id_is_the_sha256_of_the_raw_public_key() -> None:
    signer = sample_signer()

    assert len(signer.public_key) == 32
    assert signer.key_id == key_fingerprint(public_key=signer.public_key)
    assert json.loads(sample_sealed_bytes())["signatures"][0]["keyid"] == signer.key_id


def test_citing_an_unknown_source_is_refused_and_records_nothing() -> None:
    pack = sample_pack()

    with pytest.raises(UnknownSource):
        pack.cite(citation_id="c3", source_id="doc-z")

    sealed = pack.seal(signer=sample_signer(), sealed_at=SEALED_AT)
    assert len(json.loads(sealed.payload)["predicate"]["citations"]) == 2


def test_a_quote_that_is_not_in_the_source_is_refused() -> None:
    pack = sample_pack()

    with pytest.raises(QuoteNotInSource):
        pack.cite(citation_id="c3", source_id="doc-a", quote=b"90 units")

    sealed = pack.seal(signer=sample_signer(), sealed_at=SEALED_AT)
    assert len(json.loads(sealed.payload)["predicate"]["citations"]) == 2


def test_a_repeated_quote_records_its_first_occurrence() -> None:
    pack = RunEvidencePack(run_id="run-0002", emitter_name="plain-loop", emitter_version="0.1")
    pack.add_source(source_id="doc-r", content=b"cap cap cap")

    record = pack.cite(citation_id="c1", source_id="doc-r", quote=b"cap")

    assert (record.span.start, record.span.end) == (0, 3)


def test_a_span_counts_bytes_not_characters() -> None:
    pack = RunEvidencePack(run_id="run-0003", emitter_name="plain-loop", emitter_version="0.1")
    content = "Límite: 40 unidades".encode()
    pack.add_source(source_id="doc-es", content=content)

    record = pack.cite(citation_id="c1", source_id="doc-es", quote=b"40 unidades")

    assert record.span.start == 9
    assert content[record.span.start : record.span.end] == b"40 unidades"


def test_a_reused_record_id_is_refused() -> None:
    pack = sample_pack()

    with pytest.raises(DuplicateRecord):
        pack.add_source(source_id="doc-a", content=b"other")
    with pytest.raises(DuplicateRecord):
        pack.cite(citation_id="c1", source_id="doc-a")
    with pytest.raises(DuplicateRecord):
        pack.record_check(
            check_id="g1",
            kind=CheckKind.GATE,
            verdict=CheckVerdict.FAIL,
            checker_name="x",
            checker_version="1",
        )


def test_sealing_without_an_output_is_refused() -> None:
    pack = RunEvidencePack(run_id="run-0004", emitter_name="plain-loop", emitter_version="0.1")

    with pytest.raises(IncompleteRunEvidence):
        pack.seal(signer=sample_signer(), sealed_at=SEALED_AT)


def test_sealing_with_a_time_that_has_no_zone_is_refused() -> None:
    with pytest.raises(ValueError, match="time zone"):
        sample_pack().seal(signer=sample_signer(), sealed_at=datetime(2026, 12, 1))  # noqa: DTZ001
