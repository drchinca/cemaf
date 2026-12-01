"""SPEC-30: timestamps on run evidence packs, against a response captured from a real authority."""

from __future__ import annotations

import base64
import json
import os
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from cemaf.run_evidence import (
    CheckKind,
    CheckVerdict,
    Ed25519PackSigner,
    FindingName,
    FindingStatus,
    PackSignature,
    RunEvidencePack,
    SealedPack,
    VerificationReport,
    verify_run_evidence,
)
from cemaf.run_evidence.timestamp import (
    RecordedTimestampAuthority,
    Rfc3161TimestampAuthority,
    TimestampRejected,
    TimestampUnavailable,
    add_timestamp,
    read_timestamp,
)
from tests.unit.run_evidence.conftest import OUTPUT, SEALED_AT, SOURCE_A, SOURCE_B, sample_signer

_RECORDED: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "recorded_timestamp.json").read_text(encoding="utf-8")
)
RESPONSE = base64.b64decode(_RECORDED["response_base64"])
OTHER_RESPONSE = base64.b64decode(_RECORDED["other_response_base64"])
CERTIFICATES = _RECORDED["certificates_pem"].encode("ascii")
SIGNATURE = bytes.fromhex(_RECORDED["signature_hex"])
LIVE_AUTHORITY_URL = _RECORDED["authority_url"]


def _pack_the_authority_timestamped() -> SealedPack:
    """Rebuild the fixed pack whose signature the recorded timestamp covers."""
    pack = RunEvidencePack(run_id="run-0001", emitter_name="conformance", emitter_version="0.1")
    pack.add_source(source_id="doc-a", content=SOURCE_A, locator="kb://doc-a")
    pack.add_source(source_id="doc-b", content=SOURCE_B, locator="kb://doc-b")
    pack.cite(citation_id="c1", source_id="doc-a", quote=b"40 units")
    pack.cite(citation_id="c2", source_id="doc-b", quote=b"written approval")
    pack.record_check(
        check_id="g1",
        kind=CheckKind.GATE,
        verdict=CheckVerdict.PASS,
        checker_name="citation_membership",
        checker_version="1",
        subject=OUTPUT,
    )
    pack.set_coverage(unit="sentence", total=2, cited=2)
    pack.set_output(content=OUTPUT)
    sealed = pack.seal(signer=sample_signer(), sealed_at=SEALED_AT)
    assert sealed.signatures[0].signature == SIGNATURE
    return sealed


def _anchored() -> SealedPack:
    return add_timestamp(
        pack=_pack_the_authority_timestamped(), authority=RecordedTimestampAuthority(response=RESPONSE)
    )


def _anchor(report: VerificationReport) -> tuple[FindingStatus, str]:
    finding = report.finding(name=FindingName.ANCHOR)
    return finding.status, finding.detail


def test_a_timestamped_pack_is_anchored_and_names_the_time_and_authority() -> None:
    report = verify_run_evidence(
        pack=_anchored().to_json(), public_key=sample_signer().public_key, timestamp_certificates=CERTIFICATES
    )

    status, detail = _anchor(report)
    assert status is FindingStatus.VERIFIED
    assert _RECORDED["captured_time"] in detail
    assert _RECORDED["authority_subject"] in detail
    assert report.trusted


def test_without_certificates_the_timestamp_is_not_checked_and_the_pack_is_still_trusted() -> None:
    report = verify_run_evidence(pack=_anchored().to_json(), public_key=sample_signer().public_key)

    status, detail = _anchor(report)
    assert status is FindingStatus.NOT_CHECKED
    assert "1 timestamp(s) present" in detail
    assert report.trusted


def test_a_pack_without_a_timestamp_reports_that_it_carries_none() -> None:
    report = verify_run_evidence(
        pack=_pack_the_authority_timestamped().to_json(),
        public_key=sample_signer().public_key,
        timestamp_certificates=CERTIFICATES,
    )

    assert _anchor(report) == (FindingStatus.NOT_CHECKED, "the pack carries no timestamp")
    assert report.trusted


