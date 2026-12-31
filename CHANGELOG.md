# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [4.4.1] - 2026-12-31

Run records, the audit log, citations and patch history are now accurate when a run is cancelled, a write fails or
data is edited later. One call seals a finished run as evidence, and the architecture page races recorded runs with
and without CEMAF's protections. **The license changes from MIT to MITNC-1.0 with additional terms.**

### Added

- `docs/architecture/cemaf-graph.html` opens with a race: the same customer, agents and model with CEMAF's gate and
  clearance on and off, from recorded runs, with the failure rate over 18 repeats (CEMAF-050).
- A superpowers board in `docs/architecture/cemaf-graph.html` lights up with the double DAG, and each break now changes
  the cards, counters and output. Costs, bids and scores come from one model (CEMAF-050).
- The double DAG in `docs/architecture/cemaf-graph.html` leads the DAG process tab, with larger cards, its player on the
  diagram and one set of break buttons. Finished cards no longer flicker (CEMAF-050).
- `docs/architecture/cemaf-graph.html` plays three recorded refund-desk runs in plain English: every vote, prompt, draft and
  rule check, and what was blocked (CEMAF-050).
- `cemaf.run_evidence.from_run.seal_run`: one call seals a finished run into a run evidence pack. It binds the
  tracked citations to the retrieved bytes, records the gate outcome of every node (a rejection always, an
  acceptance when the gate is named) and the digest of the output (CEMAF-038).

### Changed

- MIT + NO CLAUDE (MITNC-1.0) with additional terms replaces MIT for this version.
  It excludes Anthropic and OpenAI,
  bars other AI labs from training on covered material, and preserves independent users’ choice of
  tools. Both Python distributions carry the new terms (CEMAF-048).

### Fixed

- A run that is cancelled mid-node now leaves a closed run record with `success=False` and an error. It used to
  leave the record open, with `success=True` and no completion time (CEMAF-039).
- A run record no longer says a run succeeded before it has ended: `RunRecord.success` starts `False`, and a
  record loaded without a `success` field is not a success (CEMAF-039).
- When a subscriber raises on `dag.completed`, the run result and the run record now agree that the run failed.
  The record used to say success while `run()` raised `RuntimeError: No run in progress` (CEMAF-039).
- `AsyncEventBus` logs a failing handler when no `on_error` callback is set; the failure used to vanish
  (CEMAF-039).
- README and `docs/self-hosting.md` no longer claim OpenTelemetry GenAI attribute names (`gen_ai.*`); the code
  emits its own names (`LLMCall` fields, `cemaf.llm.*` metrics, `cemaf.dag.run` spans) (CEMAF-040).
- Audit entries for a node now name the agent or tool that ran it. The node event carried no `agent_id`, so
  every `node.executed` entry was attributed to `system` (CEMAF-041).
- A recorded `ContextPatch` and an `AuditEntry` keep their own copy of the value, payload and metadata they
  were given. Changing the caller's object afterwards used to rewrite `patch_history` and the audit entry
  (CEMAF-042).
- The citation membership gate fails on output it cannot inspect (a `model_dump()` that raises used to count
  as "no citations" and pass), checks the `[SOURCE: id]` tags CEMAF's own prompts ask for, and says "no citations
  found" instead of "all cited sources known" when nothing was cited (CEMAF-043).
- Citation events and access-denied audit writes are no longer dropped silently: the publish task is kept, a
  failure is logged, and emitting a citation event with no running event loop logs a warning (CEMAF-044).
- Signed audit entries cover the actor (when one is set), and the Postgres audit log stores it in a new nullable
  `actor` column. Entries signed before this change still verify (CEMAF-045).
- `PostgresAuditLog.verify_chain` verifies each row under the key its `signer_key_id` names and requires the
  `ed25519` algorithm label, so a relabelled row fails. A damaged actor or a payload edited to a non-object fails
  verification instead of raising or passing (CEMAF-045).
- The signed form of an entry is the one it keeps through a database round trip: the timestamp is signed in UTC,
  and floats that JSONB stores differently (`1e20`, `-0.0`) are signed as they come back. Such entries used to
  fail verification with no tampering. Values with no single JSON form raise `UnsignablePayload` (CEMAF-045).
- Appending an entry whose id is already stored with different content, or with a different signature, raises
  `AuditEntryConflict`. The same entry again remains a no-op (CEMAF-045).
- `PostgresAuditLog` runs no DDL when the table is already complete, so a role with only INSERT and SELECT can
  use it and start-up no longer waits on open readers; creating or upgrading the table is serialised across
  instances (CEMAF-045).

## [4.4.0] - 2026-12-01

Run evidence: one signed file per agent run that anyone can check offline with a public key, with third-party
timestamps, 34 conformance vectors, a verifier that installs on its own for Python 3.11+, and a second verifier in
JavaScript. README claims about citation, audit and replay now state what the code does.

### Added

- `cemaf.run_evidence` (SPEC-29): `RunEvidencePack` records the digests of the sources a run was given, the byte
  span each citation points to and the verdicts of the checks you ran, then `seal(signer=)` signs them into one
  file (an in-toto statement in a DSSE envelope, Ed25519). The pack holds digests, never content (CEMAF-024).
- Run evidence packs are read strictly (SPEC-29): `read_statement` refuses duplicate keys, floats, lone
  surrogates, unknown or missing predicate fields, repeated ids, out-of-range spans and timestamps that are not a
  real UTC second. The envelope refuses base64 with stray bits and public keys that are invalid or small-order,
  under which any signature could be forged. `seal()` reads its own statement back before signing (CEMAF-026).
- `verify_run_evidence` (SPEC-29): checks a pack offline with only the public key. Each finding is `verified`,
  `failed` or `not_checked`; an edited, trimmed or re-ordered pack fails, bytes that differ from a recorded source
  fail, and nothing about the content is reported as verified unless the signature verified (CEMAF-025).
- `cemaf evidence verify PACK --public-key KEY [--source ID=FILE] [--output FILE] [--json]`: the same check from
  the command line; exit 0 trusted, 1 not trusted, 2 a file could not be read (CEMAF-027).
- `cemaf.run_evidence.from_run`: `add_tracked_citations` binds the citations a `CitationTracker` holds to the bytes
  that were retrieved (`retrieved_content`), and `record_gate_results` records the outcome of the gates you name
  for a node: a rejection, a pass, or not run (CEMAF-027).
- `Citation.source_digest`: the SHA-256 of the retrieved content, filled by `Citation.from_search_result`
  (CEMAF-027).
- Run evidence conformance vectors (`docs/run-evidence/v0.1/vectors.json`): 34 packs with the findings any
  verifier must report, so an implementation in another language can show it agrees (CEMAF-029).
- Run evidence timestamps (SPEC-30): `add_timestamp(pack=, authority=)` stores an RFC 3161 timestamp over the
  pack's signature, and `verify_run_evidence(timestamp_certificates=, max_timestamp_delay=)` reports it in the
  `anchor` finding, so a pack signed later cannot pass for one signed at the time of the run. Only a digest of the
  signature is sent to the authority. Needs the new `timestamp` extra (`rfc3161-client`) (CEMAF-030).
- `cemaf evidence timestamp PACK --authority URL [--out FILE]` adds a timestamp from the command line, and
  `cemaf evidence verify` gains `--timestamp-certificates` and `--max-timestamp-delay`. The conformance vectors
  grow to 34 with seven timestamp cases built on a timestamp recorded from a real authority (CEMAF-032).
