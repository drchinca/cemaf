# Run evidence predicate, v0.1

This page is the stable address of the in-toto predicate type

```text
https://github.com/drchinca/cemaf/tree/main/docs/run-evidence/v0.1
```

A statement with this `predicateType` records, for one agent run: the digests
of the sources it was given, the source and byte span each citation points to,
the checks the emitter recorded, and the digest of the output. It is carried in
a DSSE envelope signed with Ed25519 and can be checked offline with only the
public key.

It shows what happened and what was checked. It does not show that the output
is correct.

The predicate is described field by field in [predicate.md](predicate.md), and
the term itself in [What Run Evidence Is](../definition.md). The full definition, field rules, findings and threat model are in
[SPEC-29: Run Evidence](../../specs/SPEC-29-run-evidence.md). v0.x may change
between minor versions; each version keeps its own address.

## Conformance vectors

[`vectors.json`](vectors.json) holds one case per line: a pack, the inputs a
verifier is given, and the findings it must report. A verifier written in any
language conforms to v0.1 when, for every vector, `trusted` and all seven
findings match.

```text
for each vector:
    pack    = base64-decode(pack_base64)
    key     = hex-decode(given.public_key_hex)          # null: supply no key
    sources = base64-decode each of given.sources_base64  # null: supply none
    output  = base64-decode(given.output_base64)         # null: supply none
    certs   = given.timestamp_certificates_pem           # null: supply none
    delay   = given.max_timestamp_delay_seconds          # null: no limit
    report  = verify(pack, key, sources, output, certs, delay)
    require report.trusted  == expected.trusted
    require report.findings == expected.findings
```

A vector whose `requires` list holds `rfc3161` needs timestamp support
(SPEC-30); a verifier without it skips those and reports that it did.

Two verifiers pass the vectors today, built separately:

| Verifier | Language | Vectors |
|---|---|---|
| `cemaf.run_evidence` (also packaged as `run-evidence-verifier`) | Python 3.11+ | all 34 |
| [`standalone/run-evidence-verifier-js`](../../../standalone/run-evidence-verifier-js/verify.mjs) | JavaScript, Node 20+, no dependencies | the 28 that do not need RFC 3161 |

The JavaScript one was written from the spec, not from the Python code. A test
also feeds both several hundred mutated packs and requires identical findings.

The expectations are written by hand in [`build_vectors.py`](build_vectors.py),
not computed from CEMAF's verifier, so the vectors check it too. The cases
cover a valid pack with all, some and none of the optional inputs, packs
changed after signing, wrong, mislabelled and small-order keys, envelopes that
are not canonical, correctly signed statements that break a field rule,
swapped source or output bytes, and timestamps (SPEC-30). The timestamp cases
carry a response recorded from a real RFC 3161 authority; a verifier needs RFC
3161 support to pass them.

Regenerate with `uv run python docs/run-evidence/v0.1/build_vectors.py`; the
signing key is a fixed test key, so the file is reproducible byte for byte.
