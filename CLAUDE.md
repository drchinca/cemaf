# CEMAF Project Instructions

## Prime Directive (read before generating CEMAF-consuming code)

CEMAF is the execution substrate for context-engineered multi-agent systems —
not a bag of helpers to cherry-pick. Before writing app-level orchestration,
memory, eval, moderation, budget, replay, citation, blueprint, or routing
infrastructure, compose CEMAF's existing module through `RuntimeServices`, a
registry, an interceptor, an event subscriber, or a factory.

Agent-assisted onboarding lives in:

- [`AGENTS.md`](AGENTS.md) — the CEMAF-first checklist (composition rules,
  pre-rewrite questions, verification commands).
- [`docs/agent-assisted-development.md`](docs/agent-assisted-development.md) —
  module-to-requirement matrix and anti-patterns to avoid.
- [`docs/AI_DEVELOPMENT_GUIDE.md`](docs/AI_DEVELOPMENT_GUIDE.md) — dense
  Do/Violation table and integration recipes.
- [`HOW_TO_USE.md`](HOW_TO_USE.md) — Mode A (CEMAF orchestrates) vs Mode B
  (CEMAF as library) integration shapes.

Whole-engine references before starting from a blank file:
`examples/release_engine.py`, `examples/composed_engine.py`,
`tests/integration/test_composed_engine.py`.

## Architecture Overview

CEMAF is a **protocol-first, multi-agent orchestration framework** for context engineering. It has two layers:

> **Target architecture**: SPEC-00..06 (`docs/specs/SPEC-00-enterprise-context-brain.md` and siblings) define the Enterprise Context Brain — the umbrella architecture this codebase is converging toward (interceptor pipeline, datasource registry, blueprint-as-LLM-input, task state machine, guardian mesh, self-resolving DAG). For where each spec concept lands in the codebase and the phased build-out, see [`docs/architecture/spec-module-map.md`](docs/architecture/spec-module-map.md).

**What is built, by spec** (🟢 shipped and wired · 🟡 partly built or not on the runtime path · ⚪ design only). A spec being numbered does not mean it runs — check this table before relying on one.

