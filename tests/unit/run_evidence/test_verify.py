"""SPEC-29: offline verification and tamper detection with real Ed25519 keys."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from cemaf.run_evidence import (
    PAYLOAD_TYPE,
    Ed25519PackSigner,
    FindingName,
    FindingStatus,
    PackSignature,
    RunEvidencePack,
    SealedPack,
    VerificationReport,
    key_fingerprint,
    pre_authentication_encoding,
    verify_run_evidence,
)
from tests.unit.run_evidence.conftest import (
    OUTPUT,
    SEALED_AT,
    SMALL_ORDER_KEYS,
    SOURCE_A,
    SOURCE_B,
    rebuild_with_payload,
    sample_pack,
    sample_sealed_bytes,
    sample_signer,
    statement_json,
)


def finding_status(report: VerificationReport, name: FindingName) -> FindingStatus:
    return report.finding(name=name).status


def test_a_sealed_pack_verifies_with_only_the_public_key() -> None:
    report = verify_run_evidence(pack=sample_sealed_bytes(), public_key=sample_signer().public_key)

    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.VERIFIED
    assert finding_status(report, FindingName.STATEMENT) is FindingStatus.VERIFIED
    assert finding_status(report, FindingName.CITATION_BINDING) is FindingStatus.VERIFIED
    assert finding_status(report, FindingName.SOURCE_BYTES) is FindingStatus.NOT_CHECKED
    assert finding_status(report, FindingName.OUTPUT) is FindingStatus.NOT_CHECKED
    assert finding_status(report, FindingName.RECORDED_CHECKS) is FindingStatus.NOT_CHECKED
    assert finding_status(report, FindingName.ANCHOR) is FindingStatus.NOT_CHECKED
    assert report.trusted
    assert not report.failed


def test_supplying_the_source_bytes_and_the_output_verifies_them() -> None:
    report = verify_run_evidence(
        pack=sample_sealed_bytes(),
        public_key=sample_signer().public_key,
        sources={"doc-a": SOURCE_A, "doc-b": SOURCE_B},
        output=OUTPUT,
    )

    assert finding_status(report, FindingName.SOURCE_BYTES) is FindingStatus.VERIFIED
    assert finding_status(report, FindingName.OUTPUT) is FindingStatus.VERIFIED
    assert report.trusted


def test_no_single_byte_change_to_the_payload_survives() -> None:
    sealed = SealedPack.from_json(data=sample_sealed_bytes())
    public_key = sample_signer().public_key

    for index in range(len(sealed.payload)):
        changed = bytearray(sealed.payload)
        changed[index] ^= 0x01
        tampered = SealedPack(
            payload_type=sealed.payload_type, payload=bytes(changed), signatures=sealed.signatures
        ).to_json()
        report = verify_run_evidence(
            pack=tampered,
            public_key=public_key,
            sources={"doc-a": SOURCE_A, "doc-b": SOURCE_B},
            output=OUTPUT,
        )
        assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED, index
        assert finding_status(report, FindingName.CITATION_BINDING) is not FindingStatus.VERIFIED, index
        assert finding_status(report, FindingName.SOURCE_BYTES) is not FindingStatus.VERIFIED, index
        assert finding_status(report, FindingName.OUTPUT) is not FindingStatus.VERIFIED, index
        assert not report.trusted, index


def test_no_single_byte_change_to_the_signature_survives() -> None:
    sealed = SealedPack.from_json(data=sample_sealed_bytes())
    original = sealed.signatures[0]

    for index in range(len(original.signature)):
        changed = bytearray(original.signature)
        changed[index] ^= 0x01
        forged = PackSignature(key_id=original.key_id, signature=bytes(changed))
        tampered = SealedPack(payload_type=sealed.payload_type, payload=sealed.payload, signatures=(forged,))
        report = verify_run_evidence(pack=tampered.to_json(), public_key=sample_signer().public_key)
        assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED, index


def test_a_removed_citation_fails() -> None:
    sealed = sample_sealed_bytes()
    statement = statement_json(sealed)
    statement["predicate"]["citations"].pop()
    payload = json.dumps(statement, sort_keys=True, separators=(",", ":")).encode("utf-8")

    report = verify_run_evidence(
        pack=rebuild_with_payload(sealed=sealed, payload=payload), public_key=sample_signer().public_key
    )

    assert finding_status(report, FindingName.STATEMENT) is FindingStatus.VERIFIED
    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED
    assert finding_status(report, FindingName.CITATION_BINDING) is FindingStatus.NOT_CHECKED
    assert not report.trusted


def test_the_wrong_key_fails() -> None:
    report = verify_run_evidence(
        pack=sample_sealed_bytes(), public_key=Ed25519PackSigner.generate().public_key
    )

    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED
    assert "fingerprint" in report.finding(name=FindingName.SIGNATURE).detail


def test_a_pack_resigned_by_another_key_fails_under_the_original_key() -> None:
    resigned = sample_pack().seal(signer=Ed25519PackSigner.generate(), sealed_at=SEALED_AT).to_json()

    report = verify_run_evidence(pack=resigned, public_key=sample_signer().public_key)

    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED


def test_swapped_source_bytes_fail_even_when_another_source_is_missing() -> None:
    report = verify_run_evidence(
        pack=sample_sealed_bytes(),
        public_key=sample_signer().public_key,
        sources={"doc-a": b"The cap is 90 units per day."},
    )

    assert finding_status(report, FindingName.SOURCE_BYTES) is FindingStatus.FAILED
    assert report.failed
    assert not report.trusted


def test_a_missing_source_is_not_checked_rather_than_verified() -> None:
    report = verify_run_evidence(
        pack=sample_sealed_bytes(), public_key=sample_signer().public_key, sources={"doc-a": SOURCE_A}
    )

    finding = report.finding(name=FindingName.SOURCE_BYTES)
    assert finding.status is FindingStatus.NOT_CHECKED
    assert "1 of 2" in finding.detail


def test_a_wrong_output_fails() -> None:
    report = verify_run_evidence(
        pack=sample_sealed_bytes(), public_key=sample_signer().public_key, output=b"something else"
    )

    assert finding_status(report, FindingName.OUTPUT) is FindingStatus.FAILED


def test_nothing_is_verified_without_a_public_key() -> None:
    report = verify_run_evidence(
        pack=sample_sealed_bytes(), sources={"doc-a": SOURCE_A, "doc-b": SOURCE_B}, output=OUTPUT
    )

    for name in (
        FindingName.SIGNATURE,
        FindingName.CITATION_BINDING,
        FindingName.SOURCE_BYTES,
        FindingName.OUTPUT,
    ):
        assert finding_status(report, name) is FindingStatus.NOT_CHECKED
    assert not report.trusted
    assert not report.failed


def test_a_second_signature_fails() -> None:
    envelope = json.loads(sample_sealed_bytes())
    envelope["signatures"].append(dict(envelope["signatures"][0]))

    report = verify_run_evidence(
        pack=json.dumps(envelope).encode("utf-8"), public_key=sample_signer().public_key
    )

    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED


def test_a_duplicate_key_in_the_payload_fails_the_statement() -> None:
    sealed = sample_sealed_bytes()
    payload = SealedPack.from_json(data=sealed).payload
    duplicated = payload.replace(b'"coverage":', b'"coverage":null,"coverage":', 1)

    report = verify_run_evidence(
        pack=rebuild_with_payload(sealed=sealed, payload=duplicated), public_key=sample_signer().public_key
    )

    assert finding_status(report, FindingName.STATEMENT) is FindingStatus.FAILED
    assert "duplicate key" in report.finding(name=FindingName.STATEMENT).detail


def test_a_citation_whose_digest_differs_from_its_source_fails_binding() -> None:
    signer = sample_signer()
    statement = statement_json(sample_sealed_bytes())
    statement["predicate"]["citations"][0]["source_digest"] = {"sha256": "0" * 64}
    payload = json.dumps(statement, sort_keys=True, separators=(",", ":")).encode("utf-8")
    message = pre_authentication_encoding(payload_type=PAYLOAD_TYPE, payload=payload)
    resealed = SealedPack(
        payload_type=PAYLOAD_TYPE,
        payload=payload,
        signatures=(PackSignature(key_id=signer.key_id, signature=signer.sign(message=message)),),
    )

    report = verify_run_evidence(pack=resealed.to_json(), public_key=signer.public_key)

    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.VERIFIED
    assert finding_status(report, FindingName.CITATION_BINDING) is FindingStatus.FAILED
    assert not report.trusted


def test_bytes_that_are_not_an_envelope_fail_without_raising() -> None:
    report = verify_run_evidence(pack=b"\xff\xfe not json", public_key=sample_signer().public_key)

    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED
    assert finding_status(report, FindingName.STATEMENT) is FindingStatus.FAILED
    assert not report.trusted


def test_two_sources_with_identical_bytes_are_each_checked_under_their_own_id() -> None:
    pack = RunEvidencePack(run_id="run-0005", emitter_name="plain-loop", emitter_version="0.1")
    pack.add_source(source_id="copy-1", content=SOURCE_A)
    pack.add_source(source_id="copy-2", content=SOURCE_A)
    pack.set_output(content=OUTPUT)
    sealed = pack.seal(signer=sample_signer(), sealed_at=SEALED_AT).to_json()

    report = verify_run_evidence(
        pack=sealed, public_key=sample_signer().public_key, sources={"copy-1": SOURCE_A}
    )

    assert finding_status(report, FindingName.SOURCE_BYTES) is FindingStatus.NOT_CHECKED
    assert finding_status(report, FindingName.CITATION_BINDING) is FindingStatus.NOT_CHECKED


def test_the_report_summary_names_the_format_version_and_every_finding() -> None:
    summary = verify_run_evidence(pack=sample_sealed_bytes(), public_key=sample_signer().public_key).to_dict()

    assert summary["format_version"] == "0.1"
    assert summary["trusted"] is True
    assert [finding["check"] for finding in summary["findings"]] == [name.value for name in FindingName]


def test_the_verifier_modules_import_only_the_standard_library_and_cryptography() -> None:
    package = Path(__file__).resolve().parents[3] / "src" / "cemaf" / "run_evidence"
    allowed_siblings = {
        "cemaf.run_evidence.format",
        "cemaf.run_evidence.reading",
        "cemaf.run_evidence.envelope",
    }
    lazy_optional = {"verify.py": {"cemaf.run_evidence.timestamp"}}

    for name in ("format.py", "reading.py", "envelope.py", "verify.py"):
        tree = ast.parse((package / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                root = module.split(".")[0]
                assert (
                    root in sys.stdlib_module_names
                    or root == "cryptography"
                    or module in allowed_siblings
                    or module in lazy_optional.get(name, set())
                ), f"{name} imports {module}"


def test_a_forged_pack_does_not_verify_under_the_identity_point_key() -> None:
    identity_key = bytes.fromhex(SMALL_ORDER_KEYS[0])
    statement = statement_json(sample_sealed_bytes())
    statement["predicate"]["run"]["run_id"] = "forged"
    payload = json.dumps(statement, sort_keys=True, separators=(",", ":")).encode("utf-8")
    forged = SealedPack(
        payload_type=PAYLOAD_TYPE,
        payload=payload,
        signatures=(
            PackSignature(
                key_id=key_fingerprint(public_key=identity_key), signature=identity_key + bytes(32)
            ),
        ),
    )

    report = verify_run_evidence(pack=forged.to_json(), public_key=identity_key, output=OUTPUT)

    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED
    assert "small-order" in report.finding(name=FindingName.SIGNATURE).detail
    assert finding_status(report, FindingName.OUTPUT) is FindingStatus.NOT_CHECKED
    assert not report.trusted


def test_a_lone_surrogate_in_the_envelope_fails_without_raising() -> None:
    envelope = json.loads(sample_sealed_bytes())
    envelope["payloadType"] = "\ud800"

    report = verify_run_evidence(
        pack=json.dumps(envelope).encode("ascii"), public_key=sample_signer().public_key
    )

    assert finding_status(report, FindingName.SIGNATURE) is FindingStatus.FAILED
    assert finding_status(report, FindingName.STATEMENT) is FindingStatus.FAILED
    json.dumps(report.to_dict(), ensure_ascii=False).encode("utf-8")


def test_bytes_supplied_for_a_source_the_pack_does_not_record_fail() -> None:
    report = verify_run_evidence(
        pack=sample_sealed_bytes(),
        public_key=sample_signer().public_key,
        sources={"doc-a": SOURCE_A, "doc-b": SOURCE_B, "doc-typo": SOURCE_A},
    )

    finding = report.finding(name=FindingName.SOURCE_BYTES)
    assert finding.status is FindingStatus.FAILED
    assert "not recorded" in finding.detail
