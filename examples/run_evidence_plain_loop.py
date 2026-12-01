"""
Run evidence from a plain Python loop (SPEC-29): no CEMAF orchestration needed.

A small retrieve-then-answer loop records what it was given, what it cited and
what it checked, seals that into one signed file, and then a checker who holds
only the public key verifies it. The last part edits the file and swaps a
source to show both are caught.

Usage:
    uv run python examples/run_evidence_plain_loop.py
"""

import asyncio
import json
from datetime import UTC, datetime

from cemaf.run_evidence import (
    CheckKind,
    CheckVerdict,
    Ed25519PackSigner,
    FindingName,
    FindingStatus,
    RunEvidencePack,
    SealedPack,
    verify_run_evidence,
)

KNOWLEDGE_BASE = {
    "policy-7": b"The cap is 40 units per day. Requests above the cap need written approval.",
    "memo-12": b"The cap was last reviewed in March.",
}
ANSWER = b"The daily cap is 40 units [c1]; going above it needs written approval [c2]."


def answer_with_evidence(*, signer: Ed25519PackSigner) -> bytes:
    """One run of the loop: retrieve, answer, record, seal."""
    pack = RunEvidencePack(run_id="run-0001", emitter_name="plain-loop-example", emitter_version="1")
    for source_id, content in KNOWLEDGE_BASE.items():
        pack.add_source(source_id=source_id, content=content, locator=f"kb://{source_id}")
    pack.cite(citation_id="c1", source_id="policy-7", quote=b"40 units per day")
    pack.cite(citation_id="c2", source_id="policy-7", quote=b"written approval")
    pack.record_check(
        check_id="every-citation-names-a-retrieved-source",
        kind=CheckKind.GATE,
        verdict=CheckVerdict.PASS,
        checker_name="plain-loop-example",
        checker_version="1",
        subject=ANSWER,
    )
    pack.set_coverage(unit="sentence", total=1, cited=1)
    pack.set_output(content=ANSWER)
    return pack.seal(signer=signer, sealed_at=datetime.now(tz=UTC)).to_json()


async def main() -> None:
    signer = Ed25519PackSigner.generate()
    pack_file = answer_with_evidence(signer=signer)
    public_key = signer.public_key  # the only key material the checker ever sees

    report = verify_run_evidence(pack=pack_file, public_key=public_key, sources=KNOWLEDGE_BASE, output=ANSWER)
    print("checked with the public key, the sources and the answer:")
    for finding in report.findings:
        print(f"  {finding.check.value:<17} {finding.status.value:<12} {finding.detail}")
    assert report.trusted
    assert report.finding(name=FindingName.SOURCE_BYTES).status is FindingStatus.VERIFIED
    assert b"40 units" not in SealedPack.from_json(data=pack_file).payload  # digests only, no content

    sealed = SealedPack.from_json(data=pack_file)
    statement = json.loads(sealed.payload)
    statement["predicate"]["citations"].pop()
    edited = SealedPack(
        payload_type=sealed.payload_type,
        payload=json.dumps(statement, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        signatures=sealed.signatures,
    )
    edited_report = verify_run_evidence(pack=edited.to_json(), public_key=public_key)
    edited_signature = edited_report.finding(name=FindingName.SIGNATURE).status.value
    print(f"a citation removed after signing → signature {edited_signature}")
    assert not edited_report.trusted

    swapped = {**KNOWLEDGE_BASE, "policy-7": b"The cap is 90 units per day."}
    swapped_report = verify_run_evidence(pack=pack_file, public_key=public_key, sources=swapped)
    swapped_sources = swapped_report.finding(name=FindingName.SOURCE_BYTES).status.value
    print(f"a source swapped after the run   → source_bytes {swapped_sources}")
    assert swapped_report.failed


if __name__ == "__main__":
    asyncio.run(main())