| Spec | State | What exists |
|---|---|---|
| SPEC-00 Enterprise Context Brain | ⚪ | Umbrella design |
| SPEC-01a Interceptor spine | 🟢 | PRE/POST chain, `GateEvalInterceptor`, RECOVER; online GATE bindings halt the run |
| SPEC-01 Full interceptor pipeline | 🟡 | Only the 01a slice; no `ChainProfile`, HALT routing |
| SPEC-02 KG + datasources | 🟡 | KG, datasource registry, `PullInterceptor`; no concrete datasource adapters |
| SPEC-03 Blueprint as LLM input | 🟡 | `StructuredGenerator` (tested); no node uses it, no `BlueprintInterceptor` |
| SPEC-04 Task state machine | 🟡 | `StateMachine` + SQLite store; nothing in `src/` uses it, no `TaskContext` |
| SPEC-05 Guardian mesh | ⚪ | Only the citation gate exists |
| SPEC-06 Self-resolving DAG | ⚪ | Not built |
| SPEC-07 Hub-and-spoke KG | 🟢 | |
| SPEC-08 Failure-feedback loop | 🟢 | Substrate; the orchestrating loop lives in `iccha_autonomy` |
| SPEC-09 Auction · SPEC-10 Council | 🟢 | |
| SPEC-11 Context security classification | 🟢 | Executor enforces clearance on recall and compilation |
| SPEC-11 Dogfood meta-scheduler | 🟢 | Meta layer only |
| SPEC-12 Collision avoidance | 🟢 | PARALLEL nodes coordinate overlapping child writes by default (§2.4); cross-run coordination is consumer-owned |
| SPEC-13 Scoped blueprint harvest | 🟡 | Project-scoped harvest wired; PROJECT→GLOBAL promotion not called at runtime |
| SPEC-14 Session snapshot | 🟢 | Projection only; no CLI/API exposes it |
| SPEC-15 Memory branches | ⚪ | Not built |
| SPEC-16 Engine manifest | ⚪ | Not built |
| SPEC-17 Autonomous context substrate | 🟡 | Evidence/manifest slice; `RunLease` exists in `orchestration/run_lease.py` but no run uses it; no durable coordinator or authority |
| SPEC-18 Peer communication + task board | 🟡 | Phase 1 per-agent identity; no messaging or board |
| SPEC-19 Property assertions | 🟢 | Test tooling |
| SPEC-20 Node resolver chain | 🟢 | Custom node kinds via `RuntimeServices.node_resolvers` |
| SPEC-21 Checkpoint resume outcomes | 🟢 | Resume keeps failed nodes failed; unique run ids; checkpoints on cancel/halt |
| SPEC-22 Supplied services are used | 🟢 | A supplied moderation pipeline is on by default |
| SPEC-23 Postgres audit log | 🟢 | Tested on real Postgres in CI; per-entry signatures detect an edited row, not a deleted one |
| SPEC-24 Durable event bus | 🟢 | Redis fan-out per subscriber, redelivery, dead-letter stream; tested on real Redis |
| SPEC-25 Recorded LLM replay | 🟢 | A captured Ollama call replays through the real adapter in CI |
| SPEC-26 Honest offline embeddings | 🟢 | Non-semantic embedders are named for what they do and warn once |
| SPEC-27 Knowledge ontologies | 🟢 | Model, YAML/JSON loading, advisory `OntologyKnowledgeGraph`, `CEMAF_SELF_ONTOLOGY`; agent use of ontologies is SPEC-28 |
| SPEC-29 Run evidence | 🟢 | Build, sign and verify a pack offline with only the public key; `cemaf evidence verify`; bridge from `CitationTracker` and gate results. Recorded verdicts are the emitter's claims; `seal_run` seals a finished run in one call; the executor does not do it by itself. A second verifier in JavaScript (`standalone/run-evidence-verifier-js`), written from the spec, passes the 28 vectors that do not need RFC 3161 |
| SPEC-30 Run evidence timestamps | 🟢 | RFC 3161 timestamp over a pack's signature, checked under certificates the caller supplies (`anchor` finding); `cemaf evidence timestamp` and `verify --timestamp-certificates`; tested on a response captured from a real authority. Needs the `timestamp` extra; no transparency log |
| SPEC-31 Standalone verifier | 🟢 | `standalone/run-evidence-verifier/build_package.py` generates a package (Python 3.11+, `cryptography` only) from the verifier modules; CI installs it without CEMAF on 3.11, 3.12 and 3.13 and runs every vector. Not published to any index |
| SPEC-32 Recorded run in the showcase | 🟢 | Docs only: `cemaf-graph.html` plays recorded refund-desk runs; `record_refund_runs.py --check` replays them on the current engine in CI |

CEMAF ships no HTTP API, container image or authentication layer **by design**: it is a library that applications compose (`cemaf-service`, `iccha_autonomy`, `kyi`, `meridiansight`), and each application owns its own server and auth. Do not add one here. The CLI exposes `inspect`, `docs`, `blueprint` and `evidence` (`verify`, `timestamp`) commands, not engine runs.

### Layer 1: Base Framework (the engine)

The base framework provides composable primitives for building multi-agent systems. Every integration point is a `@runtime_checkable` Protocol — bring your own LLM, vector store, memory backend, etc.

```
┌─────────────────────────────────────────────────────────────┐
│                     ORCHESTRATION                            │
│  DAGExecutor → topological sort → node dispatch → context    │
│  ContextNodeExecutor → agent resolution → goal building      │
│  RuntimeServices → ~20 injectable deps, frozen dataclass     │
│  bootstrap.create_executor() → composition root              │
└──────────────┬──────────────────────────────────┬────────────┘
               │                                  │
    ┌──────────▼──────────┐          ┌────────────▼────────────┐
    │   AGENT LAYER       │          │   INFRASTRUCTURE        │
    │                     │          │                         │
    │  Agent[GoalT,       │          │  EventBus (pub/sub)     │
    │    ResultT] protocol│          │  MemoryManager          │
    │  AgentRegistry      │          │    (semantic+episodic)  │
    │  Tool protocol      │          │  ContextCompiler        │
    │  ToolRegistry       │          │    (token budgets)      │
    │  Skill protocol     │          │  EvalPipeline           │
    │                     │          │    (quality police)     │
    │  Built-in agents:   │          │  Resilience             │
    │    Librarian         │          │    (retry+breaker)     │
    │    Researcher        │          │  Observability         │
    │    Summarizer        │          │    (structured logs)   │
    │    Writer            │          │  VectorStore           │
    │    QualityGuard      │          │  LLMClient             │
    └─────────────────────┘          └─────────────────────────┘
```

