---
title: Run Evidence Timestamps
spec_id: SPEC-30
status: Implemented
last_reviewed: 2026-12-01
owner: drchinca
parent: SPEC-29
depends_on: [SPEC-29]
---

# SPEC-30: Run Evidence Timestamps

> A third party states when a pack's signature existed, so a pack signed later
> cannot pass for one signed at the time of the run.

## Glossary

- **Timestamp authority**: a service that signs "this digest existed at this time" (RFC 3161).
- **Timestamp**: the authority's signed response, stored next to a pack's signature.
- **Anchor**: the SPEC-29 finding that reports on a pack's timestamps.

## 1. Context

A run evidence pack (SPEC-29) is signed by its emitter. The key holder can
build a different pack tomorrow and sign it; nothing in the pack shows which
one existed when the run happened. A timestamp from an authority the checker
trusts fixes the latest moment the signature could have been made. A pack
re-made later carries a later time, which a checker who knows roughly when the
run happened can see.

```mermaid
sequenceDiagram
    participant Emitter
    participant Authority as Timestamp authority
    participant Checker
    Emitter->>Authority: SHA-256 of the pack's signature (nothing else)
    Authority-->>Emitter: signed timestamp
    Emitter-->>Checker: pack + timestamp
    Checker->>Checker: verify the timestamp under certificates it already trusts
```

## 2. Interface Contract (MDE)

### 2.1 Where a timestamp lives

A timestamp is an optional sibling of `signatures` in the DSSE envelope. It is
not part of the signed statement, so adding one never changes the signature,
and a reader that does not know the field ignores it.

```json
{"payloadType": "...", "payload": "...", "signatures": [{"keyid": "...", "sig": "..."}],
 "timestamps": [{"rfc3161": "<base64 of the DER TimeStampResp>"}]}
```

The timestamped message is the raw signature bytes (the convention Sigstore
uses), hashed with SHA-256. Entries of a kind a reader does not know are ignored.
An envelope holds at most eight timestamps.

### 2.2 Python surface (`cemaf.run_evidence`)

```python
class TimestampAuthority(Protocol):                 # the port
    def timestamp(self, *, message: bytes) -> bytes: ...   # DER response over SHA-256(message)

class Rfc3161TimestampAuthority:                    # adapter: HTTP POST to an RFC 3161 service
    def __init__(self, *, url: str, timeout_seconds: float = 30.0) -> None: ...
class RecordedTimestampAuthority:                   # fake: returns a recorded response, or fails
    def __init__(self, *, response: bytes | None = None, failure: Exception | None = None) -> None: ...

def add_timestamp(*, pack: SealedPack, authority: TimestampAuthority) -> SealedPack: ...
    # raises TimestampUnavailable when the authority fails, does not grant the request,
    # or answers for other bytes; this holds for every authority, not only the HTTP one

def verify_run_evidence(..., timestamp_certificates: bytes | None = None,   # PEM bundle the checker trusts
                        max_timestamp_delay: timedelta | None = None) -> VerificationReport: ...
```

`timestamp_certificates` holds the authority's root certificate and any
intermediates, as PEM. Self-signed certificates are trust roots.

Command line:

```bash
cemaf evidence timestamp PACK --authority URL [--out FILE]      # exit 0 written, 2 failed
cemaf evidence verify PACK --public-key KEY --timestamp-certificates FILE [--max-timestamp-delay SECONDS]
```

Needs the `timestamp` extra (`rfc3161-client`). Without it a pack still
verifies; the anchor finding says the library is missing.

### 2.3 The anchor finding

| Status | When |
|---|---|
| `verified` | the pack has at least one timestamp, every timestamp verifies under the supplied certificates and covers this pack's signature, none predates `sealed_at` by more than five minutes, and none exceeds `max_timestamp_delay` when one is given |
| `failed` | certificates were supplied and any timestamp does not meet those conditions |
| `not_checked` | the pack has no timestamp, no certificates were supplied, the library is not installed, or the signature did not verify |

The detail of a verified finding states the time, the signer and the seconds
between `sealed_at` and the timestamp. The signer is named from signed fields
only: the subject of a certificate the caller supplied when one matches the
signer, otherwise the signer's serial number and issuer. Certificates carried
in the response are never used for the name.

A self-signed certificate counts as a trust root only when its own signature
verifies. The verifier never raises on a malformed timestamp; it reports
`failed`.

## 3. Invariants (DbC)

1. `THE request to an authority SHALL carry only the SHA-256 of the signature bytes.`
2. `Adding a timestamp SHALL NOT change payloadType, payload or signatures.`
3. `THE anchor finding SHALL be verified only under certificates the caller supplied`; certificates carried in the response alone are never trusted.
4. `IF a timestamp covers different bytes than this pack's signature, THEN anchor SHALL be failed.`
5. `WHEN the signature finding is not verified, THE anchor finding SHALL NOT be verified.`
6. `IF max_timestamp_delay is given and a timestamp is later than sealed_at plus that delay, THEN anchor SHALL be failed.`
7. `A pack without a timestamp SHALL verify exactly as before`: anchor is not_checked and trusted is unchanged.
8. `THE core SHALL depend only on the TimestampAuthority port`, never on an HTTP or ASN.1 library outside the adapter module.

