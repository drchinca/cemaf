"""Build the run evidence v0.1 conformance vectors (SPEC-29).

Each vector is a pack, the inputs a verifier is given, and the findings every
conforming verifier must report. The expectations are written by hand below;
they are not computed from CEMAF's verifier, so the vectors can catch it too.

    uv run python docs/run-evidence/v0.1/build_vectors.py           # rewrite vectors.json
    uv run python docs/run-evidence/v0.1/build_vectors.py --check   # fail when it is stale
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cemaf.run_evidence import (
    FORMAT_VERSION,
    PAYLOAD_TYPE,
    CheckKind,
    CheckVerdict,
    Ed25519PackSigner,
    PackSignature,
    RunEvidencePack,
    SealedPack,
    pre_authentication_encoding,
)

VECTORS_FILE = Path(__file__).resolve().parent / "vectors.json"
RECORDED_TIMESTAMP_FILE = (
    Path(__file__).resolve().parents[3]
    / "tests"
    / "unit"
    / "run_evidence"
    / "fixtures"
    / "recorded_timestamp.json"
)
RECORDED_TIMESTAMP = json.loads(RECORDED_TIMESTAMP_FILE.read_text(encoding="utf-8"))
TIMESTAMP = base64.b64decode(RECORDED_TIMESTAMP["response_base64"])
OTHER_TIMESTAMP = base64.b64decode(RECORDED_TIMESTAMP["other_response_base64"])
AUTHORITY_CERTIFICATES: str = RECORDED_TIMESTAMP["certificates_pem"]
ONE_DAY_SECONDS = 86_400
ONE_HOUR_SECONDS = 3_600
RFC3161_SUPPORT = "rfc3161"

SOURCES = {
    "doc-a": b"The cap is 40 units per day.",
    "doc-b": b"Requests above the cap need written approval.",
}
OUTPUT = b"The daily cap is 40 units [c1]; more needs approval [c2]."
SEALED_AT = datetime(2026, 12, 1, tzinfo=UTC)
SIGNER = Ed25519PackSigner.from_seed(seed=bytes(range(32)))
OTHER_SIGNER = Ed25519PackSigner.from_seed(seed=bytes(range(32, 64)))
IDENTITY_POINT_KEY = bytes.fromhex("01" + "00" * 31)

VERIFIED, FAILED, NOT_CHECKED = "verified", "failed", "not_checked"
ALL_VERIFIED = {
    "signature": VERIFIED,
    "statement": VERIFIED,
    "citation_binding": VERIFIED,
    "source_bytes": VERIFIED,
    "output": VERIFIED,
    "recorded_checks": NOT_CHECKED,
    "anchor": NOT_CHECKED,
}
CONTENT_NOT_CHECKED = {"citation_binding": NOT_CHECKED, "source_bytes": NOT_CHECKED, "output": NOT_CHECKED}
BAD_SIGNATURE = {"signature": FAILED, **CONTENT_NOT_CHECKED}
BAD_STATEMENT = {"statement": FAILED, **CONTENT_NOT_CHECKED}
UNREADABLE = {"signature": FAILED, "statement": FAILED, **CONTENT_NOT_CHECKED}


@dataclass(frozen=True)
class Vector:
    """One conformance case: a pack, what the verifier is given, and what it must report."""

    name: str
    description: str
    pack: bytes
    findings: dict[str, str]
    public_key: bytes | None = SIGNER.public_key
    sources: dict[str, bytes] | None = None
    output: bytes | None = None
    timestamp_certificates: str | None = None
    max_timestamp_delay_seconds: int | None = None

    @property
    def trusted(self) -> bool:
        return self.findings["signature"] == VERIFIED and FAILED not in self.findings.values()

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "requires": [RFC3161_SUPPORT] if self.timestamp_certificates is not None else [],
            "pack_base64": _b64(self.pack),
            "given": {
                "public_key_hex": None if self.public_key is None else self.public_key.hex(),
                "sources_base64": None
                if self.sources is None
                else {source_id: _b64(content) for source_id, content in self.sources.items()},
                "output_base64": None if self.output is None else _b64(self.output),
                "timestamp_certificates_pem": self.timestamp_certificates,
                "max_timestamp_delay_seconds": self.max_timestamp_delay_seconds,
            },
            "expected": {"trusted": self.trusted, "findings": self.findings},
        }


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _good_pack() -> SealedPack:
    pack = RunEvidencePack(run_id="run-0001", emitter_name="conformance", emitter_version=FORMAT_VERSION)
    pack.add_source(source_id="doc-a", content=SOURCES["doc-a"], locator="kb://doc-a")
    pack.add_source(source_id="doc-b", content=SOURCES["doc-b"], locator="kb://doc-b")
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
    return pack.seal(signer=SIGNER, sealed_at=SEALED_AT)


def _timestamped(*, pack: SealedPack, timestamp: bytes = TIMESTAMP) -> bytes:
    """A pack carrying a timestamp recorded from a real authority."""
    return SealedPack(
        payload_type=pack.payload_type,
        payload=pack.payload,
        signatures=pack.signatures,
        timestamps=(timestamp,),
    ).to_json()


def _signed(*, payload: bytes, signer: Ed25519PackSigner = SIGNER) -> bytes:
    """Sign arbitrary payload bytes with the test key, bypassing the builder's own checks."""
    message = pre_authentication_encoding(payload_type=PAYLOAD_TYPE, payload=payload)
    signature = PackSignature(key_id=signer.key_id, signature=signer.sign(message=message))
    return SealedPack(payload_type=PAYLOAD_TYPE, payload=payload, signatures=(signature,)).to_json()


