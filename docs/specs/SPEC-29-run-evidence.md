---
title: Run Evidence
spec_id: SPEC-29
status: Implemented
last_reviewed: 2026-12-01
owner: drchinca
parent: none
depends_on: [SPEC-23]
---

# SPEC-29: Run Evidence

> One signed file per agent run that anyone can check offline with only a public
> key: which bytes the run was given, which of those bytes each citation points
> to, and which checks were recorded. It shows what happened and what was
> checked. It does not show that the output is correct.

## Glossary

- **Run evidence pack**: the signed file this spec defines.
- **Emitter**: the program that builds and signs a pack (CEMAF, or any agent loop).
- **Verifier**: the program that checks a pack. It never needs the private key.
- **DSSE** (Dead Simple Signing Envelope): the signing wrapper used by in-toto and Sigstore.
- **in-toto Statement**: a standard JSON shape for "these facts are about these artifacts".
- **Finding**: one verifier result. It is `verified`, `failed` or `not_checked`.

## 1. Context

CEMAF's audit entries are signed one by one and do not reference each other, so a
deleted entry goes unnoticed, and checking them needs the database and the
private key (SPEC-23). A `Citation` carries no digest of its source, so a
citation can be re-pointed after the fact. Nothing bundles a run's sources,
citations and check results into one object a third party can verify.

Signed logs of agent actions are being standardised elsewhere. This spec covers
the content of the run instead: the retrieved bytes, the span a citation points
to, and the recorded verdicts, in one checkable file. It is a profile of
existing standards rather than a new container.

```mermaid
sequenceDiagram
    participant Loop as Agent run (any stack)
    participant Pack as RunEvidencePack
    participant Signer as PackSigner (private key)
    participant Checker as Verifier (public key only)
    Loop->>Pack: add_source(bytes) · cite(source, quote) · record_check(...) · set_output(bytes)
    Pack->>Signer: seal(): sign the exact statement bytes
    Signer-->>Loop: sealed pack (one JSON file)
    Loop-->>Checker: pack + public key (+ source bytes, optional)
    Checker-->>Loop: findings: verified / failed / not_checked
```

## 2. Interface Contract (MDE)

### 2.1 File format (v0.1)

A pack is a DSSE envelope whose payload is an in-toto Statement v1.

```json
{
  "payloadType": "application/vnd.in-toto+json",
  "payload": "<base64 of the statement bytes>",
  "signatures": [{"keyid": "<sha256 hex of the raw public key>", "sig": "<base64 Ed25519>"}]
}
```

The signature covers the DSSE pre-authentication encoding
`"DSSEv1 " + len(type) + " " + type + " " + len(payload) + " " + payload`, where
both lengths are ASCII decimal byte counts and `payload` is the **raw decoded
bytes**, not the base64 text. A verifier never re-serialises the statement.
As DSSE requires, a reader accepts the standard or the URL-safe base64
alphabet; it also requires padding and rejects stray trailing bits, so one
byte string has one accepted spelling per alphabet. The builder writes the
standard alphabet. `keyid` is optional in DSSE; the builder writes the SHA-256
hex of the 32 raw Ed25519 public key bytes (not a DER encoding). v0.1 packs
carry exactly one signature.

Statement payload:

```json
{
  "_type": "https://in-toto.io/Statement/v1",
  "subject": [{"name": "run-output", "digest": {"sha256": "<hex>"}}],
  "predicateType": "https://github.com/drchinca/cemaf/tree/main/docs/run-evidence/v0.1",
  "predicate": {
    "run": {"run_id": "str", "sealed_at": "RFC 3339 UTC, whole seconds, ending in Z", "emitter": {"name": "str", "version": "str"}},
    "sources": [{"source_id": "str", "digest": {"sha256": "<hex>"}, "size_bytes": 0, "locator": "str", "media_type": "str"}],
    "citations": [{"citation_id": "str", "source_id": "str", "source_digest": {"sha256": "<hex>"},
                   "span": {"start": 0, "end": 0}, "quote_digest": {"sha256": "<hex>"}}],
    "checks": [{"check_id": "str", "kind": "gate|vote|verifier|clearance", "verdict": "pass|fail|not_run",
                "checker": {"name": "str", "version": "str"}, "subject_digest": {"sha256": "<hex>"}, "detail": "str"}],
    "coverage": {"unit": "str", "total": 0, "cited": 0}
  }
}
```

