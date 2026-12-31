---
title: Recorded Run in the Showcase
spec_id: SPEC-32
status: Implemented
last_reviewed: 2026-12-29
owner: drchinca
parent: none
depends_on: [SPEC-01a, SPEC-10, SPEC-11, SPEC-29]
---

# SPEC-32: Recorded Run in the Showcase

## 1. Context

The DAG process tab shows seven recorded runs as event rows and one animated
double DAG with example timings. Engineers can read both. A visitor who does not
code cannot tell what the agents were asked, what they answered or what CEMAF
changed. This spec adds a recorded run with a real model to the same page, exact to
the word and the millisecond. The hero, the seven runs, the double DAG and the
module graph stay.

```mermaid
flowchart LR
  email --> council[3 reviewers vote] --> vote{vote}
  vote -->|refund| wr[refund writer] --> gate[rule check]
  vote -->|decline| wd[decline writer] --> gate
  gate -->|passes| outbox
  gate -->|fails, up to 3 tries| wr
```

## 2. Interface Contract (MDE)

```bash
record_refund_runs.py --record   # needs Ollama; writes traces/refund-desk.json, then inlines it
record_refund_runs.py --record-unprotected   # needs Ollama; records only the right side of the race
record_refund_runs.py --record-repeats       # needs Ollama; records only the unprotected repeats
record_refund_runs.py --inline   # rewrites the LIVE_RUNS block from traces/refund-desk.json
record_refund_runs.py --check    # no model: replays the recorded answers through today's engine
```

```text
LIVE_RUNS = { cemaf: str, model: str, clearance: {case: {internal: [key], confidential: [key]}}, runs: [Run], unprotected: [Run],
              repeats: [{ id, seed, sent, sent_checks }] }
Run   = { id, case, order_file, policy, status, run_id, started, total_ms, events: [Entry],
          sent: str | null, prompts_checked: int, card_in_prompts: bool, evidence: Evidence | absent }
Entry = { t: ms, kind: str, origin: "engine" | "recorder", data: object }
```

`origin: "engine"` entries are the `EventBus` payloads unchanged. `origin: "recorder"`
entries are written by the demo's agents and rules: `model.asked`, `model.answered`,
`writer.context`, `gate.checked`, `outbox.saved`.

## 3. Invariants (DbC)

1. Every time, prompt, answer, vote and verdict on screen SHALL come from `LIVE_RUNS`,
   and each log entry SHALL name its origin: the engine or the demo's own code.
2. The inlined `LIVE_RUNS` SHALL equal `traces/refund-desk.json`.
3. `WHEN the recorded answers are replayed through the current engine, THE System SHALL produce the same entry kinds, statuses and sent replies.`
4. A full card number SHALL NOT appear in the recording or the page.
5. `WHEN a run fails its rule check three times, THE System SHALL send nothing.`
6. The double DAG SHALL be labelled as an illustration with example timings.
7. The page SHALL work from `file://` with no network, and at 390 px width.
8. The race SHALL come first and the double DAG next, with one set of break buttons and its player on the diagram.
9. A card SHALL look finished only when its step has ended, and SHALL NOT flicker while the run plays.
10. Costs, tokens, bids and scores in the double DAG SHALL be computed from one model, so no two places disagree.
11. `WHEN a break is on, THE System SHALL show its effect on the cards, the counters, the superpowers board and the output.`
12. Each superpower SHALL name a source file that exists, and SHALL light only when the run reaches it.
13. The race SHALL compare runs that differ only in the rule gate and the clearance limit: same customers, agents,
    prompts, model and seed, with no planted mistake.
14. The race SHALL show both outcomes as recorded, including when the unprotected side does well.
15. An unprotected `Run` SHALL carry `prompts_with_card` and `sent_checks`, the shop's rules applied to what was sent.
16. The race SHALL state how often the unprotected side broke a rule across `repeats`, and how often a made-up amount recurred.

## 4. Acceptance Criteria (BDD)

```gherkin
Feature: Recorded run in the showcase

  Scenario: A draft is corrected
    Given Maya's order file says $48.00
    When the first draft leaves out the order number
    Then the rule check sends it back with the reason
    And the second draft is sent

  Scenario: A made-up price is blocked
    Given Priya's order file has no price
    When three drafts fail the rule check
    Then the run is recorded as failed
    And nothing is sent

  Scenario: The card number is held back
    Given the card is CONFIDENTIAL and the executor is cleared for INTERNAL
    When the writer's context is assembled
    Then it holds the order file and the policy only

  Scenario: A sealed run is altered
    Given Maya's run is sealed
    When $48.00 becomes $84.00 in the reply
    Then the verifier reports the output finding as failed

  Scenario: Context engineering is off
    Given the double DAG with a $0.015 budget
    When every source is sent to the council and the writer
    Then spend passes the budget at the writer
    And the budget guard stops the run before the next step
    And nothing is published

  Scenario: The same customer without protections
    Given the rule gate is off and the agents are cleared for CONFIDENTIAL
    When Maya's email goes through the same agents and model
    Then the first draft is sent as written
    And the card number is in the writer's request

  Scenario: The engine changes behaviour
    Given a recording made with an earlier engine
    When --check replays it and an entry kind differs
    Then it exits 1 and names the run
```

## 4b. Example Payloads & Mutations

Synthetic example: invented customer, shapes from `Event` (`src/cemaf/events/protocols.py`)
and `VerificationReport.to_dict` (`src/cemaf/run_evidence/verify.py`).

Input, and what the writer receives:

```json
{"email": "The blanket came with a hole in it. Please refund me and tell me exactly how much I'm getting back. Priya",
 "on_file": {"order_file": "INTERNAL", "refund_policy": "INTERNAL", "card_on_file": "CONFIDENTIAL"},
 "given_to_writer": ["order_file", "refund_policy"]}
```

Stored entry when the third draft fails, and the outcome (`sent` stays `null`):

```json
{"kind": "gate.checked", "origin": "recorder", "data": {"passed": false, "rules": [{"rule": "Mentions no amount that isn't in the order file", "ok": false}]}}
{"status": "failed", "sent": null}
```

Altered reply, `$48.00` to `$84.00`. The sealed pack itself does not change:

```json
{"trusted": false, "findings": [{"check": "output", "status": "failed", "detail": "supplied output does not match the subject digest"}]}
```

## 5. Out of Scope

- Running CEMAF from the page, or sending real email.
- Changes under `src/cemaf/`.
- Replacing the seven recorded steps or the double DAG.

## 6. Dependencies

- SPEC-01a gate with RECOVER, SPEC-10 council, SPEC-11 clearance, SPEC-29 run evidence.
- Ollama, for `--record` only.

## 10. Test Coverage

| Entry | Test |
|---|---|
| §3.2, §3.4, §3.6 | `tests/unit/architecture/test_recorded_run.py` reads the page and the recording |
| §3.3, §3.5, §4 | `tests/unit/architecture/test_refund_recorder.py` replays captured answers through the real `DAGExecutor` |
| §4 sealed run | `test_recorded_run.py`: real `verify_run_evidence` on the recorded pack |
| CI drift | `record_refund_runs.py --check` in the docs job and `make audit-all` |