def test_a_timestamp_taken_for_another_signature_fails() -> None:
    borrowed = replace(_pack_the_authority_timestamped(), timestamps=(OTHER_RESPONSE,))

    report = verify_run_evidence(
        pack=borrowed.to_json(), public_key=sample_signer().public_key, timestamp_certificates=CERTIFICATES
    )

    status, detail = _anchor(report)
    assert status is FindingStatus.FAILED
    assert "does not cover this pack's signature" in detail
    assert not report.trusted


def test_one_bad_timestamp_among_good_ones_fails() -> None:
    both = replace(_anchored(), timestamps=(RESPONSE, OTHER_RESPONSE))

    report = verify_run_evidence(
        pack=both.to_json(), public_key=sample_signer().public_key, timestamp_certificates=CERTIFICATES
    )

    status, detail = _anchor(report)
    assert status is FindingStatus.FAILED
    assert detail.startswith("timestamp 2 ")


def test_certificates_of_another_authority_fail() -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "some other authority")])
    other_root = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(SEALED_AT - timedelta(days=1))
        .not_valid_after(SEALED_AT + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    report = verify_run_evidence(
        pack=_anchored().to_json(),
        public_key=sample_signer().public_key,
        timestamp_certificates=other_root.public_bytes(serialization.Encoding.PEM),
    )

    assert _anchor(report)[0] is FindingStatus.FAILED
    assert not report.trusted


@pytest.mark.parametrize("certificates", [b"not pem", b""])
def test_certificates_that_are_not_pem_fail(certificates: bytes) -> None:
    report = verify_run_evidence(
        pack=_anchored().to_json(), public_key=sample_signer().public_key, timestamp_certificates=certificates
    )

    assert _anchor(report)[0] is FindingStatus.FAILED


def test_a_late_timestamp_fails_only_when_a_delay_is_required() -> None:
    anchored = _anchored().to_json()
    key = sample_signer().public_key

    within_a_day = verify_run_evidence(
        pack=anchored,
        public_key=key,
        timestamp_certificates=CERTIFICATES,
        max_timestamp_delay=timedelta(days=1),
    )
    within_an_hour = verify_run_evidence(
        pack=anchored,
        public_key=key,
        timestamp_certificates=CERTIFICATES,
        max_timestamp_delay=timedelta(hours=1),
    )

    assert _anchor(within_a_day)[0] is FindingStatus.VERIFIED
    status, detail = _anchor(within_an_hour)
    assert status is FindingStatus.FAILED
    assert "more than the 3600 s allowed" in detail


def test_a_timestamp_that_predates_sealed_at_fails() -> None:
    pack = RunEvidencePack(run_id="run-0001", emitter_name="conformance", emitter_version="0.1")
    pack.set_output(content=OUTPUT)
    claimed_later = pack.seal(signer=sample_signer(), sealed_at=SEALED_AT + timedelta(days=30))
    stamped = SealedPack(
        payload_type=claimed_later.payload_type,
        payload=claimed_later.payload,
        signatures=claimed_later.signatures,
        timestamps=(RESPONSE,),
    )

    report = verify_run_evidence(
        pack=stamped.to_json(), public_key=sample_signer().public_key, timestamp_certificates=CERTIFICATES
    )

    assert _anchor(report)[0] is FindingStatus.FAILED


def test_a_timestamp_is_never_verified_when_the_signature_is_not() -> None:
    anchored = _anchored()
    forged = SealedPack(
        payload_type=anchored.payload_type,
        payload=anchored.payload + b" ",
        signatures=anchored.signatures,
        timestamps=anchored.timestamps,
    )

    report = verify_run_evidence(
        pack=forged.to_json(), public_key=sample_signer().public_key, timestamp_certificates=CERTIFICATES
    )

    assert report.finding(name=FindingName.SIGNATURE).status is FindingStatus.FAILED
    assert _anchor(report)[0] is FindingStatus.NOT_CHECKED


def test_adding_a_timestamp_changes_nothing_that_was_signed() -> None:
    sealed = _pack_the_authority_timestamped()

    anchored = add_timestamp(pack=sealed, authority=RecordedTimestampAuthority(response=RESPONSE))

    assert (anchored.payload_type, anchored.payload, anchored.signatures) == (
        sealed.payload_type,
        sealed.payload,
        sealed.signatures,
    )
    assert json.loads(sealed.to_json()).keys() == {"payload", "payloadType", "signatures"}
    reread = SealedPack.from_json(data=anchored.to_json())
    assert reread.timestamps == (RESPONSE,)
    assert reread == anchored


@pytest.mark.parametrize(
    "authority",
    [
        RecordedTimestampAuthority(failure=TimestampUnavailable("authority is down")),
        RecordedTimestampAuthority(failure=ConnectionError("reset by peer")),
        RecordedTimestampAuthority(),
        RecordedTimestampAuthority(response=OTHER_RESPONSE),
        RecordedTimestampAuthority(response=b"junk"),
    ],
    ids=["unavailable", "connection-error", "nothing-recorded", "answer-for-other-bytes", "junk-answer"],
)
def test_an_authority_that_fails_adds_nothing(authority: RecordedTimestampAuthority) -> None:
    sealed = _pack_the_authority_timestamped()

    with pytest.raises(TimestampUnavailable):
        add_timestamp(pack=sealed, authority=authority)

    assert sealed.timestamps == ()


def test_reading_a_timestamp_states_its_time_and_refuses_other_bytes() -> None:
    reading = read_timestamp(response=RESPONSE, message=SIGNATURE, certificates=CERTIFICATES)

    assert reading.time.strftime("%Y-%m-%dT%H:%M:%SZ") == _RECORDED["captured_time"]
    with pytest.raises(TimestampRejected, match="does not cover"):
        read_timestamp(response=RESPONSE, message=SIGNATURE + b"x", certificates=CERTIFICATES)
    with pytest.raises(TimestampRejected, match="not a readable RFC 3161 response"):
        read_timestamp(response=b"\x30\x03\x02\x01\x00", message=SIGNATURE, certificates=CERTIFICATES)


@pytest.mark.parametrize(
    "envelope_timestamps",
    ['"timestamps":{}', '"timestamps":[1]', '"timestamps":[{"rfc3161":"not base64!"}]'],
)
def test_a_malformed_timestamps_field_makes_the_envelope_unreadable(envelope_timestamps: str) -> None:
    sealed = _pack_the_authority_timestamped().to_json().decode("utf-8")
    spoiled = sealed[:-1] + "," + envelope_timestamps + "}"

    report = verify_run_evidence(pack=spoiled.encode("utf-8"), public_key=sample_signer().public_key)

    assert report.finding(name=FindingName.SIGNATURE).status is FindingStatus.FAILED


def test_a_timestamp_of_an_unknown_kind_is_ignored() -> None:
    sealed = _pack_the_authority_timestamped().to_json().decode("utf-8")
    future = sealed[:-1] + ',"timestamps":[{"some-future-kind":"abc"}]}'

    report = verify_run_evidence(
        pack=future.encode("utf-8"),
        public_key=sample_signer().public_key,
        timestamp_certificates=CERTIFICATES,
    )

    assert _anchor(report) == (FindingStatus.NOT_CHECKED, "the pack carries no timestamp")
    assert report.trusted


def test_an_unreachable_authority_is_reported_as_unavailable() -> None:
    authority = Rfc3161TimestampAuthority(url="http://127.0.0.1:9/timestamp", timeout_seconds=2.0)

    with pytest.raises(TimestampUnavailable, match="could not be reached"):
        authority.timestamp(message=SIGNATURE)


@pytest.mark.skipif(
    os.environ.get("CEMAF_LIVE_TIMESTAMP") != "1",
    reason="set CEMAF_LIVE_TIMESTAMP=1 to call a public authority",
)
def test_a_fresh_timestamp_from_a_public_authority_verifies() -> None:
    signer = Ed25519PackSigner.generate()
    pack = RunEvidencePack(run_id="live", emitter_name="live-test", emitter_version="1")
    pack.set_output(content=b"live")
    sealed = pack.seal(signer=signer, sealed_at=datetime.now(tz=UTC))

    anchored = add_timestamp(pack=sealed, authority=Rfc3161TimestampAuthority(url=LIVE_AUTHORITY_URL))
    report = verify_run_evidence(
        pack=anchored.to_json(),
        public_key=signer.public_key,
        timestamp_certificates=CERTIFICATES,
        max_timestamp_delay=timedelta(minutes=5),
    )

    assert _anchor(report)[0] is FindingStatus.VERIFIED
    assert isinstance(anchored.signatures[0], PackSignature)


def test_the_authority_is_named_from_a_supplied_certificate_or_else_from_signed_fields() -> None:
    blocks = [
        block + "-----END CERTIFICATE-----\n"
        for block in CERTIFICATES.decode().split("-----END CERTIFICATE-----\n")
        if block.strip()
    ]
    root_only = next(
        block.encode()
        for block in blocks
        if (cert := x509.load_pem_x509_certificate(block.encode())).subject == cert.issuer
    )

    with_leaf = read_timestamp(response=RESPONSE, message=SIGNATURE, certificates=CERTIFICATES)
    with_root_only = read_timestamp(response=RESPONSE, message=SIGNATURE, certificates=root_only)

    assert with_leaf.authority == _RECORDED["authority_subject"]
    assert with_root_only.authority.startswith("certificate ")
    assert "issued by CN=sigstore-tsa-selfsigned" in with_root_only.authority
    assert with_root_only.time == with_leaf.time


def test_a_certificate_repeated_in_the_supplied_bundle_changes_nothing() -> None:
    reading = read_timestamp(response=RESPONSE, message=SIGNATURE, certificates=CERTIFICATES + CERTIFICATES)

    assert reading.authority == _RECORDED["authority_subject"]


def test_no_single_byte_change_to_a_timestamp_crashes_the_verifier_or_changes_what_it_states() -> None:
    sealed = _pack_the_authority_timestamped()
    key = sample_signer().public_key
    genuine = _anchor(
        verify_run_evidence(pack=_anchored().to_json(), public_key=key, timestamp_certificates=CERTIFICATES)
    )[1]

    for index in range(len(RESPONSE)):
        changed = bytearray(RESPONSE)
        changed[index] ^= 0x01
        spoiled = replace(sealed, timestamps=(bytes(changed),))
        status, detail = _anchor(
            verify_run_evidence(pack=spoiled.to_json(), public_key=key, timestamp_certificates=CERTIFICATES)
        )
        assert status is FindingStatus.FAILED or detail == genuine, index


def test_more_timestamps_than_the_cap_make_the_envelope_unreadable() -> None:
    crowded = replace(_pack_the_authority_timestamped(), timestamps=(RESPONSE,) * 9)

    report = verify_run_evidence(pack=crowded.to_json(), public_key=sample_signer().public_key)

    assert report.finding(name=FindingName.SIGNATURE).status is FindingStatus.FAILED


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "http://[::1", "https://", "ftp://example.org/tsa", ""]
)
def test_an_authority_url_that_is_not_a_usable_http_address_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match="http://"):
        Rfc3161TimestampAuthority(url=url)


class _BadAuthority(BaseHTTPRequestHandler):
    """A local server that answers a timestamp request badly, in a way chosen by the path."""

    def do_POST(self) -> None:  # noqa: N802 - name fixed by BaseHTTPRequestHandler
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.path == "/short":
            self.send_response(200)
            self.send_header("Content-Length", "500")
            self.end_headers()
            self.wfile.write(b"abc")
        elif self.path == "/huge":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"\x00" * (2 * 1_048_576))
        elif self.path == "/other":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(OTHER_RESPONSE)
        else:
            self.send_response(500)
            self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - signature fixed by the base class
        return


@pytest.mark.parametrize("path", ["/short", "/huge", "/other", "/error"])
def test_a_real_http_authority_that_answers_badly_is_unavailable(path: str) -> None:
    server = HTTPServer(("127.0.0.1", 0), _BadAuthority)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        authority = Rfc3161TimestampAuthority(
            url=f"http://127.0.0.1:{server.server_address[1]}{path}", timeout_seconds=5.0
        )
        with pytest.raises(TimestampUnavailable):
            authority.timestamp(message=SIGNATURE)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