Field rules:

- `subject_digest` and `coverage` may be `null`. `span` and `quote_digest` are
  both `null` or both set.
- A span is byte offsets into the source bytes, end exclusive, with
  `0 <= start < end <= size_bytes`. Offsets count bytes, never characters.
- `source_id`, `citation_id` and `check_id` are each unique within a pack.
- `coverage` requires `0 <= cited <= total`.
- Every string is at most 512 characters and every integer is at most 2^53 - 1.
- Signed fields hold strings, integers, booleans, null, arrays and objects
  only: no floats. The statement is written once as UTF-8 JSON with sorted keys
  and no insignificant whitespace.

Reading rules: a reader rejects duplicate object keys, `NaN`, `Infinity`, floats,
booleans where an integer is expected, invalid UTF-8 and lone surrogates. Following in-toto, it
ignores fields it does not know in the envelope and at the top of the
statement. Inside a predicate whose `predicateType` it recognises, an unknown
or missing field is an error. A `predicateType` it does not recognise makes the
`statement` finding failed with the detail "unsupported predicate type".

The builder writes digests of the `content`, `quote` and `subject` bytes it is
given, never the bytes. `run_id`, `locator` and `detail` are free text chosen
by the emitter, which is responsible for keeping content and personal data out
of them.

### 2.2 Python surface (`cemaf.run_evidence`)

```python
class PackSigner(Protocol):
    @property
    def key_id(self) -> str: ...            # sha256 hex of the raw public key
    def sign(self, *, message: bytes) -> bytes: ...

class Ed25519PackSigner:                    # reference signer; a managed key service implements PackSigner
    @classmethod
    def from_seed(cls, *, seed: bytes) -> Ed25519PackSigner: ...
    @property
    def public_key(self) -> bytes: ...      # 32 raw bytes; this is all a verifier needs

class RunEvidencePack:
    def __init__(self, *, run_id: str, emitter_name: str, emitter_version: str) -> None: ...
    def add_source(self, *, source_id: str, content: bytes, locator: str = "", media_type: str = ...) -> SourceRecord: ...
    def cite(self, *, citation_id: str, source_id: str, quote: bytes | None = None) -> CitationRecord: ...
    def record_check(self, *, check_id: str, kind: CheckKind, verdict: CheckVerdict, checker_name: str,
                     checker_version: str, subject: bytes | None = None, detail: str = "") -> CheckRecord: ...
    def set_coverage(self, *, unit: str, total: int, cited: int) -> None: ...
    def set_output(self, *, content: bytes) -> None: ...
    def seal(self, *, signer: PackSigner, sealed_at: datetime) -> SealedPack: ...
        # raises IncompleteRunEvidence when no output was set, and MalformedRunEvidence
        # when the pack it wrote would not read back (seal() reads its own statement)

class SealedPack:
    def to_json(self) -> bytes: ...
    @classmethod
    def from_json(cls, *, data: bytes) -> SealedPack: ...   # raises MalformedRunEvidence

def verify_run_evidence(*, pack: bytes, public_key: bytes | None = None,
                        sources: Mapping[str, bytes] | None = None,     # source_id -> bytes
                        output: bytes | None = None) -> VerificationReport: ...

class VerificationReport:
    findings: tuple[Finding, ...]           # Finding(check: FindingName, status: FindingStatus, detail: str)
    @property
    def failed(self) -> bool: ...           # any finding is FAILED
    @property
    def trusted(self) -> bool: ...          # the signature verified and nothing failed
```

