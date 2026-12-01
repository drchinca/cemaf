"""Run the conformance vectors against the standalone verifier; exit 1 on any mismatch.

    python check_vectors.py docs/run-evidence/v0.1/vectors.json

Imports only `run_evidence_verifier`, and reports whether CEMAF was loaded along the way.
"""

from __future__ import annotations

import base64
import json
import sys
from datetime import timedelta
from pathlib import Path

from run_evidence_verifier import verify_run_evidence


def _decode(text: str | None) -> bytes | None:
    return None if text is None else base64.b64decode(text, validate=True)


def main() -> int:
    vectors = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["vectors"]
    mismatches: list[str] = []
    for vector in vectors:
        given = vector["given"]
        sources = given["sources_base64"]
        certificates = given["timestamp_certificates_pem"]
        delay = given["max_timestamp_delay_seconds"]
        report = verify_run_evidence(
            pack=base64.b64decode(vector["pack_base64"], validate=True),
            public_key=None if given["public_key_hex"] is None else bytes.fromhex(given["public_key_hex"]),
            sources=None
            if sources is None
            else {name: base64.b64decode(text) for name, text in sources.items()},
            output=_decode(given["output_base64"]),
            timestamp_certificates=None if certificates is None else certificates.encode("ascii"),
            max_timestamp_delay=None if delay is None else timedelta(seconds=delay),
        )
        findings = {finding.check.value: finding.status.value for finding in report.findings}
        if findings != vector["expected"]["findings"] or report.trusted is not vector["expected"]["trusted"]:
            mismatches.append(vector["name"])
    python = ".".join(str(part) for part in sys.version_info[:3])
    loaded = "cemaf" in sys.modules
    print(f"python {python}: {len(vectors)} vectors, {len(mismatches)} mismatches; cemaf loaded: {loaded}")
    for name in mismatches:
        print(f"  mismatch: {name}")
    return 1 if mismatches or loaded else 0


if __name__ == "__main__":
    sys.exit(main())
