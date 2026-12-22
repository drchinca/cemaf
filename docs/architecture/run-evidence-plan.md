# Plan: evidence for every agent run

**Status:** proposed. Nothing on this page is built unless it says so.

**Goal:** any CEMAF run can produce a signed record of what it was given, did and checked. That record
survives crashes and feeds learning. A record is not proof that the output is correct.

**Approach:** connect parts that already exist. CEMAF stays a library: no server, no model training.

## Starting point

- `seal_run()` seals a finished run in one call (CEMAF-038, unreleased). The application has to call it.
- `RunLease` and `FencedCheckpointer` exist in `orchestration/run_lease.py`. No run uses them.
- `SelfImprovementLoop` exists in `improvement/loop.py`. Nothing else in `src/` calls it.
- Each part below updates its spec before its code, and ships as its own PR, split if over 500 lines.

## 1. Evidence without extra application code

- Add an optional evidence service to `RuntimeServices`. When it is supplied with a signer, the executor
  seals every finished, failed, halted or cancelled run.
- If sealing fails, the run's result stands and a named event says why the pack is missing.

## 2. Evidence covers what the agent did

- Add digests of model calls, tool calls and compiled context, taken from the existing `RunLogger` records.
- v0.1 readers reject unknown predicate fields, so this is format v0.2. v0.1 packs must still verify.
- Update both verifiers (Python and JavaScript) and the shared test vectors in the same change.
- Only instrumented calls are logged, so a pack states its coverage and never implies completeness.

## 3. Long runs that survive a crash

- Use `RunLease` and `FencedCheckpointer` in real `run()` and `resume()` calls. Add lease renewal, which
  does not exist today.
- Add a Postgres lease store beside the file store, so a worker on another machine can take over.
- Record each attempt in the pack, so a resumed run does not look like one unbroken run.
- Proof: kill a real worker mid-run. A second worker finishes, and the first can no longer save checkpoints.
- Limit: a tool call interrupted by the crash may run twice unless that tool is idempotent.

## 4. Learning that changes the next run

- Feed finished runs into `SelfImprovementLoop`, with the blueprint used as the "approach".
- Let blueprint selection consult `get_best_strategy()`, which nothing in `src/` calls today.
- Learn only from runs with a sealed pack, and record which lesson influenced a run.
- Keep it opt-in until a comparison with the loop on and off, on held-out tasks, shows a gain. Publish the
  result either way.

## Out of scope

- Agent messaging and the task board ([SPEC-18](../specs/SPEC-18-peer-communication-and-task-board.md)
  phases 2 to 4) and the full [SPEC-17](../specs/SPEC-17-autonomous-context-substrate.md) coordinator.
  Revisit after part 3.

## Open decisions

1. **Licence of the format and verifiers.** The verifier ships under the same terms as CEMAF, which exclude
   named companies. That is likely to limit adoption of the format by others. Proposal: a standard permissive
   licence for the format and verifiers only, with CEMAF's own licence unchanged.
2. **Publishing.** Whether to publish the verifier to PyPI and propose the format to in-toto after part 2.
3. **Order.** Proposed: 1, 2, 3, 4. Part 3 moves first if crash recovery matters more to a real user.

## Done when

- One example run is killed, resumed, sealed and verified offline by both verifiers using only the public key.
- `make check` and CI pass, each security-relevant PR has had an adversarial review, and the README claims
  only what these tests prove.