Errors: `cite()` raises `UnknownSource` for a source that was not added and
`QuoteNotInSource` when `quote` is not a byte substring of the source. When the
quote occurs more than once, the first occurrence is recorded. Adding a second
record with an id already in use raises `DuplicateRecord`.

### 2.3 Command line

```bash
cemaf evidence verify PACK --public-key KEYFILE [--source SOURCE_ID=FILE ...] [--output FILE] [--json]
# exit 0: the report is trusted (the signature verified and no finding failed)
# exit 1: the report is not trusted; this includes a pack file whose content is not a pack
# exit 2: a named file could not be read from disk, or an argument is malformed
```

`KEYFILE` holds the 32 raw public key bytes or their base64. `--source` names
the file holding the bytes of one source record and may be repeated; it is
split at its last `=`, so a source id may contain `=` and a file name may not.
Naming the same source id twice is an error. `--json` prints the format
version, `trusted` and every finding by name. With exit 2 the reason goes to
standard error and nothing is printed to standard output.

### 2.4 Findings

| Finding | `verified` when | `failed` when | `not_checked` when |
|---|---|---|---|
| `signature` | the supplied key is a usable Ed25519 key, there is exactly one signature, it verifies under that key, and a `keyid`, when present, is that key's fingerprint | any of those does not hold | no key was supplied |
| `statement` | the payload is a well-formed v0.1 statement | a field is missing, mistyped, duplicated or out of range, or the predicate type is not recognised | never |
| `citation_binding` | every citation names a recorded source with the same digest and an in-range span | any does not | the pack has no citations, or the signature did not verify |
| `source_bytes` | bytes were supplied for every source, each matches its digest and size, and the bytes at each span hash to `quote_digest` | any supplied bytes do not match, or bytes are supplied under a source id the pack does not record | bytes for some source were not supplied, or the signature did not verify |
| `output` | the supplied output hashes to the subject digest | it does not | no output was supplied, or the signature did not verify |
| `recorded_checks` | never | never | always: verdicts, coverage and `sealed_at` are claims by the emitter and are not re-run |
| `anchor` | every timestamp the pack carries verifies under certificates the checker supplied ([SPEC-30](SPEC-30-run-evidence-timestamps.md)) | a timestamp does not | the pack carries no timestamp, or no certificates were supplied |

A finding about the pack's content is never `verified` unless the signature
verified: without it, anyone could have written the payload. For
`source_bytes`, one mismatch makes the finding `failed` even when other sources
are missing (failed outranks not_checked, which outranks verified). Two source
records may have identical bytes; each is checked against the bytes supplied
under its own `source_id`. `keyid` is not covered by the signature; requiring
a present `keyid` to match the supplied key is an extra check against a
mislabelled pack.

A supplied key that is not a canonical Ed25519 point, or whose order divides 8,
fails the `signature` finding: under such a key a signature can be forged for
any message, so it proves nothing.

### 2.5 From a CEMAF run (`cemaf.run_evidence.from_run`)

```python
def retrieved_content(*, results: Iterable[SearchResult]) -> dict[str, bytes]: ...
    # document id -> the retrieved content as UTF-8 bytes
def add_tracked_citations(*, pack: RunEvidencePack, citations: Iterable[Citation],
                          source_content: Mapping[str, bytes]) -> tuple[CitationRecord, ...]: ...
def record_gate_results(*, pack: RunEvidencePack, node_result: NodeResult, gate_ids: Sequence[str],
                        subject: bytes | None = None) -> tuple[CheckRecord, ...]: ...
def seal_run(*, result: ExecutionResult, signer: PackSigner, output: bytes,
             citations: Iterable[Citation] = (), source_content: Mapping[str, bytes] | None = None,
             gate_ids_by_node: Mapping[str, Sequence[str]] | None = None) -> SealedPack: ...
    # one call for a finished run: adds the citations, records every node's gate outcome,
    # sets the output digest and seals. The run id is the executor's; sealed_at is the time of the call.
```

