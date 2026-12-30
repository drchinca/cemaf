# CEMAF Specs

Specs are the primary artifact. Code, tests, and docs derive from them.

## Enterprise Context Brain — SPEC-00 program

The current spec program turns CEMAF into an **enterprise context brain**:
pull-not-push retrieval, Blueprints as LLM input, long-horizon task awareness,
shared Knowledge Graph, guardian mesh, online-eval halt, cite-or-fail grounding,
self-resolving DAG. Six child specs decompose under one umbrella.

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-00](SPEC-00-enterprise-context-brain.md) | Enterprise Context Brain (umbrella) | — | cross-cutting invariants, glossary, the interceptor seam |
| [SPEC-01](SPEC-01-node-interceptor-pipeline.md) | Node Interceptor Pipeline | SPEC-00 | the chain, decisions, recovery |
| [SPEC-02](SPEC-02-kg-and-datasource-services.md) | KG + DataSource RuntimeServices | SPEC-01 | pull-not-push, KG promotion, enterprise connector protocol |
| [SPEC-03](SPEC-03-blueprint-as-llm-input.md) | Blueprint as LLM Input | SPEC-01 | structured generation; Blueprint replaces English prompts |
| [SPEC-04](SPEC-04-task-state-machine.md) | Long-Horizon Task State Machine | SPEC-01 | TaskContext, pause/resume, prior decisions |
| [SPEC-05](SPEC-05-guardian-mesh.md) | Guardian Mesh | SPEC-01..04 | legitimacy, cite-or-fail, eval-halt, goal-completion, audit |
| [SPEC-06](SPEC-06-self-resolving-dag.md) | Self-Resolving DAG | SPEC-01, SPEC-05 | meta-agents invocable mid-run, bounded recursion |

## ECC-Informed Extensions (SPEC-11..14)

Additive capabilities ported from the ECC harness review (see
`docs/analysis/ECC_ENHANCEMENT_RESEARCH.md`). Each stands alone — not part of the
SPEC-00 umbrella — and ships backward-compatible.

| ID | Title | Owns |
|---|---|---|
| [SPEC-11](SPEC-11-context-security-classification.md) | Context Security Classification | `SecurityLevel` on `ContextPatch`; clearance-gated compilation |
| [SPEC-12](SPEC-12-agent-collision-avoidance.md) | Agent Collision Avoidance | TCAS-style coordination over concurrent `ContextPatch` writes |
| [SPEC-13](SPEC-13-scoped-blueprint-harvest.md) | Scoped Blueprint Harvest | per-project blueprint scoping + PROJECT→GLOBAL promotion |
| [SPEC-14](SPEC-14-session-snapshot-contract.md) | Operator Session Snapshot | `cemaf.session.v1` read-only run snapshot contract |

## Additional Composition And Production Contracts (SPEC-15..17)

These specs extend the public composition and production substrate without
requiring particular storage products.

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-15](SPEC-15-memory-branches.md) | Memory Branches | SPEC-00, SPEC-12 | isolated memory branches and merge-review protocol |
| [SPEC-16](SPEC-16-engine-manifest.md) | Declarative Engine Manifest | SPEC-00 | declarative lowering to the existing composition root |
| [SPEC-17](SPEC-17-autonomous-context-substrate.md) | Production-Grade Autonomous Context Substrate | SPEC-00, 04–06, 11, 14–16 | durable coordinator/authority, context manifests, scheduling, profiles, evidence, and claim gates |

## Peer Collaboration (SPEC-18)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-18](SPEC-18-peer-communication-and-task-board.md) | Peer Communication and Communal Task Board | SPEC-10, 11, 12, 14, 17 | UUID spawn identity, peer messaging tools, optional groups/courts, communal initiatives and history |

## Testing Infrastructure (SPEC-19)

Standalone, dependency-free testing primitives — not part of any numbered
dependency chain above.

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-19](SPEC-19-property-assertions.md) | Property Assertions | none | sticky `always`/`sometimes`/`reachable`/`unreachable` accumulation, closes vacuous-coverage gaps in concurrency tests |

## Node Dispatch (SPEC-20)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-20](SPEC-20-node-resolver-chain.md) | Node Resolver Chain | SPEC-09, SPEC-10 | first-match resolver order; public `RuntimeServices.node_resolvers` registration |

## Durable Execution (SPEC-21)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-21](SPEC-21-checkpoint-resume-outcomes.md) | Checkpoint Resume Keeps Node Outcomes | none | `DAGCheckpoint.unsuccessful_nodes`; resume rebuilds failed-but-continued nodes as failed |

## Composition Root (SPEC-22)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-22](SPEC-22-supplied-services-are-used.md) | Supplied Runtime Services Are Used | none | `ExecutorConfig.enable_moderation` defaults to True, so a supplied moderation pipeline is never a silent no-op |

## Audit (SPEC-23)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-23](SPEC-23-postgres-audit-log.md) | Postgres Audit Log | none | durable `AuditLog` backend, signed-chain verification, tamper detection |

## Events (SPEC-24)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-24](SPEC-24-durable-event-bus.md) | Durable Event Bus Delivery | none | `RedisEventBus` fan-out per subscriber, redelivery, dead-letter stream |

## LLM Testing (SPEC-25)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-25](SPEC-25-recorded-llm-replay.md) | Recorded LLM Replay | none | injectable HTTP transport on `OpenAICompatClient`; captured-once, replayed-in-CI model cassettes |

## Retrieval (SPEC-26)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-26](SPEC-26-honest-offline-embeddings.md) | Honest Offline Embeddings | none | `CharacterHashEmbeddingProvider` as the named, warned-about offline fallback |

