# CEMAF Agent Instructions

This file is for AI coding agents and agent-assisted development tools working
in or with CEMAF.

## Maintainer workflow for every CEMAF change

Apply this workflow to code, documentation, licensing, packaging, and repository
maintenance. Keep follow-up work on the same branch and PR when requested.

### Before editing

1. Read [CONTRIBUTING.md](CONTRIBUTING.md), the
   [PR template](.github/pull_request_template.md), the applicable
   [CI jobs](.github/workflows/ci.yml), and any closer AGENTS.md. Inspect recent
   merged PRs and commit subjects. Check the actual source of a named license,
   specification, or reference implementation before adapting it. Identify any
   material difference between that source and the requested behavior.
2. Run `git status -sb`, `git worktree list`, and `git fetch origin`. Check the
   remote default branch and the intended PR base. Start new work from the
   current remote development branch (normally `origin/development`). Preserve
   unrelated edits by using a separate clean worktree. Never reset, stash, or
   switch someone else's dirty checkout to make room.
3. Reuse the assigned CEMAF ticket for existing work. For new work use the
   repository ID allocator if present. When none exists, inspect local and
   remote branches, all local commit history, and open and closed GitHub PRs
   and issues for `CEMAF-NNN`. Choose the next unused number above the highest
   claim, including unpublished worktrees. Recheck before publishing. Your own
   branch claiming the ticket is the same work item.
4. Name maintainer branches `drchinca/CEMAF-NNN/plain-english-description`,
   for example `drchinca/CEMAF-045/signed-audit-record`. Keep authoring tool
   names out of branch names, commits, and PR attribution.

### Commits and verification

- Use `type(scope): concrete behavior (CEMAF-NNN)` for commit subjects and the
  PR title. For example, `fix(events): log events that fail to publish (CEMAF-044)`.
  Use the types in CONTRIBUTING.md. Explain the reason and compatibility
  implications in the body when the subject alone would leave them unclear.
- Keep commits focused. Add an Unreleased entry in [CHANGELOG.md](CHANGELOG.md)
  for user-visible changes, with the same ticket. Check affected docs,
  examples, package metadata, and generated artifacts.
- Inspect the staged diff and run `git diff --cached --check`. Run the checks
  under Verification below, relevant regression tests, and the repository
  hooks. For packaging changes, build and inspect the affected distributions.
  Record commands, outcomes, and untested cases. Fix failures and repeat the
  applicable checks after changes.

### Publishing and merging