Nothing is inferred:

- A source is the bytes the caller retrieved, never a citation's `quote`. A
  quote that occurs in those bytes becomes a span; an empty or unmatched quote
  binds the citation to the source digest alone.
- `add_tracked_citations` raises `MissingSourceContent` when bytes for a cited
  source were not supplied, `SourceContentChanged` when they differ from the
  citation's `source_digest` or from a source already in the pack, and
  `DuplicateRecord` for a repeated citation id. It adds nothing unless every
  citation can be added.
- `record_gate_results` records gates only under ids the caller names. A gate
  rejection is one `fail` under the rejecting gate's id, bound to the rejected
  output. A node that succeeded passed every gate in its pipeline, so each
  named gate is a `pass`. A node that failed for another reason records each
  named gate as `not_run`. Other keys in the node's interceptor metadata are
  never read as gates.

These functions import the rest of CEMAF; the builder and the verifier do not.

### 2.6 Citation digest

`Citation` gains `source_digest: str | None` (SHA-256 hex of the retrieved
content, UTF-8). `Citation.from_search_result` fills it; citations built
without retrieved content leave it `None`. It equals the digest
`add_source` records when the same text is passed as UTF-8 bytes with no
normalisation in between.

## 3. Invariants (DbC)

1. `THE verifier SHALL NOT read, require or accept a private key.`
2. `THE modules cemaf.run_evidence.format, .reading, .envelope and .verify SHALL import only the standard library, cryptography and each other`; `.verify` loads `.timestamp` only when a pack carries a timestamp and certificates were supplied, so they can be lifted into a package of their own. Shipped inside `cemaf`, importing them still loads the `cemaf` package.
3. `IF any byte of the payload or the signature changes after sealing, THEN the signature finding SHALL be failed.`
4. `IF a record is removed from, added to or reordered in a sealed pack, THEN the signature finding SHALL be failed` (the signature covers the whole statement).
5. `IF the supplied public key is weak, a keyid is present and is not that key's fingerprint, or the envelope does not hold exactly one signature, THEN the signature finding SHALL be failed.`
6. `WHEN information needed for a finding is absent, THE verifier SHALL report not_checked`, never verified.
7. `THE recorded_checks finding SHALL NOT be verified`: a recorded verdict is a claim by the emitter.
8. `THE builder SHALL write only digests of the content, quote and subject bytes it is given`, never the bytes themselves.
9. `cite() SHALL record the digest of a source that was added to the same pack`; a citation to an unknown source cannot be sealed.
10. `Signed fields SHALL NOT contain floats.`
11. `WHEN the signature finding is not verified, THE verifier SHALL NOT report citation_binding, source_bytes or output as verified.`
12. `THE report SHALL be trusted only when the signature finding is verified and no finding is failed.`
13. `IF two records of one kind share an id, THEN the statement finding SHALL be failed`, and the builder refuses to add the second.

Budget: 13 invariants.

### Threat model (what a finding does and does not tell you)

| Adversary | Detected | Not detected |
|---|---|---|
| Anyone without the private key editing, trimming or extending a pack | yes | |
| Anyone handing the checker different bytes for a source than the run used | yes, when the checker supplies bytes for that source | when no bytes are supplied for it |
| The key holder building a new pack with different content and signing it again later | when the checker requires a timestamp close to the time of the run (SPEC-30): the later pack carries a later timestamp | when the pack carries no timestamp, or the checker sets no limit |
| The key holder timestamping several packs at the time of the run and showing one of them later | | not detected: each carries a valid, timely timestamp; only a public transparency log would show the others |
| The emitter recording a verdict for a check it never ran | | not detected; verdicts are emitter claims |
| A source that is itself wrong, or a citation that does not support its sentence | | out of scope: this is a record, not a judgement |

A digest of a short or guessable source can be confirmed by guessing. Do not
treat a digest as a secret.