**Entry point**: `bootstrap.create_executor(agent_registry=, services=) → DAGExecutor`

**Execution flow**: `DAGExecutor.run(dag)` → topological sort → for each node: resolve agent from registry → build goal from input_mapping → `agent.run(goal, context)` → store output in context → next node reads it.

### Layer 2: Self-Hosting Engine (CEMAF's first client)

Opt-in modules where CEMAF uses its own primitives to introspect, audit, and extend itself. No base module imports `meta`, `audit` or `operator` at load time; two lazy edges exist — the CLI's `docs export-okf` command imports `meta.okf`, and RBAC writes `AuditEntry` records when given an `AuditLog`. `knowledge` started here but is now a base dependency: `RuntimeServices.knowledge_graph` (SPEC-02/07) makes orchestration, agents, collision and interceptors import its `KnowledgeGraph` protocol.

```
┌─────────────────────────────────────────────────────────────┐
│                  SELF-HOSTING LAYER                           │
│                                                              │
│  meta/              audit/              operator/             │
│  ├─ agents.py       ├─ subscriber.py    └─ snapshot.py       │
│  │  MetaArchitect   │  EventBusAudit       cemaf.session.v1   │
│  │  MetaSynthesizer │  Log → AuditEntry                       │
│  │  MetaAuditor     ├─ trail.py                               │
│  │  MetaKG Agent    │  quality trends                         │
│  ├─ tools.py        │  z-score anomaly                        │
│  │  Introspect      │  detection                              │
│  │  GenerateDAG     ├─ protocols.py                           │
│  │  TraceAnalyzer   │  AuditLog,                              │
│  │  KGTool          │  AuditTrail                             │
│  ├─ dags.py         └──────────┬───────────                   │
│  │  self_audit                 │                              │
│  │  feature_synth              │ consumes (base imports these │
│  │  kg_refresh                 │ only lazily: CLI, RBAC)      │
│  ├─ bootstrap.py               ▼                              │
│  │  create_meta_   ┌──────────────────────┐                   │
│  │  executor()     │   BASE FRAMEWORK     │                   │
│  └─ registry.py    │   (Layer 1, incl.    │                   │
│                    │    knowledge/)       │                   │
│                    └──────────────────────┘
└─────────────────────────────────────────────────────────────┘
```

**Entry point**: `meta.bootstrap.create_meta_executor()` — wraps `create_executor()`, auto-creates audit system from EventBus, KG from MemoryManager, and registers available meta-agents/tools from `RuntimeServices` plus `MetaServices`.

**How it works**: Meta-agents are standard `Agent[GoalT, ResultT]` implementations. They use meta-tools (standard `Tool` ABC) to interact with CEMAF internals. Everything runs through the same `DAGExecutor` — no special execution paths.

| Meta-Agent | What It Does | Tools It Uses |
|-----------|-------------|--------------|
| `MetaArchitect` | Builds a DAG from every registered agent, ordered by tool-safety flags; the feature description only names the DAG (no LLM planning yet) | IntrospectRegistryTool, GenerateDAGTool |
| `MetaSpecifier` | Authors OpenSpec proposals and validates them through the OpenSpec bridge | OpenSpec tool surface when runtime is configured |
| `MetaSynthesizer` | Generates CEMAF agent Python source from templates | None (template-based) |
| `MetaAuditor` | Analyzes execution traces for quality/anomalies | TraceAnalyzerTool |
| `MetaKnowledgeGraph` | Queries/refreshes the entity knowledge graph | KnowledgeGraphTool |
| `MetaScaffolder` | Emits runnable CEMAF app skeletons from specs and generated agents | None (renderer/file writer) |