## Knowledge (SPEC-27)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-27](SPEC-27-knowledge-ontologies.md) | Knowledge Ontologies | SPEC-02, SPEC-07 | declared classes, properties and relations for a knowledge base; advisory validation on KG writes; typed queries; `cemaf-self` ontology |

## Evidence (SPEC-29, SPEC-30, SPEC-31)

| ID | Title | Depends on | Owns |
|---|---|---|---|
| [SPEC-31](SPEC-31-standalone-verifier.md) | Standalone Run Evidence Verifier | SPEC-29, SPEC-30 | the verifier as a package of its own: Python 3.11+, `cryptography` only, generated from `cemaf.run_evidence` and checked against the vectors |
| [SPEC-30](SPEC-30-run-evidence-timestamps.md) | Run Evidence Timestamps | SPEC-29 | RFC 3161 timestamps over a pack's signature; the `TimestampAuthority` port; the `anchor` finding |
| [SPEC-29](SPEC-29-run-evidence.md) | Run Evidence | SPEC-23 | one signed file per run, checkable offline with a public key: source digests, citation-to-source binding, recorded checks; `cemaf evidence verify` |

## Documentation (SPEC-32)

| Spec | Title | Depends on | Scope |
|---|---|---|---|
| [SPEC-32](SPEC-32-recorded-run-showcase.md) | Recorded Run in the Showcase | SPEC-01a, SPEC-10, SPEC-11, SPEC-29 | a recorded run with a real model in `cemaf-graph.html`, told in plain English; replayed in CI against the current engine |

## Implementation order

Specs depend in number order. PRs flat against `main`, one PR per spec — see
`rules/pr-templates.md` and `rules/git-workflow.md`. Exception: a spec whose
own final section defines implementation phases with independent exit
evidence (SPEC-17 §11, SPEC-18 §11) ships one PR per phase, in phase order,
each still under the `rules/pr-templates.md` size ceiling.

## Standards

Each spec adheres to `rules/spec-driven.md`:

- §1 Context (with mermaid where flow is non-trivial)
- §2 Interface Contract (MDE) — typed protocols and dataclasses
- §3 Invariants (DbC) — EARS-style where naturally state-machine
- §4 Acceptance Criteria (BDD) — Gherkin scenarios
- §5 Out of Scope
- §6 Dependencies
- §7 Correctness Properties — numbered claims citing §3/§4
- §8 Eval Criteria — for any LLM behavior
- §9 Observability Contract — OTel GenAI spans, log events, metrics

## Spec-source drift audits

Last verified 2026-06-12: **all 5 Implemented specs** reference every
class, factory, file path, and test by name. Zero drift across the
implemented surface.

```bash
# SPEC-01a — Interceptor Spine
for f in cemaf/interceptors/{types,protocols,pipeline,gate_eval}.py \
         cemaf/orchestration/results.py \
         tests/unit/interceptors/test_pipeline.py \
         tests/integration/test_interceptor_gate.py; do test -f "src/$f" || test -f "$f"; done
grep -nE "interceptor_pipeline" src/cemaf/orchestration/services.py

# SPEC-07 — Hub & Spoke Knowledge
grep -nE "^(class|def) (LocalSpokeCache|HubKnowledgeGraph|SpokeReadHubWriteKG|create_hub_spoke_kg)\b" \
  src/cemaf/knowledge/hub_spoke.py
grep -nE "enable_hub_spoke_kg" src/cemaf/meta/bootstrap.py
test -f tests/integration/test_hub_spoke_kg.py

# SPEC-08 — Failure-Feedback Loop
grep -rE "^class (AutoHealManager|IterationLoop|FailureSignal|FailureParser|PytestParser|IterationOutcome|IterationReport)\b" src/
test -f tests/integration/test_iteration_sandbox.py

# SPEC-09 — Auction Agent Selection
grep -nE "^class (Capability|Bid|BidContext|CapabilityAdvertiser|AgentSelector|DefaultAgentSelector)\b" \
  src/cemaf/agents/selection.py
test -f src/cemaf/orchestration/resolvers/auction.py
test -f tests/integration/test_agent_auction.py

# SPEC-10 — Agent Council
for f in cemaf/council/{types,protocols,aggregator,council}.py \
         cemaf/orchestration/resolvers/council.py \
         tests/integration/test_agent_council.py; do test -f "src/$f" || test -f "$f"; done
grep -nE "^class CouncilResolver\b" src/cemaf/orchestration/resolvers/council.py
grep -nE "council_aggregator" src/cemaf/orchestration/services.py
grep -nE "rounds: int" src/cemaf/council/types.py   # multi-round deliberation
```

All clean as of the date above. If a spec rename refactor lands,
re-run the matching greps and update the date here. Specs marked
`Reviewed` (00, 01, 02, 03, 04, 05, 06) are design docs without a
matching implementation surface — they're audited separately when
they transition to `Implemented`.

## Cross-doc link audit

Last verified 2026-06-12: **0 broken file links + 0 broken anchor
links across 83 markdown files** (`README.md`, all top-level
user-facing docs, and every `.md` under `docs/`).

Re-run any time with:

```bash
uv run python docs/architecture/scripts/check_doc_links.py
```

Exits non-zero on any broken link, so it's CI-wireable. Skips
external URLs (link rot for `https://...` is a different problem)
and ignores anything inside fenced code blocks or inline code spans
(so Python type annotations like `Agent[GoalT](ABC):` don't trigger
false positives).