## 4. Acceptance Criteria (BDD)

```gherkin
Feature: Run evidence

  Scenario: A sealed pack verifies with only the public key
    Given a pack with one source, one citation quoting it, one gate check and an output
    When it is sealed and verified with the signer's public key
    Then signature, statement and citation_binding are verified
    And source_bytes and output are not_checked
    And recorded_checks and anchor are not_checked

  Scenario: Supplying the source bytes and the output verifies them
    Given the same sealed pack
    When it is verified with the public key, the source bytes and the output bytes
    Then source_bytes and output are verified

  Scenario: An edited pack fails
    Given a sealed pack
    When one byte of its payload is changed
    Then the signature finding is failed

  Scenario: A removed citation fails
    Given a sealed pack with two citations
    When one citation is removed from the payload and the envelope is rebuilt without re-signing
    Then the signature finding is failed

  Scenario: The wrong key fails
    Given a sealed pack
    When it is verified with a different public key
    Then the signature finding is failed

  Scenario: Swapped source bytes fail
    Given a sealed pack with a source recorded as "doc-a"
    When it is verified with different bytes supplied for "doc-a"
    Then source_bytes is failed

  Scenario: Nothing is verified without a valid signature
    Given a sealed pack and its source bytes and output
    When it is verified with no public key
    Then signature, citation_binding, source_bytes and output are not_checked
    And the report is not trusted

  Scenario: A second signature fails
    Given a sealed pack whose envelope has a second signature appended
    When it is verified
    Then the signature finding is failed

  Scenario: A duplicate key in the payload fails
    Given a pack whose payload repeats an object key
    When it is verified
    Then the statement finding is failed

  Scenario: A citation to a source that was never added is refused
    When cite() names an unknown source
    Then UnknownSource is raised and nothing is recorded

  Scenario: A quote that is not in the source is refused
    When cite() is given a quote that is not a byte substring of the source
    Then QuoteNotInSource is raised and nothing is recorded

  Scenario: Sealing without an output is refused
    When seal() is called before set_output()
    Then IncompleteRunEvidence is raised

  Scenario: The command line reports a tampered pack
    Given a tampered pack file and the public key file
    When cemaf evidence verify is run
    Then the exit code is 1 and the signature line says failed
```

### 4b. Example payloads and mutations (synthetic example)

Shapes are the dataclasses in `src/cemaf/run_evidence/format.py:47`. A pack is
created once and never updated, so "stored before" is always "nothing".

**Input** (builder calls):

```python
pack = RunEvidencePack(run_id="run-0001", emitter_name="plain-loop", emitter_version="0.1")
pack.add_source(source_id="doc-a", content=b"The cap is 40 units per day.", locator="kb://doc-a")
pack.cite(citation_id="c1", source_id="doc-a", quote=b"40 units")
pack.record_check(check_id="g1", kind=CheckKind.GATE, verdict=CheckVerdict.PASS,
                  checker_name="citation_membership", checker_version="4.3.0")
pack.set_output(content=b"The daily cap is 40 units [c1].")
sealed = pack.seal(signer=signer, sealed_at=datetime(2026, 12, 1, tzinfo=UTC))
```

**Stored after** (statement predicate; nothing existed before):

```json
{
  "run": {"run_id": "run-0001", "sealed_at": "2026-12-01T00:00:00Z", "emitter": {"name": "plain-loop", "version": "0.1"}},
  "sources": [{"source_id": "doc-a", "digest": {"sha256": "<sha256 of the 28 source bytes>"}, "size_bytes": 28,
               "locator": "kb://doc-a", "media_type": "text/plain; charset=utf-8"}],
  "citations": [{"citation_id": "c1", "source_id": "doc-a", "source_digest": {"sha256": "<same digest>"},
                 "span": {"start": 11, "end": 19}, "quote_digest": {"sha256": "<sha256 of b'40 units'>"}}],
  "checks": [{"check_id": "g1", "kind": "gate", "verdict": "pass", "checker": {"name": "citation_membership", "version": "4.3.0"},
              "subject_digest": null, "detail": ""}],
  "coverage": null
}
```