def _statement_bytes(statement: dict[str, Any]) -> bytes:
    return json.dumps(statement, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _changed(mutate: Callable[[dict[str, Any]], object]) -> bytes:
    """The good statement with one change, as payload bytes."""
    statement = json.loads(_good_pack().payload)
    mutate(statement)
    return _statement_bytes(statement)


def _envelope(mutate: Callable[[dict[str, Any]], object]) -> bytes:
    """The good envelope with one change, without re-signing."""
    envelope = json.loads(_good_pack().to_json())
    mutate(envelope)
    return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _with_payload(payload: bytes) -> bytes:
    good = _good_pack()
    return SealedPack(payload_type=good.payload_type, payload=payload, signatures=good.signatures).to_json()


def _spoil_base64(envelope: dict[str, Any]) -> None:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    signature = envelope["signatures"][0]["sig"]
    flipped = alphabet[alphabet.index(signature[-3]) ^ 1]
    envelope["signatures"][0]["sig"] = signature[:-3] + flipped + "=="


def _url_safe_without_keyid() -> bytes:
    good = _good_pack()
    envelope = {
        "payloadType": good.payload_type,
        "payload": base64.urlsafe_b64encode(good.payload).decode("ascii"),
        "signatures": [{"sig": base64.urlsafe_b64encode(good.signatures[0].signature).decode("ascii")}],
    }
    return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _forged_under_identity_point() -> bytes:
    forged = PackSignature(key_id="", signature=IDENTITY_POINT_KEY + bytes(32))
    return SealedPack(payload_type=PAYLOAD_TYPE, payload=_good_pack().payload, signatures=(forged,)).to_json()


def build_vectors() -> list[Vector]:
    """Every conformance case, in a fixed order."""
    good = _good_pack().to_json()
    everything = {"sources": SOURCES, "output": OUTPUT}
    predicate = "predicate"
    return [
        Vector(
            "valid-all-inputs",
            "A sealed pack checked with the key, every source and the output.",
            good,
            ALL_VERIFIED,
            **everything,
        ),
        Vector(
            "valid-key-only",
            "The same pack checked with only the public key: absent inputs are not_checked, never a pass.",
            good,
            {**ALL_VERIFIED, "source_bytes": NOT_CHECKED, "output": NOT_CHECKED},
        ),
        Vector(
            "valid-one-source-missing",
            "Bytes for one of two sources are supplied: source_bytes is not_checked.",
            good,
            {**ALL_VERIFIED, "source_bytes": NOT_CHECKED},
            sources={"doc-a": SOURCES["doc-a"]},
            output=OUTPUT,
        ),
        Vector(
            "no-public-key",
            "No key is supplied: nothing about the content may be reported as verified.",
            good,
            {**ALL_VERIFIED, "signature": NOT_CHECKED, **CONTENT_NOT_CHECKED},
            public_key=None,
            **everything,
        ),
        Vector(
            "url-safe-base64-without-keyid",
            "DSSE allows the URL-safe alphabet and an absent keyid; the pack still verifies.",
            _url_safe_without_keyid(),
            ALL_VERIFIED,
            **everything,
        ),
        Vector(
            "unknown-field-outside-predicate",
            "An unknown top-level statement field, signed: readers ignore it.",
            _signed(payload=_changed(lambda s: s.__setitem__("futureField", {"n": 1}))),
            ALL_VERIFIED,
            **everything,
        ),
        Vector(
            "payload-edited",
            "A recorded verdict is changed after signing.",
            _with_payload(_changed(lambda s: s[predicate]["checks"][0].__setitem__("verdict", "fail"))),
            {**ALL_VERIFIED, **BAD_SIGNATURE},
            **everything,
        ),
        Vector(
            "citation-removed",
            "A citation is removed after signing.",
            _with_payload(_changed(lambda s: s[predicate]["citations"].pop())),
            {**ALL_VERIFIED, **BAD_SIGNATURE},
            **everything,
        ),
        Vector(
            "wrong-public-key",
            "The pack is checked with a key that did not sign it.",
            good,
            {**ALL_VERIFIED, **BAD_SIGNATURE},
            public_key=OTHER_SIGNER.public_key,
            **everything,
        ),
        Vector(
            "resigned-by-another-key",
            "The same content signed by a different key, checked with the original key.",
            _signed(payload=_good_pack().payload, signer=OTHER_SIGNER),
            {**ALL_VERIFIED, **BAD_SIGNATURE},
            **everything,
        ),
        Vector(
            "keyid-names-another-key",
            "The signature is valid but its keyid is not the fingerprint of the supplied key.",
            _envelope(lambda e: e["signatures"][0].__setitem__("keyid", "0" * 64)),
            {**ALL_VERIFIED, **BAD_SIGNATURE},
            **everything,
        ),
        Vector(
            "second-signature",
            "The envelope carries two signatures; v0.1 allows exactly one.",
            _envelope(lambda e: e["signatures"].append(dict(e["signatures"][0]))),
            {**ALL_VERIFIED, **BAD_SIGNATURE},
            **everything,
        ),
        Vector(
            "small-order-public-key",
            "A never-made signature offered under the identity point as the public key.",
            _forged_under_identity_point(),
            {**ALL_VERIFIED, **BAD_SIGNATURE},
            public_key=IDENTITY_POINT_KEY,
            **everything,
        ),
        Vector(
            "base64-stray-trailing-bits",
            "The signature's base64 has non-zero trailing bits; it decodes to the same bytes but is refused.",
            _envelope(_spoil_base64),
            {**ALL_VERIFIED, **UNREADABLE},
            **everything,
        ),
        Vector(
            "not-json",
            "The file is not JSON.",
            b"\xff\xfe not a pack",
            {**ALL_VERIFIED, **UNREADABLE},
            **everything,
        ),
        Vector(
            "duplicate-key-signed",
            "A correctly signed payload that repeats an object key.",
            _signed(payload=_good_pack().payload.replace(b'"coverage":', b'"coverage":null,"coverage":', 1)),
            {**ALL_VERIFIED, **BAD_STATEMENT},
            **everything,
        ),
        Vector(
            "float-signed",
            "A correctly signed payload holding a float.",
            _signed(payload=_good_pack().payload.replace(b'"size_bytes":28', b'"size_bytes":28.0', 1)),
            {**ALL_VERIFIED, **BAD_STATEMENT},
            **everything,
        ),
        Vector(
            "unknown-predicate-field-signed",
            "A correctly signed statement with an unknown field inside the predicate.",
            _signed(payload=_changed(lambda s: s[predicate].__setitem__("extra", 1))),
            {**ALL_VERIFIED, **BAD_STATEMENT},
            **everything,
        ),
        Vector(
            "unsupported-predicate-type-signed",
            "A correctly signed statement of a predicate type this version does not know.",
            _signed(
                payload=_changed(lambda s: s.__setitem__("predicateType", "https://example.org/other/v9"))
            ),
            {**ALL_VERIFIED, **BAD_STATEMENT},
            **everything,
        ),
        Vector(
            "span-past-source-signed",
            "A correctly signed citation whose span ends past its source.",
            _signed(payload=_changed(lambda s: s[predicate]["citations"][0]["span"].__setitem__("end", 29))),
            {**ALL_VERIFIED, **BAD_STATEMENT},
            **everything,
        ),
        Vector(
            "repeated-source-id-signed",
            "A correctly signed statement that records the same source id twice.",
            _signed(
                payload=_changed(lambda s: s[predicate]["sources"].append(dict(s[predicate]["sources"][0])))
            ),
            {**ALL_VERIFIED, **BAD_STATEMENT},
            **everything,
        ),
        Vector(
            "sealed-at-not-a-real-second-signed",
            "A correctly signed statement whose sealed_at is not a real UTC second.",
            _signed(
                payload=_changed(
                    lambda s: s[predicate]["run"].__setitem__("sealed_at", "9999-99-99T99:99:99Z")
                )
            ),
            {**ALL_VERIFIED, **BAD_STATEMENT},
            **everything,
        ),
        Vector(
            "citation-digest-differs-signed",
            "A correctly signed citation whose source digest is not its source's digest.",
            _signed(
                payload=_changed(
                    lambda s: s[predicate]["citations"][0].__setitem__("source_digest", {"sha256": "0" * 64})
                )
            ),
            {**ALL_VERIFIED, "citation_binding": FAILED},
            **everything,
        ),
        Vector(
            "citation-to-unrecorded-source-signed",
            "A correctly signed citation that names a source the pack does not record.",
            _signed(
                payload=_changed(lambda s: s[predicate]["citations"][0].__setitem__("source_id", "doc-z"))
            ),
            {**ALL_VERIFIED, "citation_binding": FAILED},
            **everything,
        ),
        Vector(
            "source-bytes-swapped",
            "The checker is handed different bytes for a recorded source.",
            good,
            {**ALL_VERIFIED, "source_bytes": FAILED},
            sources={**SOURCES, "doc-a": b"The cap is 90 units per day."},
            output=OUTPUT,
        ),
        Vector(
            "source-id-not-recorded",
            "Bytes are supplied under a source id the pack does not record.",
            good,
            {**ALL_VERIFIED, "source_bytes": FAILED},
            sources={**SOURCES, "doc-typo": SOURCES["doc-a"]},
            output=OUTPUT,
        ),
        Vector(
            "output-swapped",
            "The checker is handed a different output.",
            good,
            {**ALL_VERIFIED, "output": FAILED},
            sources=SOURCES,
            output=b"The daily cap is 90 units.",
        ),
        Vector(
            "timestamped",
            "A pack with a timestamp from a real authority, checked with that authority's certificates.",
            _timestamped(pack=_good_pack()),
            {**ALL_VERIFIED, "anchor": VERIFIED},
            timestamp_certificates=AUTHORITY_CERTIFICATES,
            **everything,
        ),
        Vector(
            "timestamped-within-a-day",
            "The same pack with a limit of one day between sealing and the timestamp.",
            _timestamped(pack=_good_pack()),
            {**ALL_VERIFIED, "anchor": VERIFIED},
            timestamp_certificates=AUTHORITY_CERTIFICATES,
            max_timestamp_delay_seconds=ONE_DAY_SECONDS,
            **everything,
        ),
        Vector(
            "timestamped-later-than-allowed",
            "The same pack with a limit of one hour; the timestamp is about twenty hours after sealing.",
            _timestamped(pack=_good_pack()),
            {**ALL_VERIFIED, "anchor": FAILED},
            timestamp_certificates=AUTHORITY_CERTIFICATES,
            max_timestamp_delay_seconds=ONE_HOUR_SECONDS,
            **everything,
        ),
        Vector(
            "timestamped-no-certificates",
            "A timestamped pack checked without authority certificates: the timestamp is not_checked.",
            _timestamped(pack=_good_pack()),
            ALL_VERIFIED,
            **everything,
        ),
        Vector(
            "timestamp-of-another-signature",
            "A pack carrying a real timestamp that was taken for a different signature.",
            _timestamped(pack=_good_pack(), timestamp=OTHER_TIMESTAMP),
            {**ALL_VERIFIED, "anchor": FAILED},
            timestamp_certificates=AUTHORITY_CERTIFICATES,
            **everything,
        ),
        Vector(
            "timestamp-is-not-a-timestamp",
            "The timestamps field holds bytes that are not an RFC 3161 response.",
            _timestamped(pack=_good_pack(), timestamp=b"not a timestamp"),
            {**ALL_VERIFIED, "anchor": FAILED},
            timestamp_certificates=AUTHORITY_CERTIFICATES,
            **everything,
        ),
        Vector(
            "timestamped-then-edited",
            "A timestamped pack whose payload was changed: a timestamp never rescues a bad signature.",
            SealedPack(
                payload_type=PAYLOAD_TYPE,
                payload=_changed(lambda s: s[predicate]["checks"][0].__setitem__("verdict", "fail")),
                signatures=_good_pack().signatures,
                timestamps=(TIMESTAMP,),
            ).to_json(),
            {**ALL_VERIFIED, **BAD_SIGNATURE, "anchor": NOT_CHECKED},
            timestamp_certificates=AUTHORITY_CERTIFICATES,
            **everything,
        ),
    ]


def render() -> str:
    """The vectors file as text: a small header, then one vector per line."""
    header = {
        "format_version": FORMAT_VERSION,
        "description": (
            "Conformance vectors for run evidence v0.1. Give a verifier pack_base64 and the inputs under "
            "'given' (null means: do not supply it); it conforms when 'trusted' and every finding match."
        ),
    }
    lines = [json.dumps(vector.to_json(), sort_keys=True) for vector in build_vectors()]
    opening = json.dumps(header, sort_keys=True)[:-1]
    return opening + ', "vectors": [\n' + ",\n".join(lines) + "\n]}\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="Fail when vectors.json is stale")
    arguments = parser.parse_args()
    text = render()
    if arguments.check:
        if not VECTORS_FILE.is_file() or VECTORS_FILE.read_text(encoding="utf-8") != text:
            print("vectors.json is stale — rerun: python docs/run-evidence/v0.1/build_vectors.py")
            return 1
        print("vectors.json matches the generator")
        return 0
    VECTORS_FILE.write_text(text, encoding="utf-8")
    print(f"wrote {len(build_vectors())} vectors → {VECTORS_FILE.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