| Pre-built DAG | Flow | Purpose |
|--------------|------|---------|
| `self_audit` | MetaAuditor → audit_report | Audit recent execution quality |
| `feature_synthesis` | MetaArchitect → MetaSynthesizer | Design + generate new agent |
| `knowledge_refresh` | MetaAuditor → MetaKnowledgeGraph | Extract execution data into KG |
| `self_spec` | MetaSpecifier → MetaAuditor | Author, validate, and audit an OpenSpec proposal |
| `app_synthesis` | MetaSpecifier → MetaArchitect → MetaSynthesizer → MetaScaffolder | Turn a feature description into a runnable CEMAF app skeleton |

## Testing Discipline

**CRITICAL**: Every feature requires THREE levels of testing:

1. **Contract tests (TDD)** — Define interfaces/protocols first, write 2-3 contract tests before implementing
2. **Unit tests** — Test each module in isolation with mocks/fakes
3. **Integration tests** — Test actual wiring between modules to verify they work together end-to-end

### Integration Testing Rules

- Unit tests alone are insufficient. If module A produces output that module B consumes, there MUST be an integration test that wires A → B with real implementations (not mocks)
- Integration tests live in `tests/integration/` mirroring the module pairs they test (e.g., `tests/integration/test_memory_context.py`)
- When adding a bridge, adapter, or cross-module factory, the PR is NOT complete until integration tests prove the seam works
- A `to_*()` bridge method without a test that actually feeds its output into the target system is a dead-end seam, not an integration

### Examples of Required Integration Tests

| Feature | Integration Test |
|---------|-----------------|
| SemanticMemoryStore | Memory store + VectorStore + EmbeddingProvider wired together, store and search round-trip |
| CompactedMemory.to_context_source() | Compact memory items → feed into ContextCompiler → verify compiled output |
| SessionManager lifecycle | Bootstrap → ingest → compact → verify context sources are usable |
| MemoryManager + EventBus | Remember items → verify events actually published and receivable |
| TieredMemoryStore → ContextProvider | Store with tiers → progressive_search → verify tiered results usable as context sources |
| ExtractionPipeline → MemoryStore | Run extraction on session data → verify promoted items land in persistent store |
| ResilientLLMClient | Wire retry + circuit breaker + rate limiter → verify call survives transient failures |
| StructuredLogger | Log with context → verify JSON lines output with correct fields |
| Deduplicator → MemoryStore | Store item → store near-duplicate → verify dedup resolution (skip/merge) |
| SqliteMemoryStore | set → get → list_by_scope → cleanup_expired round-trip with real SQLite |
| Self-Audit DAG | create_meta_executor → DAGExecutor.run(self_audit_dag) → verify audit report in final_context |
| Feature Synthesis | ArchitectAgent → AgentSynthesizer chaining → verify generated code passes ast.parse() |
| Knowledge Refresh | MetaAuditor → KnowledgeGraphAgent → verify both outputs propagate through context |
| Quality Degradation | Seed good + bad scores → run self_audit_dag → verify anomaly detected in report |
| Registry Introspection | MetaArchitect discovers meta-agents → includes them in generated DAG |
| Hub & Spoke KG | HubKnowledgeGraph over real MemoryBackedKnowledgeGraph + real EventBus → write → spoke evicts → re-read returns fresh value (`test_hub_spoke_kg.py`) |
| Failure-Feedback Loop | IterationLoop + real ShellSandbox + RunTestsSkill → fail-then-pass fixture → verify re-attempt converges (`test_iteration_sandbox.py`) |
| Auction Agent Selection | Real registry + DefaultAgentSelector + executor + BudgetGuard → two WRITE agents compete → low-load winner runs, recorded in metadata; static node unaffected (`test_agent_auction.py`) |
| Agent Council | Real council members + executor + DefaultVoteAggregator → deliberate → vote → winning choice becomes NodeResult.output (steers DAG); no-decision = success+empty; full DAGExecutor.run (`test_agent_council.py`) |
| Blueprint Harvest | `create_blueprint_harvester()` + real EventBus → high-scoring run distilled into a reusable blueprint, discoverable by `library.search` (`test_blueprint_harvest_factory.py`) |
| Composed Engine | ONE DAG run threads council → auction → agent → online-eval → harvest through one composition root (`test_composed_engine.py`); `examples/composed_engine.py` is the runnable canonical "whole engine" demo |
| Interceptor GATE | GateEvalInterceptor (POST) on a real 2-node DAG: short output fails the gate → downstream never runs; long output passes; empty pipeline = no-op; gate-reject doesn't burn retries (`test_interceptor_gate.py`) |
| NodeResolver dispatch | execute_node dispatches via the resolver chain (council/auction/static, first-match wins); a custom resolver registered ahead of the built-ins handles its node and short-circuits — adding a node 'kind' is registering a resolver, not a new `if`-branch (`test_resolver_chain.py`) |
| Ontology KG | OntologyKnowledgeGraph over a real MemoryBackedKnowledgeGraph + real InMemoryEventBus → bad writes still land, one violation per broken rule recorded and published, cardinality skips rewrites, hidden endpoints report "not found or not visible", entities_of_class includes subclasses (`test_ontology_knowledge_graph.py`) |