- Standalone verifier (SPEC-31): `standalone/run-evidence-verifier/build_package.py` writes an installable
  `run-evidence-verifier` project (Python 3.11+, `cryptography` only) from the verifier modules, with a
  `run-evidence` command. CI installs it without CEMAF on Python 3.11, 3.12 and 3.13 and runs every conformance
  vector (CEMAF-033).
- A second run evidence verifier in JavaScript (`standalone/run-evidence-verifier-js`, Node 20+, no
  dependencies), written from SPEC-29. It passes the 28 conformance vectors that do not need RFC 3161, and a test
  requires it to report the same findings as the Python verifier on 750 mutated packs. Vectors now carry a
  `requires` list (CEMAF-035).
- Run evidence is defined in `docs/run-evidence/definition.md` (six testable properties and what the record does
  not show), and its predicate is written up in the layout in-toto uses, in
  `docs/run-evidence/v0.1/predicate.md` (CEMAF-036).

### Changed

- README, `docs/replay.md` and the Postgres audit log docstrings now state what the code does: the citation gate
  checks that a cited source was retrieved (not that it supports the sentence), audit signatures detect an edited
  entry but not a deleted one, replay re-applies recorded context changes without re-issuing model calls, the
  event stream needs an `EventBus`, and the cost comparison no longer claims a saving over a hand-optimized loop (CEMAF-022).

## [4.3.0] - 2026-12-01

Model-agnostic fixes found while benchmarking several models through CEMAF, a Gemini thinking budget, and a
content-addressed Google Cloud Storage artifact store.

### Fixed

- Claude client (`cemaf.llm.anthropic`): `temperature` is sent only when the caller sets it, so current Claude
  models, which refuse a non-default sampling value, accept the default config (CEMAF-020).
- Claude client: an `LLMConfig.response_schema` now becomes Anthropic structured output (`output_config.format`,
  JSON schema with enums kept), so a reply is bound to the schema as on Gemini (CEMAF-020).

- Vertex AI client (`cemaf.llm.gemini`): the `global` location now calls `aiplatform.googleapis.com`; it built
  `global-aiplatform.googleapis.com`, which answers 404, so no model served only from `global` was reachable
  (CEMAF-020). Model-agnostic: the host depends on the location, never on the model.

### Added

- `GCSArtifactRegistry` (`cemaf.persistence.gcs_artifacts`): immutable artifact snapshots in a Google Cloud Storage
  bucket, next to `SQLiteArtifactRegistry`. Content-addressed keys (`<prefix>/<tenant>/<artifact>/<version>/<sha256>`),
  `gs://` locators, the `ArtifactRef` kept as object metadata so `head` never downloads, create-only uploads so the
  same content twice is idempotent and different content for a pinned revision is refused, and `resolve` verifies size
  and digest (`ArtifactIntegrityError`). Access follows bucket IAM: the store serves only `reader_id`, the identity
  behind the injected client's credentials, and has no `set_access`. The bucket client is injected; `connect()` opens
  one with application-default credentials. New optional extra `gcs` (`google-cloud-storage`), imported on use
  (CEMAF-020).
- `SQLiteArtifactRegistry.put` takes a `media_type`, as the GCS store does, so one caller can write to either;
  the media type is part of the immutable revision (CEMAF-020).
- `LLMConfig.thinking_budget` caps reasoning tokens per call. The Gemini/Vertex client sends it as
  `generationConfig.thinkingConfig.thinkingBudget` on generation and on `countTokens`; `None` keeps the provider
  default and other backends ignore it (CEMAF-013, folded into CEMAF-020). A reply that thinks past its output limit
  is cut off; capping the thinking keeps room for the answer.
- `AnthropicLLMClient.count_request`: the exact preflight count of the request `complete` would send, schema
  included, so `preflight_request` works with Claude (CEMAF-020).

## [4.2.0] - 2026-11-26

Knowledge ontologies (SPEC-27). An ontology declares the classes, properties
and relations a knowledge base should follow. It can be written in Python or
loaded from YAML or JSON. `OntologyKnowledgeGraph` checks every write against
it without ever rejecting one: what doesn't fit is recorded and published as
an event. CEMAF describes its own knowledge with `CEMAF_SELF_ONTOLOGY`.