**Output** (`verify_run_evidence(pack=sealed.to_json(), public_key=signer.public_key)`):

```text
signature         verified
statement         verified
citation_binding  verified      1 citation bound to a recorded source
source_bytes      not_checked   bytes for 1 of 1 sources were not supplied
output            not_checked   no output was supplied
recorded_checks   not_checked   1 check asserted by the emitter; not re-run
anchor            not_checked   the pack carries no timestamp
trusted           yes
```

**Error case**: `pack.cite(citation_id="c2", source_id="doc-z")` raises
`UnknownSource("doc-z")`; the pack still holds exactly one citation.

**Tamper case**: flip one payload byte of the sealed file. Line one becomes
`signature  failed  signature does not verify`, the three content findings drop
to `not_checked`, `trusted` is `no`, and the exit code is 1.

## 5. Out of Scope

- Transparency logs. External timestamps are specified in [SPEC-30](SPEC-30-run-evidence-timestamps.md).
- Judging whether a source supports a sentence, or extracting claims from prose.
- Re-running recorded checks inside the verifier.
- Salted digests for guessable content, and content attachments.
- Linking entries in the Postgres audit log (SPEC-23 stays as it is).
- A hosted verification or retention service: CEMAF is a library.
- Adapters for other agent frameworks; the builder is callable from any Python loop.
- Publishing the standalone verifier ([SPEC-31](SPEC-31-standalone-verifier.md)) to a package index.

## 6. Dependencies

- `cryptography` (already a dependency) for Ed25519.
- in-toto Statement v1 and DSSE v1 as the envelope and statement shapes.
- SPEC-23 for the audit entries a later version may summarise.

`PackSigner` is the port for signing. Current adapter: `Ed25519PackSigner`
(in-process key). Planned: adapters for managed key services, written by the
applications that own those services.

## 7. Correctness Properties

### Property 1: No pack verifies after any change

*For any* sealed pack and any single-byte change to its payload or signature,
the signature finding is failed.

**Validates: §3 Invariants 3, 4; §4 "An edited pack fails", "A removed citation fails"**

### Property 2: Absence is never a pass

*For any* pack and any subset of optional inputs, a finding whose inputs were
not supplied is `not_checked`.

**Validates: §3 Invariants 6, 7, 11, 12; §4 "A sealed pack verifies with only the public key", "Nothing is verified without a valid signature"**

### Property 3: The verifier holds no secret

*For any* verification, the only key material read is a public key.

**Validates: §3 Invariants 1, 5; §4 "The wrong key fails"**

## 10. Test Coverage Update

- **Unit** (`tests/unit/run_evidence/`): one case per §2.4 finding row, every §4
  scenario, a property test for Property 1 over every payload byte of a small
  pack, and an import check for Invariant 2.
- **Integration** (`tests/integration/test_run_evidence.py`): a real DAG run with
  the real `CitationTracker` and `GateEvalInterceptor` produces a pack; the pack
  is written to disk, verified through the real command line in a subprocess,
  then tampered and verified again. Real Ed25519 keys, no mocks.
- **Examples**: `examples/run_evidence_plain_loop.py`, covered by `test_examples_smoke.py`.
- **Conformance vectors** (`docs/run-evidence/v0.1/vectors.json`): 34 cases with hand-written expected
  findings, checked against the verifier by `tests/unit/run_evidence/test_vectors.py`, which also fails when
  the file is not what `build_vectors.py` writes.
- **Second implementation** (`standalone/run-evidence-verifier-js/verify.mjs`): a JavaScript verifier written
  from this spec. `tests/integration/test_second_verifier.py` runs it on the vectors and compares it with the
  Python verifier on 750 mutated packs; CI runs the vectors on Node 20 and 22.