## Pattern Reference

### Protocol-First Design

All integration points are `@runtime_checkable` Protocol classes. Implementations are structural (no inheritance required). This enables BYO-X: bring your own embedding provider, LLM client, memory store, etc.

```python
@runtime_checkable
class MemoryDeduplicator(Protocol):
    async def find_duplicates(self, candidate: MemoryItem, *, threshold: float = 0.85) -> tuple[DuplicateMatch, ...]: ...
    async def resolve(self, candidate: MemoryItem, matches: tuple[DuplicateMatch, ...]) -> DeduplicationResult: ...
```

### Factory Pattern

Every module exposes `create_*()` factories with optional dependencies and sensible defaults. Config-from-env variants read `CEMAF_*` environment variables.

```python
manager = create_memory_manager(memory_store=SqliteMemoryStore(db_path="prod.db"))
client = create_resilient_client(client=anthropic_client, metrics=prometheus)
```

### RuntimeServices

Frozen dataclass bundling all optional runtime dependencies. Injected into `ContextNodeExecutor` and `DAGExecutor`.

| Group | Field | Type |
|-------|-------|------|
| Observability | `run_logger` | `RunLogger \| None` |
| Observability | `event_bus` | `EventBus \| None` |
| Observability | `health_monitor` | `HealthMonitor \| None` |
| Observability | `budget_guard` | `BudgetGuard \| None` |
| Observability | `tracer` | `Tracer \| None` |
| Quality | `online_eval_pipeline` | `OnlineEvalPipeline \| None` |
| Quality | `quality_police` | `QualityPolice \| None` |
| Memory | `memory_manager` | `MemoryManager \| None` |
| Memory | `session_manager` | `SessionManager \| None` |
| Content Safety | `moderation_pipeline` | `ModerationPipeline \| None` |
| Context | `context_compiler` | `ContextCompiler \| None` |
| Context | `token_budget` | `TokenBudget \| None` |
| Context | `domain_context` | `DomainContext \| None` |
| LLM + Retrieval | `llm_client` | `LLMClient \| None` |
| LLM + Retrieval | `vector_store` | `VectorStore \| None` |
| Knowledge (SPEC-02/07) | `knowledge_graph` | `KnowledgeGraph \| None` |
| Agent selection (SPEC-09) | `agent_selector` | `AgentSelector \| None` |
| Council (SPEC-10) | `council_aggregator` | `VoteAggregator \| None` |
| Interceptors (SPEC-01a) | `interceptor_pipeline` | `InterceptorPipeline \| None` |
| Interceptors (SPEC-01a) | `max_recovery_attempts` | `int` (default 2 — RECOVER budget) |
| Blueprints | `blueprint_library` | `BlueprintLibrary \| None` |
| Blueprints | `blueprint_selector` | `BlueprintSelectorHook \| None` |
| Recovery | `auto_heal_manager` | `AutoHealManager \| None` |

### Result Pattern

`Result[T]` wraps success/failure without exceptions. Used across tool execution and eval returns.

```python
return Result.ok(data=eval_result.to_dict())
return Result.fail(error="Rate limit exceeded")
```

### Event-Driven Architecture

`EventBus` pub/sub with typed `EventType` enum. Components subscribe to events (TASK_COMPLETED, EVAL_COMPLETED, QUALITY_ALERT, MEMORY_EXTRACTED) and react asynchronously.

### Data Conventions

- All value objects: `@dataclass(frozen=True, slots=True)` or `frozen=True`
- IDs: `NewType` wrappers (`AgentID`, `ToolID`, `TokenCount`, `Confidence`)
- Timestamps: `utc_now()` from `core.utils`, never `datetime.now()`
- Configs: Pydantic `BaseModel` with `model_config = {"frozen": True}`