**Added:**
- `Ontology` declares classes (single `is_a` inheritance, typed properties,
  open or closed), relations between classes and a per-source limit. A
  malformed ontology raises `OntologyDefinitionError`. `validate_entity()`
  returns one `OntologyViolation` per broken rule (#278).
- `Ontology.validate_relation()` checks a relation's type, its endpoints'
  classes (subclasses qualify) and the per-source limit. An endpoint the graph
  doesn't return is reported as "not found or not visible", never revealing
  whether it exists (#279).
- `load_ontology()` reads an ontology from YAML (with the `okf` extra) or
  JSON, and `ontology_from_mapping()` builds one from the same structure.
  Unknown keys, a bad property type or an unreadable file raise
  `OntologyDefinitionError` (#281).
- `OntologyKnowledgeGraph` wraps any `KnowledgeGraph` and checks every write
  against an ontology in advisory mode: the write always lands, and each
  broken rule is kept in `recent_violations()` and published as an
  `ONTOLOGY_VIOLATION` event. `entities_of_class()` lists a class and its
  subclasses exhaustively, and `related()` walks one typed relation (#282).
- `CEMAF_SELF_ONTOLOGY` describes what CEMAF writes about itself: a root class
  `thing`, a class per `EntityType` and a relation per `RelationType`, with the
  properties the meta layer records when it versions a solution on `dag`.
  Solution versioning and OKF import pass it with no violations (#283).

**Docs:**
- The 4.0.0 notes now list `clearance` becoming required on `create_executor`
  and the other composition roots (#280).

## [4.1.0] - 2026-11-26

Knowledge graphs hold any domain's types. This is the first step of
knowledge ontologies (SPEC-27): types are open names, and the graph can list
every entity of a type and every outgoing relation of an entity. This is
also the first release published from `main` since 3.3.0; 4.0.0 shipped from
`development`.

**Breaking:**
- `KGEntity.type` and `KGRelation.type` are plain type names (`str`), so a
  graph can hold any domain's types. Code that read `.type.value` should use
  `.type` (or `str(.type)`); the `EntityType`/`RelationType` members still
  work as values. An empty type, or a relation type containing `:`, raises
  `ValueError` (#275).

**Added:**
- `KnowledgeGraph.entities_of_type()` lists every visible entity of a type by
  full scan (no search limit), and `relations_from()` lists an entity's
  outgoing relations; both respect clearance. `MemoryManager.list_by_prefix()`
  and `SemanticMemoryStore.list_by_prefix()` back them (SPEC-27) (#275).

## [4.0.0] - 2026-11-09

A correctness and real-infrastructure release. Quality gates, resume and
parallel steps now do what their specs promise; the Postgres audit log, Redis
event bus and a real LLM call are exercised in CI; and several defaults stop
failing silently. Breaking changes are listed first, as upgrade notes.

**Breaking:**
- `clearance: SecurityLevel` is required on `create_executor`,
  `ContextNodeExecutor`, `DefaultMemoryContextProvider`, the RLM engine and the
  other composition roots; `None` no longer means "no gate". Pass
  `SecurityLevel.INTERNAL` for unclassified content, which is the level
  memories and context sources get by default. (This note was missing from the
  4.0.0 release.)
- `MergeStrategy` gains `handles_shared_writes(*, key) -> bool`. Custom
  strategies must implement it; return True for keys the strategy merges or
  reports on purpose (#262).
- PARALLEL nodes coordinate their children's writes by default: when children
  write the same top-level context key and the merge strategy would keep only
  one, the earlier sibling runs and the others are recorded as steered. Under
  last-write-wins the first sibling's value now wins instead of the last. Pass
  `RuntimeServices(collision_policy=None)` to restore uncoordinated writes (#262).
- `MockEmbeddingProvider` is renamed `CharacterHashEmbeddingProvider`, and the
  `"mock"` embedding backend is now `"character_hash"` (#270).
- `ExecutorConfig.enable_moderation` and `create_executor_config` default to
  True, so a moderation pipeline supplied through `RuntimeServices` is used.
  Pass `enable_moderation=False` to opt out (#266).
- Online `EvalMode.GATE` bindings run only when `DAGExecutor` checks them; an
  `OnlineEvalPipeline` used with `subscribe()` alone no longer runs GATE
  bindings (#261).
- `RedisEventBus` consumer groups are now named per subscriber
  (`group-<type>-<subscriber>`). New groups read each stream from the start, so
  the first deploy replays retained history; trim streams or destroy the old
  `group-<type>` groups first if that is unwanted. Lambdas and
  `functools.partial` handlers need `subscriber_name=`. Failed messages are
  redelivered after `redelivery_idle_ms` (default 60 s) (#268).

**Added:**
- Custom node kinds: register `NodeResolver`s through
  `RuntimeServices.node_resolvers`; they are matched before the built-in
  council, auction and static resolvers, and `ContextNodeExecutor.resolver_ids`
  lists the chain (SPEC-20) (#264).
- An injectable `httpx` transport on `OpenAICompatClient`,
  `create_ollama_client`, `create_tiered_ollama_router` and the LLM factories.
  CI replays a real captured Ollama completion through the production adapter
  and fails if the request drifts from the recording (SPEC-25) (#269).
- The CI integration job runs real `pgvector/pgvector` and `redis` service
  containers; the Postgres memory store, pgvector store, Postgres audit log and
  Redis event bus are tested against them on every PR (#267, #268).
- `offline_embedding_provider()` and `warn_non_semantic_embeddings()`: factories
  that fall back to a non-semantic embedder (character hash, or the configured
  `"hash"` default) log once that recall matches characters or identical text,
  not meaning (SPEC-26) (#270).
- Open Knowledge Format (OKF) import/export for Markdown knowledge bundles,
  preserving frontmatter, supporting files, provenance, and reviewable proposals.
  Install the optional `cemaf[okf]` dependencies to use the adapters.
- Budgeted knowledge catalogs, paginated file indexes, snapshot revisions, and
  bundle diffs for selective context loading and incremental project memory.
- Protocol-first OKF adapters for documentation, Python contracts, registered
  agents, skills, tools, capabilities, and explicitly selected RBAC/ABAC policy
  descriptions. Runtime authorization gates exports; imported descriptions do
  not grant access.
- `cemaf docs export-okf` and a versioned CEMAF vocabulary profile, with offline
  research, persistent project-memory, and self-hosting DAG examples exercising
  context compilation, knowledge graphs, citations, and proposal review.
- Engine showcase with a flagship flow diagram and component-to-module map,
  separating design targets from the current implementation evidence (#244).
- Opt-in live PostgreSQL/pgvector round-trip and bulk-write regression tests
  accompanying the schema and vector-decoding fixes (#243).
- Context and provenance acceptance cases for a support-policy evidence pilot,
  with a versioned case catalog, adversarial policy fixtures, public-path tests,
  a required test matrix, an engineering gate, and a strict adoption gate that
  rejects missing live or human evidence.
- Immutable text snapshots, context/request manifests, provider-specific token
  preflight, durable evidence records, and transitive answer dependencies through
  public protocols and `RuntimeServices`.
- Current-authorization evidence export with explicit redaction/view identity,
  separate claim-support verdicts and publication gates, and an offline policy
  example with matched baselines and blinded pilot-review tooling.
- Anthropic automatic prompt caching with a five-minute default TTL or an
  optional one-hour TTL. Explicit breakpoints are supported on tools, system
  instructions, structured message blocks, and tool exchanges.
- Cache policy options on `create_resilient_client` and
  `create_resilient_llm_client`, including TTL, automatic caching, and controls
  for tool, system, and previous-turn breakpoints.
- Cache read/write metadata and metrics for completions and streaming, with
  offline integration coverage through the installed Anthropic SDK, resilient
  factory, and run logger.

**Fixed:**
- A failing online GATE eval now fails its node, withholds its output and halts
  the run, on any event bus and with events disabled, including CONDITIONAL and
  retrying nodes. Before, it only published an alert nothing acted on
  (SPEC-01a Invariant 15) (#261).
- Resume no longer rebuilds failed nodes as successes: `DAGCheckpoint` records
  `unsuccessful_nodes`, and `failed_node` is set only for failures that end the
  run. Halt controllers are checked before each node, so resuming with a spent
  budget runs nothing. Cancellation and budget/quality halts save a FAILED
  checkpoint; a failed save no longer hides the stop reason
  (`metadata["checkpoint_error"]`) (SPEC-21) (#263).
- Run ids are `run_<uuid4>` instead of a timestamp, so runs started in the same
  microsecond no longer share (and overwrite) a checkpoint (#263).
- PARALLEL children writing the same top-level context key no longer race; a
  `CONTEXT_CONFLICT` event is published for each resolved conflict, and a
  steered child is restored as unsuccessful on resume (SPEC-12 §2.4) (#262).
- `PostgresAuditLog` read queries began with a linter comment inside the SQL
  string, so `query`, `count` and `verify_chain` failed on every real database.
  Its docstring no longer claims revoked UPDATE/DELETE or monthly partitions
  (SPEC-23) (#267).
- `RedisEventBus` delivers every event to every subscriber (two subscribers to
  one type used to split the events), and failed messages are redelivered and
  dead-lettered after 3 deliveries instead of staying pending forever
  (SPEC-24) (#268).
- `Context.set`, `merge`, `delete`, `append`, and `deep_merge` record patches
  for replay; `to_dict()` returns a deep copy to prevent untracked mutations
  through exported dictionaries (#258).
- `PgVectorStore` creates custom schemas, passes bulk-copy schema names through
  asyncpg's dedicated argument, and accepts vector wrappers exposing `to_list()`
  as well as iterable embeddings (#243). Fresh databases install the vector
  extension before pooled connections register its codec.
- Agent and skill protocol declarations accept populated skill/tool tuples;
  citations preserve source-document metadata, including OKF provenance.
- Worker-kill assurance tests use an injected, shared lease clock to exercise
  expiry and fencing without a half-second startup race. Worker exits are
  reported immediately with diagnostics, and real process-kill assertions remain.
- Scoped memory access now checks the item's path; list filtering respects grant
  actions, attribute conditions, and unrestricted roles without widening access.
- Concurrent runs keep separate active logger records, and instrumented usage
  charges runtime budgets without relying on optional agent metadata or counting
  the same usage twice. Further instrumented calls stop after budget exhaustion.
- Structured generation carries its output allowance through schema and policy
  repair rounds; exhausted or exceeded allowances fail explicitly.
- Retryable failed completion results count toward retries and circuit failures;
  permanent failures are not retried, and billed failed attempts retain usage.
- Compiled context fingerprints preserve evidence order. Run records retain
  complete message metadata, tools, configuration, failure details, and evidence IDs.
- Compacted summaries and additional source types survive message rendering.
- Gemini separates trusted system instructions and keeps API keys out of URLs.
  Opt-in live tests report missing prerequisites as skips instead of mock success.
- Gemini token totals include thinking tokens and retain billed usage when no
  answer candidate is returned; records preserve the provider's served model version.
- Automatic caching uses the SDK's supported `extra_body` transport field,
  including SDK versions without a named `cache_control` argument.
- Prompt token totals include uncached input, cache reads, and cache writes so
  context usage is preserved through instrumentation. Provider usage remains
  available separately in result and final-stream metadata.
- Anthropic conversion preserves structured content, all system messages,
  explicit cache markers, and tool exchanges without mutating caller data.
- Generated caching policy respects caller breakpoints, the four-breakpoint
  limit, and TTL ordering; invalid wrapper TTLs and negative thresholds fail
  at construction.

**Changed:**
- CLAUDE.md states what each spec actually ships (shipped / partial / design
  only), corrects the layering and `MetaArchitect` claims, and records that
  CEMAF ships no server by design (#265).
- Reconciled the SPEC-18 peer-communication draft and index with the existing
  specification and phase-one identity implementation, retaining newer test and
  specification updates while integrating the original PR history (#247).
- The prompt-caching decorator composes the adapter's public completion and
  streaming methods rather than duplicating SDK calls and response parsing.

## [3.3.0] - 2026-09-22

MessageBoard foundation (agent identity substrate), Blueprint schema
validation with a repair loop, and a sticky test-property primitive for
catching vacuous concurrency coverage.

**Added:**
- `AgentInstance` / `AgentDirectory` (SPEC-18 phase 1) — every spawned agent
  gets a real `uuid.UUID` instance identity plus a human-readable alias
  (`Researcher-2`), collision-safe across concurrent duplicate admission,
  scoped per `(agent_id, task_id)`. Wired into static/auction DAG dispatch,
  parallel pre-registration, council deliberation, and deep-agent recursion —
  the identity foundation MessageBoard (SPEC-18's peer messaging and
  communal task board, still to come) is built on.
- `cemaf.blueprint.validator` — `validate_structured_output`/
  `repair_and_validate`: schema-conformance checking with a bounded,
  hint-guided repair loop. Wired into `DefaultStructuredGenerator`
  (`BlueprintRequest.schema_repair_budget`), replacing a schema-validation
  path that could raise uncaught on a second malformed draft.
- `cemaf.properties` — sticky `always`/`sometimes`/`reachable`/`unreachable`
  test-property assertions (message-keyed, accumulate across a run) plus a
  `property_tracker` pytest fixture. Closes a class of bug where a
  concurrency test passes green forever without ever exercising the race it
  claims to test.

**Tests:**
- Holistic concurrent-load proof for the identity substrate across multiple
  agents/tasks/runs at once; real-DAG proofs for parallel pre-admission and
  RECOVER-retry identity; council and deep-agent identity chains.
- Real-behavior repair-loop tests against `DefaultStructuredGenerator` +
  `MockLLMClient` (no mocks of the validator itself).
- Retrofitted `test_concurrent_runtime_services_load.py`'s 3-way ingest
  barrier with a `sometimes()` property proving genuine nondeterministic
  interleaving, not just overlap.

## [3.2.1] - 2026-07-24

Edusphere-readiness: durable FSM persistence, Gemini structured-output schema,
and lighter LLM module imports.

**Added:**
- `SqliteFsmStore` — durable FSM persistence over aiosqlite (WAL, busy_timeout,
  optimistic locking). Registered as `create_fsm_store(backend="sqlite")`.
- `response_schema` on `LLMConfig` — threaded into Gemini's `generationConfig`
  for server-side JSON schema constrained replies.

**Changed:**
- Lazy PEP 562 exports in `cemaf.llm` — protocol-only imports no longer eagerly
  load every vendor adapter.

**Tests:**
- Ollama local/tiered/cloud resilient-factory variants and full `MockLLMClient`
  coverage.

## [3.2.0] - 2026-07-16

Typed provider selection, blueprint-driven structured generation, and
citation-checked context agents.

**Added:**
- `LLMBackend` — a closed enum covering every backend registered in
  `llm_registry`, so `create_llm_client` accepts a type-checked, autocomplete-
  friendly choice instead of an unvalidated string; existing string call sites
  keep working unchanged.
- `generation.BlueprintRequest`/`StructuredResult` and
  `DefaultStructuredGenerator` — Blueprint-driven structured generation with
  schema validation, MUST/MUST_NOT policy enforcement with bounded
  re-generation, citation-membership filtering, and a token-bounded
  TERMINAL_TOOL round loop.
- README section mapping CEMAF's modules onto the standard agentic-stack
  taxonomy (inference, eval/observability, agent frameworks, vector DBs,
  ingestion, memory) plus CEMAF's own taxonomy for the modules that don't fit
  it (coordination, trust & governance, provenance & audit, self-improvement).
- `docs/architecture/roadmap-plan.md` — spec-driven sequencing and a
  test-coverage checklist for the framework's remaining unbuilt phases.

**Changed:**
- `LibrarianAgent` and `ResearcherAgent` now retry transient vector-store
  failures instead of failing outright, and `LibrarianAgent` validates a
  retrieved blueprint against the real `Blueprint` model rather than trusting
  arbitrary JSON.
- `ResearcherAgent` checks every inline citation in its synthesized output
  against the sources it actually retrieved, flagging a fabricated citation
  instead of trusting the model's prose on faith.

## [3.1.1] - 2026-07-14

Durable runtime composition and production-behavior evidence.

**Added:**
- Native checkpoint and resume through `RuntimeServices`, including conditional
  route recovery after worker replacement.
- Runtime validation gates, node-level OpenTelemetry spans, and blueprint
  harvesting through the composition root.
- LangGraph and LCEL adapter example, integration test, and comparative benchmark.
- Live opt-in checks for OpenAI, Gemini, Ollama, and PostgreSQL adapters.
- Disposable-worker stress and destructive durable-companion harnesses.

**Changed:**
- Long-context RLM calls compile every prompt projection under the supplied token
  budget, including recursive batches and aggregation.
- CI now validates pull requests and pushes for both `main` and `development`.
- Release checks compare package, lockfile, and changelog versions instead of
  pinning a branch name or historical test count.

**Fixed:**
- Concurrent runs no longer share session-memory state.
- Citation and structured validation failures now stop downstream execution.
- OpenTelemetry node attempts remain children of the DAG run span.

## [3.0.0] - 2026-07-04

**V3 public release for local-first, protocol-first context engineering.**

This release aligns the package, docs, defaults, and verification gates
around CEMAF as an execution substrate for context-engineered multi-agent
applications.

**Added:**
- Local/free-first provider defaults: Ollama for LLMs, hash embeddings for
  retrieval, and static catalog metadata unless the caller explicitly opts into a
  hosted provider.
- OpenAI Responses, OpenAI-compatible, Gemini, Ollama, and local/free model paths
  with provider tests and integration coverage.
- `cemaf.session.v1` operator snapshots, loop/operator release checks, package
  metadata checks, docs voice checks, and release naming checks.
- Documentation voice guide and v3 release readiness checklist.

**Changed:**
- Package metadata targeted `3.0.0` and marked the project as stable rather than
  alpha-era packaging.
- Optional extras make HTTP-backed local and hosted adapters explicit
  (`cemaf[ollama]`, `cemaf[openai-compatible]`, `cemaf[gemini]`, etc.).
- Public README and quickstart paths lead with local/offline defaults before
  hosted provider integrations.

**Verification:**
- `make check`
- `uv run python docs/architecture/scripts/check_doc_imports.py`
- `uv run --frozen pytest -q -rs`
- No skipped tests, no paid-provider defaults, no direct comparison/vendor lesson
  labels.

## [2.5.0] - 2026-06-30

**Reconciliation release: unites the `development` line (examples, evals, context-layer PoCs, collision/operator/security modules) with the `main` line (meta-scheduler, glassbox traceability) — neither feature set is lost.**

The `development` and `main` branches had diverged on 2026-06-11 and evolved in parallel. This release merges both as a union: `main`'s 2.4.0 meta-scheduler/audit/memory work plus `development`'s 2.2.0→2.3.0 examples/eval/context-engineering work now ship together.

**Added (from the `development` line):**
- **BYO-X examples** (`examples/byo/`) — implement `LLMClient`, `VectorStore`, `MemoryStore` against the real protocols and wire each through its factory.
- **App-shape examples** (`examples/app_shapes/`) — grounded RAG with citations, and a tool-using agent that self-heals a transient failure via `@with_retry` inside a DAG.
- **Context-layer examples** (`examples/context_layers/`) — the namesake capability surfaced as focused PoCs: memory scope hierarchy (GLOBAL/TENANT/SESSION), typed `ContextSource` layers dropped by priority under a `TokenBudget`, and the full provenance → `Context` → priority-compile → budgeted-prompt pipeline.
- **Anti-pattern catalog** (`examples/anti_patterns/`) and an indexed `examples/README.md` on-ramp.
- **Universal example smoke harness** (`tests/integration/test_examples_smoke.py`) — auto-discovers and runs every `examples/**/*.py` offline; opt-out via `smoke_skip_reason()` (the Ollama examples run when a daemon is reachable, skip with a reason otherwise).
- **Self-healing integration tests** — citation self-healing, model-fidelity escalation, the self-healing+harvest triad, cooperative quality halting, and a council iterative-remediation loop.
- **Guidance-value eval** (`benchmarks/guidance_eval/`) + a regression gate (`tests/integration/test_guidance_value.py`) — A/B measures whether the agent-assisted docs shift an LLM from reinventing infrastructure to composing CEMAF.
- **Collision avoidance** (`cemaf/collision/`, SPEC-12), **operator session snapshots** (`cemaf/operator/`, SPEC-14), **SecurityLevel clearance-gated compilation** (SPEC-11), **project-scoped blueprint harvest + promotion** (SPEC-13), and **OTel observability bridges**.

**Changed:**
- Example source is now git-tracked (`.gitignore` whitelists `examples/**/*.py` and `*.md` while keeping generated artifacts ignored), so examples render on GitHub and are grep-able by coding agents.
- `CLAUDE.md` and `AGENTS.md` point at the agent-assisted guidance and the new examples.
- `pytest.ini` removed; pytest config consolidated into `pyproject.toml [tool.pytest.ini_options]` (from the `main` line).

**Fixed:**
- `docs/AI_DEVELOPMENT_GUIDE.md` referenced a non-existent `cemaf.guardian` module for content safety; corrected to `cemaf.moderation` wired via `cemaf.interceptors`.

## [2.4.0] - 2026-06-24

**Dog-fooded meta-scheduler, glassbox traceability, and a context-engineering correctness sweep.**

This release lands the self-hosting scheduler (CEMAF running CEMAF), end-to-end glassbox traceability, and fixes several real correctness bugs in the context/RLM/memory core surfaced by adversarial audits of the new end-to-end demos.

**Added:**
- **Dog-fooded meta-scheduler (SPEC-11)** — `cemaf/scheduler/` durable job primitives (`ManagedScheduler`, `JobStore`, `JobLease`, `JobRunRecord`), worker heartbeats (`HeartbeatStore`/`HeartbeatMonitor`, ACTIVE/STALE/MISSING), and quiet-hours `NightShiftWindow`. `meta.bootstrap_meta_dogfood()` registers self-audit, knowledge-refresh, and dreaming as managed background jobs so an unattended CEMAF deployment maintains itself. Proven by `tests/integration/test_meta_dogfood.py`, including an autonomous `start()`→trigger→`stop()` loop.
- **Glassbox traceability** — `examples/glassbox_trace.py` reconstructs a complete per-step trace (audit trail + context-patch provenance + real citations + per-node decisions + timing) for one run; `examples/glassbox_dogfood.py` threads scheduler→context-DAG→auction→gate→council→harvest→audit in one run.
- **Tier-aware retrieval** — `TieredMemoryStore.progressive_search_compacted()` returns results at L2/L1/L0 fidelity by rank, so lower-ranked items cost a fraction of full tokens; wired into `DefaultMemoryContextProvider`.

**Fixed:**
- **Audit trail records per-node executions and decisions** — the subscriber mapped `AGENT_COMPLETED` (never emitted) instead of `TASK_COMPLETED`/`TASK_FAILED`; per-node events + council/auction/gate verdicts now land in the trail.
- **DreamAgent actually consolidates memory** — was `consolidated_count = item_count` (merged nothing); now dedups + merges + shrinks the store.
- **RLM divide-and-conquer no longer returns partial answers as full coverage** — single-query mode now requires `within_budget()` AND zero dropped chunks, else it recurses.
- **Context compaction never grows output** — small sources whose framing cost exceeded the savings could make context *larger*; now a no-op when it can't shrink.
- **Compaction no longer drops fittable items** — head-of-line `break` replaced with `continue`.
- **Council ballots carry member rationale**; context patches carry the agent's reasoning as provenance.
- **Citations in the trace demo use the real `CitationTracker`** subsystem, not hand-pasted dicts.

**Changed:**
- Removed the rarely-used, flake-prone TestPyPI publish job from CI.
- `examples/extensibility_patterns.py` and `examples/generate_etl_blueprint.py` fixed to the current Blueprint API and guarded by a smoke test that runs every example.

**Tests:** 3541 passing, with extensive new integration coverage for the scheduler, traceability, compaction invariants, lifecycle cleanup, and tiered retrieval.

## [2.2.0] - 2026-06-12

**README polish: rich-text dual-DAG framing + industry-standards table.**

No source code in `src/cemaf/` changed in this release; the package surface is identical to 2.1.0.

**Changed:**
- Removed two AI-feeling screenshots (`docs/architecture/img/dag-showcase.png` and `architecture-atlas.png`) from the README. Replaced with rich-text:
  - **The dual DAG · agents on top, context below** — ASCII rendering of the agent-lane / context-lane / recover-lane structure with a one-line summary of the structured-event stream emitted per `executor.run(dag)` call.
  - **What CEMAF makes the industry standard** — 9-row table mapping the hard problems the agentic-AI ecosystem keeps re-solving (token budget, citation grounding, agent selection, council voting, recover loop, observability, BYO-X integration, blueprint flywheel, framework boundary) to the CEMAF primitive that solves each as a first-class node-kind or `Protocol` rather than glue code.
- Architecture Atlas image swapped for a quoted text pointer — same link target, less visual noise.

**Reverted:**
- README architecture diagram is back to ASCII box-drawing (was briefly Mermaid in 2.1.0). The Mermaid render read as AI-generated; ASCII matches the rest of the README's voice.

## [2.1.0] - 2026-06-12

**Investor-ready interactive showcase + real CEMAF trace generator + docs cleanup.**

No source code in `src/cemaf/` changed in this release; the package surface is identical to 2.0.0. The `2.1.0` minor bump reflects the *new runnable demo capability* added under `docs/architecture/`.

**Added:**
- **Interactive DAG showcase** at `docs/architecture/cemaf-graph.html` — two tabs: AST-exact module dependency graph (40 modules, 167 imports) and an animated dual-DAG demo with 11 agents, 7 context surfaces, checkpoints, recover band, counterfactual toggles, event-kind summary, OTel-shape audit ticker. Works on `file://` (no server needed).
- **Real CEMAF trace generator** at `docs/architecture/scripts/produce_dag_trace.py` — runs CEMAF end-to-end via `executor.run(dag)` for 7 progressive scenarios (`hello → chain → parallel → council → auction → gate → full flow`). Captures `EventBus` output via `subscribe_all` and writes structured JSON traces (`docs/architecture/traces/step-1.json`…`step-7.json` + `index.json`). Step 7 produces 26 real events in 537ms with zero failures. Traces are inlined into the showcase so the demo is verifiable, not mocked.
- **Architecture Atlas** at `docs/architecture/cemaf-architecture.html` — interactive multi-view tour with every module placed by measured import fan-in.
- **README hero**: clickable DAG showcase screenshot above the fold; Mermaid Layer 1/2 architecture diagram (renders inline on GitHub); architecture atlas screenshot.

**Cleaned up:**
- **Deleted 19 redundant `_extended.md` companion files** plus their summary index (~11.7k lines) — LLM-generated boilerplate from January 2026 with no incoming links; canonicals (events.md, scheduler.md, observability.md, etc.) remain authoritative and are linked from `docs/index.md`.
- Fixed 3 stale facts: `docs/config.md` (`SettingsProvider` import path), `docs/env_configuration.md` (Claude 3 → Claude 4 model table), `docs/skills.md` (`Skill[InputT]` must be a `BaseModel`, not `str`).

**Fixed (showcase):**
- `rebuild()` resets transient run state (`endHoldUntil`, `previewT`, `lastTraceKey`, `lastT`) — toggling a counterfactual during the loop's end-hold no longer freezes the demo at t=0.
- `applyAll()` skipped when the DAG tab isn't active — saves CPU on the module-graph tab.
- Mobile (`@max-width:640px`): Python card `pre` wraps instead of horizontal-scrolling; trace correlation ID hidden.
- Accessibility (WCAG 2.4.11): focus rings on counterfactual labels + step ladder + cf-strip buttons; `aria-pressed` on step buttons; accordion `h3`s keyboard-reachable (`role=button`, `tabindex=0`, Space/Enter handler, `aria-expanded` synced with collapsed state).

## [2.0.0] - 2026-06-03

**Domain-agnostic core + persisted state machines + Hugging Face integration.**

First published release since 1.0.0 (the 1.1.0/1.1.1 tags were never published to PyPI; their content is rolled in here). Major bump for **breaking changes that make `cemaf.core` domain-neutral** — the framework no longer ships brand/marketing-specific vocabulary.

**BREAKING:**
- **Removed `ContextArtifactType` enum** (`cemaf.core.enums`). It hardcoded a brand/marketing taxonomy (`BRAND_CONSTITUTION`, `CAMPAIGN_BRIEF`, `SYMBOL_CANON`, `DO_NOT_SAY`...) into the framework core. `ContextArtifact.type` and the `ArtifactStore` protocol methods now take an **open `str`** — consumers define their own artifact taxonomy. Migration: replace `ContextArtifactType.BRAND_CONSTITUTION` with the string `"brand_constitution"` (or any consumer-defined value).
- **`MemoryScope` members renamed to domain-neutral terms.** `BRAND` → `TENANT` (the per-tenant isolation boundary; map to brand/org/workspace consumer-side); removed unused `AUDIENCE_SEGMENT`, `PLATFORM`, `PERSONAE`; added `GLOBAL` and `USER`. `PROJECT`/`SESSION`/`STRATEGY` unchanged. Migration: `MemoryScope.BRAND` → `MemoryScope.TENANT`.
- **`UISpec.brand_guidelines` renamed to `style_config`** (`cemaf.generation.protocols`).

**Added:**
- `cemaf.state` — typed, persisted, observable state-machine primitive (`StateMachine[StateT, EventT]`, `Transition`, `FsmState`, `FsmStore` Protocol, `InMemoryFsmStore`). Domain-neutral; composes with `DAGExecutor` (a transition handler can dispatch a DAG, inheriting `correlation_id`). Enforces typed states/events, explicit-transitions-only, optimistic locking, HITL non-bypass, append-only history, handler-failure rollback, terminal absorption. (#119, #121)
- Hugging Face integration (#120):
  - LLM provider (7th out of the box) via the OpenAI-compatible HF inference router — `create_llm_client("huggingface", ...)`
  - `HuggingFaceEmbeddingProvider` via feature-extraction inference
  - `HuggingFaceModelCatalog` (`cemaf.catalog`) over `huggingface_hub.HfApi` with typed `ModelCatalogQuery` / `CatalogModel` + `CatalogSettings` (#122)
- `SPEC-06` amendment — `MetaArchitectDecision` emission contract: `convergence_score ∈ [0.0, 1.0]`, `decision_kind` band-matching, replay determinism. (#117)
- Characterization tests pinning `DAGExecutor.run().success` semantics — a run can be COMPLETED while a `retry_on_failure=True` node failed; callers needing "all nodes succeeded" must inspect `node_results`. (#123)

**Fixed:**
- OBSERVE-mode evaluation now fires-and-forgets so judges do not serialize the hot path; production API + PULL cost-model docs. (#105)
- `[[tool.mypy.overrides]]` scoped to the four openai/redis adapter modules whose strict third-party stubs (`openai>=2.14`, `redis>=5`) rejected correct dynamic-kwargs / mapping call sites — restores green `Lint & Type Check`. (#127)

**Changed:**
- `core.types` restores `FinishReason` and `LLMProvider` StrEnums (with `HUGGINGFACE`).
- Scrubbed soft domain leaks: `from start.ini` doc references and `brand`-flavored scope examples across `core`, `memory`, `persistence`.

<details><summary>Superseded pre-release notes (1.1.0 / 1.1.1 — never published)</summary>

**Persisted state machines, Hugging Face integration, and a hardened eval loop.**

The 1.1.x line bundled the state primitive, HF integration, SPEC-06 amendment, OBSERVE fix, and CI mypy fix. It was tagged but never reached PyPI; 2.0.0 supersedes it and adds the domain-agnostic breaking changes.

**Added:**
- `cemaf.state` — typed, persisted, observable state-machine primitive (`StateMachine[StateT, EventT]`, `Transition`, `FsmState`, `FsmStore` Protocol, `InMemoryFsmStore`). Domain-neutral; composes with `DAGExecutor` (a transition handler can dispatch a DAG, inheriting `correlation_id` for telemetry joins). Enforces typed states/events, explicit-transitions-only, optimistic locking, HITL non-bypass, append-only history, handler-failure rollback, terminal absorption. (#119)
- Hugging Face integration across three layers (#120):
  - LLM provider (7th out of the box) via the OpenAI-compatible HF inference router — `create_llm_client("huggingface", ...)`
  - `HuggingFaceEmbeddingProvider` via feature-extraction inference
  - `HuggingFaceModelCatalog` (`cemaf.catalog`) over `huggingface_hub.HfApi` with typed `ModelCatalogQuery` / `CatalogModel` value objects and `CatalogSettings`
- `SPEC-06` amendment — `MetaArchitectDecision` emission contract: `convergence_score ∈ [0.0, 1.0]`, `decision_kind` band-matching (HALT/REVISE/CONVERGED), replay determinism. (#117)
- Integration tests pinning cross-module seams: `cemaf.state` → `DAGExecutor` (#121), `ModelCatalog` → `ModelRouter` (#122), and a characterization of `DAGExecutor.run().success` semantics — a run can be COMPLETED while a `retry_on_failure=True` node failed, so callers needing "all nodes succeeded" must inspect `node_results`. (#123)

**Fixed:**
- OBSERVE-mode evaluation now fires-and-forgets so judges do not serialize the hot path; added the production API that makes the fix testable; documented the PULL context + unit-of-work node cost model. (#105)

**Changed:**
- `core.types` restores `FinishReason` and `LLMProvider` StrEnums (with `HUGGINGFACE`) — fixes a broken-import state and adds the new provider member.

</details>

## [1.0.0] - 2026-05-27

**Enterprise Context Brain — spec-driven stability commitment.**

CEMAF crosses 1.0 on the back of seven converged specifications (SPEC-00..06) that define the Enterprise Context Brain target architecture: pull-not-push enterprise data, Blueprint-as-LLM-input, DAG-node task awareness, shared knowledge graph, internal guardian agents, low/zero-hallucination grounding. Specs landed after eight cross-agent review rounds (SA, senior-python, QA, junior-dev, AI/ML, LLM-systems, DevOps, context-engineering) covering ~3,600 lines of formal contracts.

**Added:**
- `SPEC-00` Enterprise Context Brain umbrella — common types, `RuntimeServices`, bootstrap, observability, GATE evaluator SLOs, citation membership predicate, `FinishReason` provider-mapping table, `EvalBudgetCounter`, `CassettePayload` schema with budget-accounting trio + truncation pair, `CassetteDivergenceError`
- `SPEC-01` Node Interceptor Pipeline — PRE/POST phases, `ChainProfile` (DEFAULT/RECOVERY), `ChainContractError`, deterministic chain semantics
- `SPEC-02` KG + DataSource services — `DataSource` Protocol, `PullInterceptor` (sole atomic writer of `ctx.surfaced_sources`), `EntityExtractor` Protocol, deterministic eviction order
- `SPEC-03` Blueprint as LLM Input — `BlueprintRequest[T]`, `StructuredGenerator` Protocol with `tool_registry` binding, tool-loop semantics with `tool_loop_budget`, structured-output validation, grounding annotation policy
- `SPEC-04` Task State Machine — `TaskRepository` Protocol, `AcquiredLease`, `TaskContext`, retry-ledger, decision windowing
- `SPEC-05` Guardian Mesh — six guardians (cite-or-fail, ungrounded-claim, schema, policy, hallucination, calibration), per-(node, attempt) `EvalBudgetCounter` clones with pre-flight reservation, judge–agent isolation
- `SPEC-06` Self-Resolving DAG — `MetaDispatcher`, `RecoveryRequest` projection, `pending_meta_patches` channel
- `docs/self-hosting.md` — meta-agent + meta-tool catalog, pre-built DAG walkthroughs (self_audit, feature_synthesis, knowledge_refresh)
- `docs/architecture/spec-module-map.md` — every SPEC concept → target module, Phase 2-9 implementation trajectory
- `README.md` "CEMAF runs on CEMAF" hero — surfaces self-hosting layer (meta/, audit/, knowledge/) above the fold
- Ollama tiered LLM router with Gemma 4b/12b local inference (`feat(llm)`)
- `structured_output` flag on executor; optional-node `None` resolution (`feat(executor)`)
- Generalized `$$key$$` placeholder resolution beyond `STEP_N_OUTPUT` (`feat(resolver)`)
- Blueprint triad: `BlueprintLibrary` curated entries, `WritableBlueprintSource` + `SqliteBlueprintSource`, `BlueprintSelectorHook` autonomous retrieval, `BlueprintHarvesterEngine` protocol-first harvest

**Changed:**
- Provider-native `finish_reason` strings normalized to `FinishReason` enum at adapter boundary; downstream specs reference enum members only
- `services.eval_budget` reclassified as TEMPLATE; live counters cloned per `(node_id, attempt_idx)` with `asyncio.Lock`-serialized reservation
- `gen_ai.usage.input_tokens` canonical source pinned to post-sanitization, post-truncation byte sequence; cassette/span divergence ≥1 token raises `CassetteDivergenceError`

**Stability:**
- Public `Agent`, `Tool`, `Skill`, `LLMClient`, `MemoryManager`, `ContextCompiler`, `EventBus`, `RuntimeServices`, `bootstrap.create_executor()` surfaces are now stable per semver. Breaking changes from this point require a major version bump.
- Phase 2-9 implementation against SPEC-00..06 is in flight; new optional protocols added under `RuntimeServices` ride the minor version.



### Added

**Evals System (PRs #61-65)**
- `OnlineEvalPipeline` subscribing to TASK_COMPLETED events with GATE/OBSERVE modes
- `HierarchicalJudge` with three-tier cascade: deterministic → semantic → LLM judge
- `QualityPolice` with rolling window, anomaly detection, and halt gate
- `RunEvalTool`, `CheckQualityTool`, `RecordScoreTool` as CEMAF tools
- `QualityGuardAgent` registered in AgentRegistry for self-evaluation
- Shared test fakes in `tests/unit/evals/conftest.py`

**OpenViking Enhancements (PRs #67-71)**
- `MemoryDeduplicator` protocol and `SemanticDeduplicator` (exact key + embedding similarity)
- `ContextType` enum (RESOURCE/MEMORY/SKILL) with `ContextTypeBehavior` rules
- `TieredMemoryStore` with L0/L1/L2 progressive retrieval
- `ScopePath` and `PropagatingScorer` for hierarchical scope propagation
- `ExtractionPipeline` and `RuleBasedExtractor` for post-session memory extraction

**Production Backends (PRs #74-76)**
- `StructuredLogger` with JSON-lines output
- `PrometheusMetrics` with lazy metric registration and `generate_metrics()`
- `SqliteMemoryStore` backed by aiosqlite
- `OpenAIEmbeddingProvider` using text-embedding-3-small
- `ResilientLLMClient` with retry, circuit breaker, and rate limiting
- VectorStore injectable in `create_memory_manager`

**Architecture (PRs #58-59)**
- `RuntimeServices` frozen dataclass bundling 16 optional runtime deps
- `bootstrap.create_executor()` composition root
- Node-type handlers extracted to `orchestration/node_handlers.py`

**Web (PR #77)**
- FastAPI architecture advisor using CEMAF's own agent stack

**Infrastructure (PRs #23-31)**
- `InstrumentedLLMClient` for transparent LLM call recording into RunLogger (PR #23)
- `ProviderRegistry[T]` generic extensible factory registry replacing if/elif chains (PR #24)
- `CancellationToken` support in `DAGExecutor.run()` for cooperative cancellation (PR #25)
- `NodeType.LOOP` and `Node.loop()` for iterative subgraph execution with exit conditions (PR #26)
- `create_token_estimator()` smart factory preferring tiktoken when available (PR #27)
- `compressible` flag in algorithm exclusion details for Greedy and Knapsack (PR #27)
- `context_compiler_registry`, `llm_registry`, `vector_store_registry` — extensible backend registries

### Fixed

**P0 Bugs**
- Session cascade bootstrap failure with proper recall query (PR #58)
- Loop `UnboundLocalError` in DAGExecutor (PR #60)
- `Context.set()` now uses `copy.deepcopy()` for nested dict immutability (PR #60)
- Dead online eval pipeline not receiving events (PR #63)
- Decorative thresholds in QualityPolice having no effect (PR #63)
- Swallowed errors hiding evaluation failures (PR #63)
- `scope_path` bug in `PropagatingScorer` causing incorrect ancestor queries (PR #73)

**P1 Bugs**
- Anthropic adapter: tool results, stream tool_use events, assistant tool_call blocks (PR #58)
- `datetime.now()` replaced with `utc_now()` everywhere (PR #60)
- Tiered store scope_path propagation (PR #73)
- MEMORY_EXTRACTED event missing output field (PR #73)
- P1/P2 type safety and dead code removal (PR #65)

**P2 Fixes**
- Session dispose scoped cleanup (PR #73)
- Zero-assertion tests replaced with proper checks (PR #60)
- Exception swallowing in EventBus handlers (PR #60)

**Integration & DI Gaps (PRs #72, #76)**
- `ContextTypeClassifier` protocol added
- `TieredMemoryStore` → `ContextProvider` wiring
- Factory gaps closed for extraction pipeline, scope scorer, session manager
- 30+ missing exports added to `__init__.py` across 7 packages: core, context, orchestration, llm, observability, agents, memory (PR #29)
- Redundant `_utc_now` in `result.py` replaced with `core.utils.utc_now` (PR #29)

### Changed
- MCP bridges consolidated to `mcp/bridges/` (PR #60)
- `ToolSchema.to_definition()` bridges tools → LLM protocols (PR #60)
- Singleton pattern removed from AgentRegistry (PR #60)
- Agentic DAG integration tests with real agents, eval pipeline, and quality police (PR #66)
- LLM, context compiler, and retrieval factories now use `ProviderRegistry` instead of if/elif chains
- `ContextNodeExecutor` auto-wraps agents' LLM clients with `InstrumentedLLMClient`
- Test suite expanded from 1464 → 1557 → 2118+ tests (PRs #29, #30, #57-76)
- CI pipeline added: lint, type-check, security scan, tests with coverage on every push/PR (PR #31)

## [0.2.0] - 2026-02-19

**Glass Box Architecture Enhancement**

Scientific-grade audit trail, provenance tracking, and full token accountability for production datalake-scale workloads.

**Added:**
- `ProvenanceChain` and `ProvenanceLink` for cross-referencing every artifact in a DAG run (LLM calls, context sources, citations, costs)
- `DomainContext` for domain-scoped business rules, vocabulary constraints, and citation style requirements
- `VerificationStatus` enum (UNVERIFIED, VERIFIED, DISPUTED, RETRACTED) for citation verification
- `ExclusionReason` enum (BUDGET_EXCEEDED, LOW_PRIORITY, STALE, DUPLICATE, FILTERED) for context source tracking
- `BudgetGuard` with configurable warning/critical/halt thresholds for cost and token enforcement across DAG runs
- `GlassBoxReporter` generating complete audit reports: decision traces, token audits, cost breakdowns, citation coverage verification
- `ContextNodeExecutor` bridging DAG nodes to agents via dynamic registry with provenance threading
- Dynamic `AgentRegistry` extending `BaseRegistry[Agent]` with domain-scoped lookups and auto-generated capabilities
- Autonomous `Planner` with LLM-based DAG generation and domain context injection
- Context engineering agents: Librarian, Researcher, Summarizer, Writer
- Parallel RLM chunk processing via `asyncio.gather` for divide-and-conquer branches
- Partial coverage fallback for RLM when max depth or single large chunk is reached
- Enhanced `LLMCall` and `ToolCall` with node_id, agent_id, context_sources_used, context_hash, budget_utilization, cost_usd, provenance_link_id
- Enhanced `RunRecord` with total_cost_usd, provenance_chain, selection_summaries
- Model pricing for claude-opus-4-6, claude-sonnet-4-6, gpt-4o, o1, o3 with cache pricing
- Token budget `utilization` and `headroom` properties
- Structured exclusion details in Greedy and Knapsack context selection algorithms
- `record_context_compilation()`, `record_budget_utilization()`, `record_citation_event()` metrics helpers
- `coverage_ratio` field on `RecursiveQueryResult`
- `DomainID`, `TenantID`, `ProvenanceID` NewType identifiers

**Changed:**
- `CitedFact.verification_status` uses `VerificationStatus` enum instead of raw string
- Citation protocol methods aligned to sync (matching tracker.py implementation)
- `Citation` model extended with `retrieved_at`, `agent_id`, `node_id`, `context_path`, `provenance_link_id`
- `DAGExecutor` accepts optional `budget_guard` parameter for cost enforcement
- RLM engine uses parallel processing instead of sequential left/right queries
- RLM fallback processes budget-sized batches instead of only the first chunk

**Stats:** 1464 tests | 100% passing | 47 files changed | +5,796 lines

## [0.1.0] - 2026-01-01

**Initial Alpha Release**

CEMAF provides infrastructure for building AI agent systems with context management, token budgeting, and deterministic replay.

**Core Features:**
- Context patches with provenance tracking
- Token budgeting and automatic compilation
- Deterministic run recording and replay
- DAG-based orchestration
- Memory management with scoping and TTL
- Framework-agnostic design (works with LangGraph, AutoGen, CrewAI)

For complete documentation, see [README.md](README.md) and [docs/](docs/).

**Note**: This is an Alpha release. APIs may change based on feedback.

---

[Unreleased]: https://github.com/drchinca/cemaf/compare/v4.4.1...HEAD
[4.4.1]: https://github.com/drchinca/cemaf/compare/v4.4.0...v4.4.1
[4.4.0]: https://github.com/drchinca/cemaf/compare/v4.3.0...v4.4.0
[4.3.0]: https://github.com/drchinca/cemaf/compare/v4.2.0...v4.3.0
[4.2.0]: https://github.com/drchinca/cemaf/compare/v4.1.0...v4.2.0
[4.1.0]: https://github.com/drchinca/cemaf/compare/v4.0.0...v4.1.0
[0.2.0]: https://github.com/drchinca/cemaf/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/drchinca/cemaf/releases/tag/v0.1.0
