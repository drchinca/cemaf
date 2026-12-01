"""Shared sample pack for the SPEC-29 run evidence tests: real Ed25519 key, synthetic content."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cemaf.run_evidence import (
    CheckKind,
    CheckVerdict,
    Ed25519PackSigner,
    RunEvidencePack,
    SealedPack,
)
from cemaf.run_evidence.timestamp import RecordedTimestampAuthority, add_timestamp

SOURCE_A = b"The cap is 40 units per day."
SOURCE_B = b"Requests above the cap need written approval."
OUTPUT = b"The daily cap is 40 units [c1]; more needs approval [c2]."
SEALED_AT = datetime(2026, 12, 1, tzinfo=UTC)
SEED = bytes(range(32))
SMALL_ORDER_KEYS = (
    "0100000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000",
    "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05",
    "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a",
    "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
)


def sample_signer() -> Ed25519PackSigner:
    return Ed25519PackSigner.from_seed(seed=SEED)


def sample_pack() -> RunEvidencePack:
    pack = RunEvidencePack(run_id="run-0001", emitter_name="plain-loop", emitter_version="0.1")
    pack.add_source(source_id="doc-a", content=SOURCE_A, locator="kb://doc-a")
    pack.add_source(source_id="doc-b", content=SOURCE_B, locator="kb://doc-b")
    pack.cite(citation_id="c1", source_id="doc-a", quote=b"40 units")
    pack.cite(citation_id="c2", source_id="doc-b", quote=b"written approval")
    pack.record_check(
        check_id="g1",
        kind=CheckKind.GATE,
        verdict=CheckVerdict.PASS,
        checker_name="citation_membership",
        checker_version="4.3.0",
        subject=OUTPUT,
    )
    pack.set_coverage(unit="sentence", total=2, cited=2)
    pack.set_output(content=OUTPUT)
    return pack


def sample_sealed_bytes() -> bytes:
    return sample_pack().seal(signer=sample_signer(), sealed_at=SEALED_AT).to_json()


def rebuild_with_payload(*, sealed: bytes, payload: bytes) -> bytes:
    envelope = json.loads(sealed)
    envelope["payload"] = base64.b64encode(payload).decode("ascii")
    return json.dumps(envelope).encode("utf-8")


def statement_json(sealed: bytes) -> dict[str, Any]:
    return json.loads(SealedPack.from_json(data=sealed).payload)


RECORDED_TIMESTAMP: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "recorded_timestamp.json").read_text(encoding="utf-8")
)
RESPONSE = base64.b64decode(RECORDED_TIMESTAMP["response_base64"])
OTHER_RESPONSE = base64.b64decode(RECORDED_TIMESTAMP["other_response_base64"])
CERTIFICATES = RECORDED_TIMESTAMP["certificates_pem"].encode("ascii")
SIGNATURE = bytes.fromhex(RECORDED_TIMESTAMP["signature_hex"])
LIVE_AUTHORITY_URL = RECORDED_TIMESTAMP["authority_url"]


def pack_the_authority_timestamped() -> SealedPack:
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


def anchored_pack() -> SealedPack:
    return add_timestamp(
        pack=pack_the_authority_timestamped(), authority=RecordedTimestampAuthority(response=RESPONSE)
    )
