# Predicate type: Run Evidence

Type URI: `https://github.com/drchinca/cemaf/tree/main/docs/run-evidence/v0.1`

Version: 0.1

This page describes the predicate in the layout the in-toto attestation
framework uses for predicate definitions. The normative rules are in
[SPEC-29](../../specs/SPEC-29-run-evidence.md).

## Purpose

To record, for one run of an AI agent, which bytes the run was given, which of
those bytes each citation in its output points at, and which checks the emitter
recorded, so that a party who does not trust the emitter can check the record
offline.

It shows what happened and what was checked. It does not show that the output
is correct.

## Use cases

- A reviewer receives an agent-written report and wants to confirm that each
  citation points at the document it names, and at the passage quoted.
- An auditor needs to reconstruct what an agent was given for a decision made
  months earlier, without access to the operator's systems.
- A customer of an agent vendor wants a record per run that the vendor cannot
  edit afterwards without the edit showing.

## Prerequisites

- The in-toto Statement v1 layer and a DSSE envelope.
- An Ed25519 key pair held by the emitter. The verifier obtains the public key
  out of band.
- Optionally, an RFC 3161 timestamp authority.

## Model

The emitter runs an agent. As the run proceeds it records each source by
digest, each citation by the source it names and, where there is a quote, the
byte span of that quote. It records the verdict of each check it ran. When the
run ends it records the digest of the output as the statement's subject, signs
the statement, and may ask a timestamp authority to timestamp the signature.

The verifier checks the signature, the shape of the statement, and that every
citation is bound to a recorded source. Given the source bytes and the output,
it also checks them against the digests. Recorded verdicts are claims by the
emitter; a verifier reports them as not checked.

## Schema

```jsonc
{
  "_type": "https://in-toto.io/Statement/v1",
  "subject": [{ "name": "run-output", "digest": { "sha256": "<hex>" } }],
  "predicateType": "https://github.com/drchinca/cemaf/tree/main/docs/run-evidence/v0.1",
  "predicate": {
    "run": {
      "run_id": "<string>",
      "sealed_at": "<RFC 3339 UTC, whole seconds, ending in Z>",
      "emitter": { "name": "<string>", "version": "<string>" }
    },
    "sources": [
      { "source_id": "<string>", "digest": { "sha256": "<hex>" }, "size_bytes": 0,
        "locator": "<string>", "media_type": "<string>" }
    ],
    "citations": [
      { "citation_id": "<string>", "source_id": "<string>", "source_digest": { "sha256": "<hex>" },
        "span": { "start": 0, "end": 0 } /* or null */,
        "quote_digest": { "sha256": "<hex>" } /* or null */ }
    ],
    "checks": [
      { "check_id": "<string>", "kind": "gate | vote | verifier | clearance",
        "verdict": "pass | fail | not_run",
        "checker": { "name": "<string>", "version": "<string>" },
        "subject_digest": { "sha256": "<hex>" } /* or null */, "detail": "<string>" }
    ],
    "coverage": { "unit": "<string>", "total": 0, "cited": 0 } /* or null */
  }
}
```

### Parsing rules

- Every field shown inside `predicate` is required; a field not shown is an error.
  Outside the predicate, unknown fields are ignored, as in-toto requires.
- No floats. Integers are between 0 and 2^53 - 1. Strings are at most 512 characters.
- Duplicate object keys, invalid UTF-8 and lone surrogates are errors.
- `source_id`, `citation_id` and `check_id` are each unique within a statement.
- The statement has exactly one subject, named `run-output`.
- The envelope carries exactly one signature. Base64 must be padded and
  canonical, in the standard or the URL-safe alphabet.

### Fields

- **`run.run_id`**: the emitter's identifier for the run.
- **`run.sealed_at`**: when the emitter says it signed. A claim; see "Timestamps".
- **`run.emitter`**: the program that built the statement.
- **`sources[]`**: one entry per source the run was given. `digest` and
  `size_bytes` describe the exact bytes; `locator` is a free-text hint for
  finding them again.
- **`citations[]`**: one entry per citation. `source_digest` equals the digest
  of the source it names. `span` gives byte offsets into the source, end
  exclusive, with `0 <= start < end <= size_bytes`; `quote_digest` is the
  digest of those bytes. Both are null, or both are set.
- **`checks[]`**: verdicts the emitter recorded. `subject_digest` is the digest
  of what the check looked at, when known.
- **`coverage`**: how many units of the output the emitter says carry a
  citation, with `0 <= cited <= total`.

The statement carries digests, never content. `run_id`, `locator` and `detail`
are free text; the emitter keeps content and personal data out of them.

## Timestamps

An envelope may carry RFC 3161 timestamps over the signature bytes in a
`timestamps` array beside `signatures`:
`"timestamps": [{ "rfc3161": "<base64 DER TimeStampResp>" }]`. They are outside
the signed statement. A verifier trusts a timestamp only under certificates
the checker supplies. See [SPEC-30](../../specs/SPEC-30-run-evidence-timestamps.md).

## Example

```json
{
  "_type": "https://in-toto.io/Statement/v1",
  "subject": [{ "name": "run-output", "digest": { "sha256": "<sha256 of the output>" } }],
  "predicateType": "https://github.com/drchinca/cemaf/tree/main/docs/run-evidence/v0.1",
  "predicate": {
    "run": { "run_id": "run-0001", "sealed_at": "2026-12-01T00:00:00Z",
             "emitter": { "name": "plain-loop", "version": "0.1" } },
    "sources": [{ "source_id": "doc-a", "digest": { "sha256": "<sha256 of the 28 source bytes>" },
                  "size_bytes": 28, "locator": "kb://doc-a", "media_type": "text/plain; charset=utf-8" }],
    "citations": [{ "citation_id": "c1", "source_id": "doc-a",
                    "source_digest": { "sha256": "<same digest>" },
                    "span": { "start": 11, "end": 19 },
                    "quote_digest": { "sha256": "<sha256 of the 8 quoted bytes>" } }],
    "checks": [{ "check_id": "g1", "kind": "gate", "verdict": "pass",
                 "checker": { "name": "citation_membership", "version": "1" },
                 "subject_digest": null, "detail": "" }],
    "coverage": null
  }
}
```

Complete, signed examples with the result a verifier must give are in
[`vectors.json`](vectors.json).

## What a verifier does not learn

- Whether the output is correct, or whether a source supports the sentence that cites it.
- Whether a recorded check really ran.
- Whether the key holder made other statements for the same run.

## Changelog and migrations

- **0.1** (2026-12): first version.

Each version keeps its own type URI. v0.x may change between minor versions.
