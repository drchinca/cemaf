# What Run Evidence Is

Run evidence is a checkable record of what an AI agent run was given, what it
cited and what was checked. It is not proof that the output is correct.

This page defines the term so that anyone can tell whether a system produces
run evidence or something weaker. It names six properties, each of which can be
tested, and it says plainly what the record does not show.

## The problem

When an agent writes a report, a contract summary or a code change, three
questions follow. What did it read? Which of those things does each claim rest
on? What checks ran, and what did they say?

Logs and traces answer these for the team that runs the agent. They do not
answer them for anyone else. A log lives in the operator's database, and the
operator can change it. A reader outside the team has to take the answer on
trust.

Signing the log helps with one part: it shows the record was not edited after
signing. It does not show which bytes the agent read, or that a citation points
at them.

## Six properties

A record is run evidence when all six hold.

**1. It is bound to the bytes.** The record holds a digest of every source the
run was given, and each citation names a source by that digest. Where a
citation quotes, it holds the position of the quote in the source and a digest
of the quoted bytes. Test: hand the checker a source with one byte changed. The
check must fail.

**2. It is one object.** Sources, citations, check results and the output's
digest sit in one signed statement. Test: remove one citation from a record and
keep the signature. The check must fail.

**3. A stranger can check it.** Checking needs the record and a public key.
It needs no access to the system that made it, no account and no network.
Test: check a record on a machine that has never seen the emitter.

**4. Absence is never a pass.** Every check reports verified, failed or not
checked. A missing input gives "not checked". Test: check a record without
supplying the sources. The source check must not say verified.

**5. It claims only what it can back.** A verdict the emitter recorded is the
emitter's word, and the checker reports it that way. Test: no checker output
may say a recorded gate or vote was verified.

**6. Its time comes from someone else.** The moment the record existed is
stated by a third party over the signature, not by the emitter. A record
re-made later carries the later time. Test: re-make last week's record today
and timestamp it. The checker must report today's time, so a reader who knows
when the run happened sees the gap. The emitter's own "sealed at" field is a
claim and proves nothing by itself.

## What it does not show

- **That the output is right.** A record can be complete and the answer wrong.
- **That a source supports the sentence that cites it.** The record shows which
  bytes a citation points at. Whether they support the claim is a judgement.
- **That a recorded check really ran.** See property 5.
- **That no other record exists.** A key holder can make several records at
  once and show one. Only a public log of every record would reveal the rest.
- **Who the signer is.** The checker gets the public key some other way.

A system that hides these limits is selling more than it has.

## How it relates to what you already have

| You have | It gives you | Run evidence adds |
|---|---|---|
| Logs and traces | a history for the operator | a record an outsider can check |
| A signed log or action receipt | proof the history was not edited | the bytes read and what each citation points at |
| An evaluation score | a judgement of quality | the inputs that judgement was about, fixed by digest |
| A build attestation | where an artifact came from | the same idea, for a run and its sources |

It replaces none of these. It sits beside them.

## One format, more than one implementation

The format here is version 0.1. A record is an in-toto Statement in a DSSE
(Dead Simple Signing Envelope), signed with Ed25519, with an optional RFC 3161
timestamp. It holds digests and never content, so a record can be shared
without sharing the documents.

- [Predicate definition](v0.1/predicate.md)
- [Full specification and threat model](../specs/SPEC-29-run-evidence.md), with [timestamps](../specs/SPEC-30-run-evidence-timestamps.md)
- [Conformance vectors](v0.1/README.md): 34 records with the result every checker must give
- [Guide](../run-evidence.md)

Two checkers pass the vectors today, one in Python and one in JavaScript, built
separately from the specification. Both were written by the maintainers of this
repository. A checker from someone else, tested against the same vectors, is
the next piece of evidence the format needs; the vectors and the specification
are everything required to write one.
