# Run Evidence

One signed file per agent run that someone else can check offline with only
your public key. It records which bytes the run was given, which of those
bytes each citation points to, and which checks you recorded.

It shows what happened and what was checked. It does not show that the output
is correct. [What Run Evidence Is](run-evidence/definition.md) defines the term
and its six testable properties; the contract, field rules and threat model are
in [SPEC-29](specs/SPEC-29-run-evidence.md).

## Build a pack

`RunEvidencePack` works from any Python loop; it does not need the CEMAF executor.

```python
from datetime import UTC, datetime

from cemaf.run_evidence import CheckKind, CheckVerdict, Ed25519PackSigner, RunEvidencePack

signer = Ed25519PackSigner.generate()   # or from_seed(seed=...); a key service implements PackSigner

pack = RunEvidencePack(run_id="run-0001", emitter_name="my-loop", emitter_version="1")
pack.add_source(source_id="policy-7", content=b"The cap is 40 units per day.", locator="kb://policy-7")
pack.cite(citation_id="c1", source_id="policy-7", quote=b"40 units")
pack.record_check(
    check_id="gate-1",
    kind=CheckKind.GATE,
    verdict=CheckVerdict.PASS,
    checker_name="citation_membership",
    checker_version="1",
)
pack.set_output(content=b"The daily cap is 40 units [c1].")

pack_file = pack.seal(signer=signer, sealed_at=datetime.now(tz=UTC)).to_json()
```

The pack holds digests, sizes, spans and identifiers. Source text, quotes and
the output are hashed, never written. `run_id`, `locator` and `detail` are free
text you choose, so keep content and personal data out of them.

From a CEMAF run, one call seals the finished run:

```python
from cemaf.run_evidence.from_run import retrieved_content, seal_run

result = await executor.run(dag=dag)
sealed = seal_run(
    result=result,
    signer=signer,
    output=answer_bytes,
    citations=tracker.registry.get_all_citations(),
    source_content=retrieved_content(results=search_results),
    gate_ids_by_node={"answer": ("gate_eval:answer",)},
)
```

A node that a gate rejected is always recorded as a failed check. A gate that
accepted is recorded only when you name it for its node. The same pieces are
available one at a time:

```python
from cemaf.run_evidence.from_run import add_tracked_citations, record_gate_results, retrieved_content

add_tracked_citations(
    pack=pack,
    citations=tracker.registry.get_all_citations(),
    source_content=retrieved_content(results=search_results),
)
record_gate_results(pack=pack, node_result=node_result, gate_ids=("gate_eval:answer",))
```

Nothing is inferred. A source is the bytes you retrieved, never a citation's
quote; a quote found in those bytes becomes a span. Gates are recorded only
under the ids you name: a rejection is a `fail`, a node that succeeded passed
each named gate, and a node that failed for another reason records them as
`not_run`.

## Check a pack

```bash
cemaf evidence verify run.evidence.json --public-key signer.pub \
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
malformed. `--json` prints the same report as JSON. In Python, call
`verify_run_evidence(pack=, public_key=, sources=, output=)`.

Each finding is `verified`, `failed` or `not_checked`. A missing input is
`not_checked`, never a pass, and nothing about the content is reported as
verified unless the signature verified.

## What a pack does not tell you

| Question | Answer |
|---|---|
| Was the pack edited, trimmed or extended after signing? | Detected. |
| Do these source bytes match what the run used? | Detected when you supply the bytes. |
| Did the key holder build a different pack and sign it again later? | Detected when the pack is timestamped and you require the timestamp to be close to the run; see below. |
| Did the key holder timestamp several packs at once and show you one? | Not detected. Only a public transparency log would show the others. |
| Did a recorded check really run? | Not detected. A verdict is the emitter's claim. |
| Does the source support the sentence that cites it? | Out of scope. This is a record, not a judgement. |

A digest of a short or guessable source can be confirmed by guessing, so do not
treat a digest as a secret.

## Timestamps

A signature alone does not say when it was made, so the key holder could sign a
different pack later. A timestamp from an authority you trust fixes the latest
moment the signature existed ([SPEC-30](specs/SPEC-30-run-evidence-timestamps.md)).
It needs the `timestamp` extra: `pip install 'cemaf[timestamp]'`.

```python
from datetime import timedelta

from cemaf.run_evidence import verify_run_evidence
from cemaf.run_evidence.timestamp import Rfc3161TimestampAuthority, add_timestamp

anchored = add_timestamp(pack=sealed, authority=Rfc3161TimestampAuthority(url="https://<authority>/timestamp"))

report = verify_run_evidence(
    pack=anchored.to_json(),
    public_key=public_key,
    timestamp_certificates=authority_certificates_pem,   # certificates you already trust
    max_timestamp_delay=timedelta(minutes=10),            # optional: how soon after sealing
)
```

From the command line:

```bash
cemaf evidence timestamp run.evidence.json --authority https://<authority>/timestamp
cemaf evidence verify run.evidence.json --public-key signer.pub \
  --timestamp-certificates authority.pem --max-timestamp-delay 600
```

```text
anchor            verified     timestamped 2026-12-01T21:38:34Z by CN=sigstore-tsa,O=sigstore.dev; 1 s after sealed_at
```

Only a SHA-256 of the signature is sent to the authority: no content, ids or
key. Adding a timestamp does not change the signature. Without certificates the
`anchor` finding stays `not_checked`; a timestamp is never trusted on the
certificates it carries itself.

## Checking a pack without CEMAF

The verifier also builds as a package of its own, for Python 3.11 and later
with `cryptography` as its only dependency ([SPEC-31](specs/SPEC-31-standalone-verifier.md)):

```bash
python standalone/run-evidence-verifier/build_package.py --out build/run-evidence-verifier
pip install build/run-evidence-verifier
run-evidence verify run.evidence.json --public-key signer.pub
```

It takes the same arguments and gives the same findings and exit codes as
`cemaf evidence verify`. It is generated from the same source files and checked
against every conformance vector on Python 3.11, 3.12 and 3.13 in CI. It is not
published to a package index yet.

## Writing another verifier

The format is not tied to CEMAF. The [predicate page](run-evidence/v0.1/README.md)
describes the published conformance vectors: 34 packs with the findings every
verifier must report. A second verifier in JavaScript,
written from the spec, already passes the ones that do not need timestamps.

## Example

[`examples/run_evidence_plain_loop.py`](../examples/run_evidence_plain_loop.py)
builds a pack in a plain loop, checks it, then edits the file and swaps a
source to show both are caught.
