# run-evidence-verifier

Check a run evidence pack offline with only a public key.

A run evidence pack is one signed file per AI agent run. It records the digest
of every source the run was given, the byte span each citation points to, and
the checks the emitter recorded. This package verifies such a pack. It does not
build packs, and it needs nothing from the system that made them.

It shows what happened and what was checked. It does not show that the output
is correct.

## Install

```bash
pip install run-evidence-verifier              # Python 3.11+, depends only on cryptography
pip install 'run-evidence-verifier[timestamp]' # adds RFC 3161 timestamp checks
```

## Check a pack

```bash
run-evidence verify run.evidence.json --public-key signer.pub \
  --source policy-7=policy-7.txt --output answer.txt
```

```text
signature         verified     signed by the supplied public key
statement         verified     well-formed v0.1 statement for run 'run-0001'
citation_binding  verified     1 citation(s) bound to a recorded source
source_bytes      verified     bytes for 1 source(s) match their digests and quoted spans
output            verified     supplied output matches the subject digest
recorded_checks   not_checked  1 check(s) asserted by the emitter; not re-run
anchor            not_checked  the pack carries no timestamp
trusted           yes
```

Exit code 0 means trusted (the signature verified and nothing failed), 1 means
not trusted, and 2 means a named file could not be read or an argument is
malformed. Each finding is `verified`, `failed` or `not_checked`; a missing
input is never a pass.

From Python:

```python
from run_evidence_verifier import verify_run_evidence

report = verify_run_evidence(pack=pack_bytes, public_key=public_key)
print(report.trusted, [(f.check.value, f.status.value) for f in report.findings])
```

## What a pack does not tell you

- A recorded check verdict is the emitter's claim; it is never reported as verified.
- Without a timestamp, the key holder can sign a different pack later. With
  one, pass `--timestamp-certificates` and `--max-timestamp-delay` to require
  the signature to have existed close to the time of the run.
- Whether a source supports the sentence that cites it is out of scope.

## Format and conformance

The format is an in-toto Statement in a DSSE envelope signed with Ed25519. Its
definition, threat model and conformance vectors live in the CEMAF repository
under `docs/specs/SPEC-29-run-evidence.md`, `docs/specs/SPEC-30-run-evidence-timestamps.md`
and `docs/run-evidence/v0.1/`. This package passes all published vectors on
Python 3.11, 3.12, 3.13 and 3.14.

This package is generated from CEMAF's `cemaf.run_evidence` modules; report
issues there.