## Module Map

### Core (types, patterns, utilities)

| Module | Purpose | Key Files |
|--------|---------|-----------|
| `core` | Domain types, enums, Result[T], utc_now(), generate_id() | `types.py`, `enums.py`, `result.py`, `utils.py` |
| `config` | Settings, env loading, provider registry | `protocols.py`, `factories.py` |

### Agent System (who does the work)

| Module | Purpose | Key Files |
|--------|---------|-----------|
| `agents` | Agent[GoalT, ResultT] ABC, AgentRegistry, built-in agents (Librarian/Researcher/Summarizer/Writer), opt-in auction selection (SPEC-09) | `base.py`, `registry.py`, `context_agents.py`, `selection.py` |
| `council` | Deliberative multi-agent decisions (SPEC-10) — N members vote, pluggable VoteAggregator (majority/weighted/quorum/unanimous), ballot provenance | `council.py`, `aggregator.py`, `protocols.py`, `types.py` |
| `skills` | Skill protocol + built-in kits. `skills/coding/` is the polyglot file/shell/test kit a coding loop calls | `base.py`, `protocols.py`, `coding/` |
| `tools` | Tool ABC, ToolSchema, ToolRegistry, @tool decorator | `base.py`, `registry.py` |
| `sandbox` | `ShellSandbox` — cwd-confined, time/output-bounded, env-scrubbed, network-screened subprocess execution (the polyglot substrate) | `shell.py` |
| `state` | `StateMachine` FSM primitive — domain-neutral state + transition modelling | `fsm.py` |

> **Substrate, not application.** `sandbox` + `skills/coding` are generic capabilities — they execute commands and manipulate files inside a confined workspace, but they do not decide *what* to build. Spec→code orchestration (the agent loop that reads a spec and drives these skills until tests pass) lives in the `iccha_autonomy` control plane, which depends on CEMAF. Keep that boundary: CEMAF stays domain- and task-agnostic.

### Orchestration (how work gets coordinated)

| Module | Purpose | Key Files |
|--------|---------|-----------|
| `orchestration` | DAGExecutor, ContextNodeExecutor, RuntimeServices, node handlers, NodeResult/ExecutionResult (results.py), NodeResolver dispatch chain (resolvers/ — council/auction/static, first-match wins; replaces the old bespoke if-branches in execute_node) | `executor.py`, `context_node_executor.py`, `services.py`, `dag.py`, `results.py`, `resolvers/` |
| `interceptors` | The spine (SPEC-01a) — PRE→execute→POST chain every AGENT node passes through; GateEvalInterceptor makes a quality gate genuinely block downstream | `pipeline.py`, `protocols.py`, `gate_eval.py`, `types.py` |
| `collision` | TCAS-style coordination (SPEC-12) — detect overlapping concurrent writes to context paths, resolve deterministically (lower-priority steers, higher holds). Pure-math risk + run-scoped coordinator | `risk.py`, `protocols.py`, `coordinator.py`, `factories.py` |
| `blueprint` | Semantic blueprint definitions for structured generation + the harvest flywheel (learn reusable blueprints from high-scoring runs via `create_blueprint_harvester()`); project-scoped harvest + PROJECT→GLOBAL promotion (SPEC-13) prevents cross-project contamination | `core.py`, `parser.py`, `library.py`, `harvest.py`, `harvest_defaults.py`, `factories.py` |
| `scheduler` | Task scheduling | `base.py`, `protocols.py` |

### Context Engineering (what agents know)

| Module | Purpose | Key Files |
|--------|---------|-----------|
| `context` | Immutable Context, ContextCompiler, token budgets, patches (provenance), `SecurityLevel` classification + clearance-gated compilation (SPEC-11) | `context.py`, `compiler.py`, `budget.py`, `patch.py`, `source.py` |
| `memory` | Semantic + episodic memory, tiered storage, dedup, extraction, session | `base.py`, `manager.py`, `semantic.py`, `session.py`, `sqlite_store.py` |
| `retrieval` | VectorStore, EmbeddingProvider protocols | `protocols.py`, `memory_store.py` |
| `rlm` | Recursive Language Model — divide-and-conquer large context queries | `base.py`, `protocols.py` |
| `knowledge` | Knowledge graph — entities/relations backed by MemoryManager; hub-and-spoke caching (SPEC-07); ontologies with advisory write checks (SPEC-27). A base dependency via `RuntimeServices.knowledge_graph` | `graph.py`, `protocols.py`, `models.py`, `hub_spoke.py`, `ontology.py`, `ontology_graph.py` |