Budget: 8 invariants.

### What a timestamp does and does not tell you

| Question | Answer |
|---|---|
| Did this signature exist by the stated time? | Yes, as far as you trust the authority. |
| Was the pack made at `sealed_at`? | Only that it was signed no later than the timestamp. Use `max_timestamp_delay` to require the two to be close. |
| Can the key holder make another pack later? | Yes, but it gets a later timestamp. |
| Can the key holder timestamp several packs at once and show one later? | Yes, and nothing here detects it. Only a public transparency log would. |
| Is the delay measured from a trusted time? | No. `sealed_at` is written by the emitter; a checker needs its own idea of when the run happened. |
| Is the authority's certificate checked for revocation? | No. The checker obtains and keeps the certificates it trusts. |
| Can someone remove the timestamp? | Yes; the anchor finding drops to `not_checked`. A checker that requires an anchor treats that as not anchored. |
| Can someone add a bad timestamp to a good pack? | Yes; the anchor finding becomes `failed`, because every timestamp present must verify. The signature and content findings are unaffected. |
| What does the authority learn? | A digest of the signature. No content, ids or key. |

## 4. Acceptance Criteria (BDD)

```gherkin
Feature: Run evidence timestamps

  Scenario: A timestamped pack is anchored
    Given a sealed pack with a timestamp from an authority
    When it is verified with the public key and that authority's certificates
    Then anchor is verified and names the time

  Scenario: Without certificates the timestamp is not checked
    Given the same pack
    When it is verified with only the public key
    Then anchor is not_checked and the report is still trusted

  Scenario: A timestamp taken for another signature fails
    Given a pack carrying the timestamp of a different pack
    When it is verified with the authority's certificates
    Then anchor is failed and the report is not trusted

  Scenario: Certificates of another authority fail
    Given a timestamped pack
    When it is verified with a different authority's certificates
    Then anchor is failed

  Scenario: A late timestamp fails when a delay is required
    Given a pack sealed at 00:00 and timestamped hours later
    When it is verified with max_timestamp_delay of one hour
    Then anchor is failed

  Scenario: An authority that fails adds nothing
    Given an authority that raises
    When add_timestamp is called
    Then TimestampUnavailable is raised and the pack is unchanged

  Scenario: Adding a timestamp keeps the signature valid
    Given a sealed pack
    When a timestamp is added
    Then payload and signatures are byte-for-byte the same
```

### 4b. Example payloads and mutations (synthetic pack, real captured timestamp)

The timestamp in the fixtures was captured once from a public authority for
the fixed test pack of the SPEC-29 conformance vectors; see
`tests/unit/run_evidence/fixtures/recorded_timestamp.json`.

**Input**: `add_timestamp(pack=sealed, authority=Rfc3161TimestampAuthority(url=...))`

**Stored before → after** (envelope; `payload` and `signatures` untouched):

```diff
  {"payloadType": "application/vnd.in-toto+json", "payload": "eyJfdHlwZSI6...",
-  "signatures": [{"keyid": "56475aa7...", "sig": "..."}]}
+  "signatures": [{"keyid": "56475aa7...", "sig": "..."}],
+  "timestamps": [{"rfc3161": "MIIFMzADAgEA..."}]}
```

**Output** (verify with the key and the authority's certificates):

```text
anchor            verified     timestamped <time> by <authority subject>; <n> s after sealed_at
```

**Error case**: the same timestamp moved onto another pack gives
`anchor  failed  timestamp 1 does not cover this pack's signature`, and
`trusted` is `no`.

## 5. Out of Scope

- Transparency logs and inclusion proofs.
- Revocation checking of the authority's certificate.
- Running a timestamp authority.
- Timestamps inside the signed statement.

## 6. Dependencies

- SPEC-29 (`SealedPack`, the anchor finding).
- `rfc3161-client` behind the `timestamp` extra, used only by the adapter module.
- Port: `TimestampAuthority`. Adapters: `Rfc3161TimestampAuthority` (an RFC 3161 service over HTTP whose answers are strict DER; answers of at most 1 MiB; the timeout applies per network operation), `RecordedTimestampAuthority` (fake with a failure mode). Planned: none.
- Known limit: some authorities send certificate sets that are not strict DER, which `rfc3161-client` refuses. Their timestamps are reported as unsupported, never as verified.

## 7. Correctness Properties

### Property 1: A timestamp never vouches for other bytes

*For any* pack and any timestamp whose message imprint is not the SHA-256 of
that pack's signature, anchor is failed.

**Validates: §3 Invariants 3, 4; §4 "A timestamp taken for another signature fails"**

### Property 2: Timestamps are additive

*For any* pack, adding or removing timestamps changes no finding other than anchor.

**Validates: §3 Invariants 2, 7; §4 "Adding a timestamp keeps the signature valid"**

## 10. Test Coverage Update

- **Unit** (`tests/unit/run_evidence/test_timestamp.py`): every §4 scenario against a
  timestamp captured from a real authority and replayed; the fake authority's failure mode.
- **Live** (same file, runs when `CEMAF_LIVE_TIMESTAMP=1`): a fresh request to a public
  authority, verified end to end.
- **Conformance vectors**: anchored cases added to `docs/run-evidence/v0.1/vectors.json`.
