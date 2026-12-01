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

The full definition, field rules, findings and threat model are in
[SPEC-29: Run Evidence](../../specs/SPEC-29-run-evidence.md). v0.x may change
between minor versions; each version keeps its own address.