### LLM Integration (talking to models)

| Module | Purpose | Key Files |
|--------|---------|-----------|
| `llm` | LLMClient protocol, Anthropic / OpenAI-compat / Ollama adapters, resilient wrapper, complexity-based ModelRouter | `protocols.py`, `anthropic.py`, `openai_compat.py`, `ollama.py`, `resilient.py`, `model_router.py`, `factories.py` |
| `mcp` | Model Context Protocol bridges and adapter | `bridges/`, `adapter.py` |
| `generation` | Content generation strategies | `base.py`, `protocols.py` |
| `streaming` | Streaming response handling | `base.py`, `protocols.py` |

### Quality & Safety (keeping things correct)

| Module | Purpose | Key Files |
|--------|---------|-----------|
| `evals` | Evaluation framework — deterministic, semantic, LLM judge, online pipeline, QualityPolice | `protocols.py`, `hierarchy.py`, `online.py`, `police.py`, `tools.py` |
| `iteration` | Failure-feedback loop (SPEC-08) — pytest/ruff/mypy parsers → `FailureSignal` → bounded `IterationLoop` re-attempts. Per-task substrate, not a RuntimeService | `loop.py`, `parsers.py`, `protocols.py`, `types.py` |
| `moderation` | Content safety pipeline | `pipeline.py`, `protocols.py` |
| `validation` | Input/output validation | `base.py`, `protocols.py` |
| `citation` | Source citation tracking | `base.py`, `tracker.py` |
| `properties` (SPEC-19) | Sticky `always`/`sometimes`/`reachable`/`unreachable` test properties — accumulate by message, checked at teardown via the `property_tracker` pytest fixture; closes vacuous-coverage gaps in concurrency tests | `tracker.py` |

### Infrastructure (operational concerns)

| Module | Purpose | Key Files |
|--------|---------|-----------|
| `events` | EventBus pub/sub with typed EventType enum | `protocols.py`, `bus.py` |
| `observability` | StructuredLogger (JSON lines), PrometheusMetrics, health, run logger | `protocols.py`, `structured.py`, `prometheus_metrics.py` |
| `resilience` | Retry, circuit breaker, rate limiter | `retry.py`, `circuit_breaker.py`, `rate_limiter.py` |
| `persistence` | Run/entity persistence | `entities.py`, `protocols.py` |
| `cache` | Result caching with TTL | `base.py`, `protocols.py` |
| `replay` | Execution replay and debugging | `base.py`, `protocols.py` |
| `run_evidence` (SPEC-29) | One signed file per run: source digests, citation-to-source byte spans, recorded check verdicts, in an in-toto statement inside a DSSE envelope, plus an offline verifier whose findings are verified, failed or not checked. The pack holds digests, never content | `pack.py`, `verify.py`, `timestamp.py`, `from_run.py`, `command.py`, `format.py`, `reading.py`, `envelope.py` |
| `ingestion` | Data ingestion pipelines | `base.py`, `protocols.py` |

### Self-Hosting Layer (CEMAF introspects itself)

These modules are **opt-in consumers** of the base framework. No base module imports them at load time (see the two lazy edges in Layer 2 above).

| Module | Purpose | Key Files |
|--------|---------|-----------|
| `audit` | Structured audit trail — EventBus subscriber → AuditEntry, quality trend, z-score anomaly detection | `subscriber.py`, `trail.py`, `protocols.py`, `models.py` |
| `meta` | Self-hosting agents, tools, DAGs, and bootstrap | `agents.py`, `tools.py`, `dags.py`, `bootstrap.py`, `registry.py` |
| `operator` | Operator plane (SPEC-14) — versioned read-only run snapshots (`cemaf.session.v1`) projected from RunRecord/ExecutionResult; sits above observability + orchestration | `snapshot.py` |