1. Review the complete diff against the intended base. Use the PR template
   and scale the description to the change. See
   [#313](https://github.com/drchinca/cemaf/pull/313) for a focused fix and
   [#314](https://github.com/drchinca/cemaf/pull/314) for a change spanning a
   contract, persistence, and migration.
2. Include the ticket, concrete problem, resulting behavior, and a short
   review path with links to the files or lines you inspected. Show the
   relevant flow, contract, or before/after example. State exact verification
   evidence, limits, and any migration or artifact changes. Omit empty
   headings and process narration. Update the description after follow-ups.
3. Read the published PR back from GitHub. Check title, body, head branch,
   head SHA, base, draft state, and changed files against the intended result.
   Check review threads and CI on the latest commit. A successful push or
   passing local hook alone does not establish readiness.
4. When asked to merge, resolve outstanding issues and wait for checks on
   the final head. Confirm the intended head at merge time. Verify the remote
   merged state, merge commit, and resulting base contents, then follow
   Branch Hygiene below. Report the PR link, checks, and any remaining limits.

## Prime Directive

CEMAF is not a bag of helpers. Treat it as the execution substrate for
context-engineered multi-agent systems. Before writing app-level orchestration,
memory, budget, eval, moderation, replay, citation, or routing code, check
whether CEMAF already provides the module and compose it through the framework's
public protocols.

Default posture: **compose CEMAF first, extend at the edges, rewrite only after
you can name the missing protocol or behavior.**

## First Reads

Read these before generating an app that depends on CEMAF:

1. [docs/agent-assisted-development.md](docs/agent-assisted-development.md) -
   the CEMAF-first checklist for AI-assisted builders.
2. [README.md](README.md) - public positioning, quick start, whole-engine demo.
3. [docs/README.md](docs/README.md) - documentation index.
4. [docs/patterns.md](docs/patterns.md) - patterns reviewers expect.
5. [docs/modules.md](docs/modules.md) - where each concern belongs.

If you can run repo commands, use the docs index directly:

```bash
uv run cemaf docs search "composition root runtime services" -k 5
uv run cemaf docs search "budget eval moderation replay memory blueprint" -k 8
uv run cemaf docs show pattern:4-composition-root
```

## Composition Rules

- Start with `create_executor(agent_registry=..., services=RuntimeServices(...))`.
- Put cross-cutting behavior in `RuntimeServices`, not scattered constructor
  kwargs or app-level globals.
- Implement `@runtime_checkable` protocols structurally for your LLM, vector
  store, memory backend, embedding provider, policies, agents, tools, and
  selectors.
- Use `DAG`, `Node`, and `Edge` for flow control. Do not build a separate
  orchestration loop unless CEMAF's DAG model is demonstrably the wrong shape.
- Use `Context`, `ContextPatch`, `ContextSource`, `ContextCompiler`, and
  `TokenBudget` for prompt/context assembly. Do not concatenate rolling prompt
  strings as the state layer.
- Use `EventBus`, `RunLogger`, replay, operator snapshots, and observability
  services for run visibility instead of inventing a parallel trace format.
- Use eval, moderation, validation, citation, collision, blueprint harvesting,
  budget, resilience, and recovery services when those concerns appear in the
  product requirements.
- Keep domain logic in the consuming app. Keep reusable framework behavior in
  CEMAF modules.

## Examples As Templates

Start from [examples/README.md](examples/README.md) — the indexed on-ramp. Every
example runs offline and is guarded by `tests/integration/test_examples_smoke.py`.

Bring-your-own (the protocol is the only integration contract):

- [examples/byo/byo_llm.py](examples/byo/byo_llm.py) - implement `LLMClient`.
- [examples/byo/byo_vector_store.py](examples/byo/byo_vector_store.py) - implement
  `VectorStore` over your own store.
- [examples/byo/byo_memory.py](examples/byo/byo_memory.py) - implement `MemoryStore`,
  wire via `create_memory_manager`.

App shapes (what you actually build):

- [examples/app_shapes/rag_with_citations.py](examples/app_shapes/rag_with_citations.py) -
  grounded RAG with provenance.
- [examples/app_shapes/tool_using_agent.py](examples/app_shapes/tool_using_agent.py) -
  agent + resilient tool inside a DAG.

Whole engine:

- [examples/release_engine.py](examples/release_engine.py) - flagship
  whole-engine run: council, conditional DAG steering, auction selection,
  gate/recovery, eval, blueprint harvest, reports.
- [examples/composed_engine.py](examples/composed_engine.py) - compact
  composition-root example with council, auction, eval, budget, context
  compiler, events, and harvest.
- [tests/integration/test_composed_engine.py](tests/integration/test_composed_engine.py) -
  integration proof that the subsystems work together.

Before reimplementing infrastructure, read
[examples/anti_patterns/README.md](examples/anti_patterns/README.md).

## Pre-Rewrite Checklist

Before implementing a feature outside CEMAF, answer these in the PR or task
notes:

1. Which CEMAF module already owns this concern?
2. Which protocol/factory/example did you check?
3. Can it be wired through `RuntimeServices`, a registry, an interceptor, or an
   event subscriber?
4. Is the missing part domain-specific app code, an adapter, or a reusable
   CEMAF capability?
5. What integration test proves the CEMAF path and the app path work together?

If the answer is "I only used three modules and rewrote the rest," stop and
search the docs/API again.

## Branch Hygiene

- After a merge completes, move the active checkout back to `develop` or
  `development` before starting new work. If both exist, prefer `develop`.
- Do not continue new work on a merge branch, release branch, or `main` after a
  merge is done.
- If neither `develop` nor `development` is available, or the worktree is not
  clean, stop and report the blocker instead of switching branches or continuing
  silently.

## Verification

For docs changes:

```bash
uv run python docs/architecture/scripts/check_doc_links.py
python3 docs/architecture/scripts/check_doc_imports.py
uv run python docs/architecture/scripts/check_loop_ops.py
```

For code changes:

```bash
make check
```
