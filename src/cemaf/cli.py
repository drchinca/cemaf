"""CEMAF CLI — inspect framework capabilities."""

import argparse

from cemaf import __version__


def main() -> None:
    """Entry point for the cemaf CLI."""
    parser = argparse.ArgumentParser(
        prog="cemaf",
        description="CEMAF — Context Engineering Multi-Agent Framework",
    )
    parser.add_argument("--version", action="version", version=f"cemaf {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("inspect", help="Introspect framework protocols, node types, and eval metrics")

    docs_parser = subparsers.add_parser(
        "docs",
        help="Query CEMAF's own docs + docstrings (for LLMs and humans)",
    )
    docs_sub = docs_parser.add_subparsers(dest="docs_command")

    docs_search = docs_sub.add_parser("search", help="Keyword search the docs index")
    docs_search.add_argument("query", nargs="+", help="Search query")
    docs_search.add_argument("-k", type=int, default=5, help="Max results (default 5)")
    docs_search.add_argument(
        "--kind",
        choices=["guide", "package", "module", "pattern", "spec"],
        action="append",
        help="Filter by kind (repeatable)",
    )

    docs_show = docs_sub.add_parser("show", help="Print the full body of one entry")
    docs_show.add_argument("entry_id", help="Entry id (e.g. docs/architecture.md)")

    docs_export = docs_sub.add_parser(
        "export-okf", help="Export architecture and self-hosting capabilities as OKF"
    )
    docs_export.add_argument("--output", required=True, help="New bundle directory (must not exist)")
    docs_export.add_argument("--repo-root", help="CEMAF checkout containing docs/ and src/cemaf/")

    docs_sub.add_parser(
        "serve",
        help="Run an MCP stdio server exposing the docs to any MCP client",
    )

    bp_parser = subparsers.add_parser(
        "blueprint",
        help="Inspect the curated blueprint library (from CEMAF_BLUEPRINT_CATALOG)",
        description=(
            "Query the curated BlueprintLibrary. "
            "Catalog path is read from the CEMAF_BLUEPRINT_CATALOG environment variable "
            "(a JSON file; see docs/blueprints.md for format). "
            "An unset variable yields an empty library — commands still run, with a hint."
        ),
    )
    bp_sub = bp_parser.add_subparsers(dest="blueprint_command")

    bp_list = bp_sub.add_parser("list", help="List all entries in the library")
    bp_list.add_argument(
        "--kind",
        choices=["snapshot", "factory", "recipe"],
        action="append",
        help="Filter by entry kind (repeatable)",
    )

    bp_search = bp_sub.add_parser("search", help="Keyword search the blueprint library")
    bp_search.add_argument("query", nargs="+", help="Search query")
    bp_search.add_argument("-k", type=int, default=5, help="Max results (default 5)")
    bp_search.add_argument(
        "--kind",
        choices=["snapshot", "factory", "recipe"],
        action="append",
        help="Filter by entry kind (repeatable)",
    )
    bp_search.add_argument(
        "--tag",
        action="append",
        help="Require at least one of the given tags (repeatable)",
    )

    bp_show = bp_sub.add_parser("show", help="Resolve an entry and print its prompt")
    bp_show.add_argument("entry_id", help="Blueprint entry id")

    evidence_parser = subparsers.add_parser(
        "evidence",
        help="Check a run evidence pack offline with only a public key (SPEC-29)",
    )
    evidence_sub = evidence_parser.add_subparsers(dest="evidence_command")
    evidence_verify = evidence_sub.add_parser(
        "verify",
        help="Verify a pack file: exit 0 trusted, 1 not trusted, 2 a file could not be read",
    )
    evidence_verify.add_argument("pack", help="Run evidence pack file (DSSE envelope JSON)")
    evidence_verify.add_argument(
        "--public-key", required=True, help="File with the 32 raw Ed25519 public key bytes or their base64"
    )
    evidence_verify.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="SOURCE_ID=FILE",
        help="Bytes of one recorded source, to check its digest and quoted spans (repeatable)",
    )
    evidence_verify.add_argument(
        "--output", help="File with the run output, to check against the subject digest"
    )
    evidence_verify.add_argument("--json", action="store_true", help="Print the report as JSON")

    args = parser.parse_args()

    if args.command == "inspect":
        _inspect()
    elif args.command == "docs":
        sub = getattr(args, "docs_command", None)
        if sub == "search":
            _docs_search(
                query=" ".join(args.query),
                k=args.k,
                kinds=tuple(args.kind) if args.kind else None,
            )
        elif sub == "show":
            _docs_show(entry_id=args.entry_id)
        elif sub == "serve":
            _docs_serve()
        elif sub == "export-okf":
            try:
                _docs_export_okf(output=args.output, repo_root=args.repo_root)
            except (ValueError, OSError, ImportError) as exc:
                parser.error(str(exc))
        else:
            docs_parser.print_help()
    elif args.command == "blueprint":
        sub = getattr(args, "blueprint_command", None)
        if sub == "list":
            _blueprint_list(kinds=tuple(args.kind) if args.kind else None)
        elif sub == "search":
            _blueprint_search(
                query=" ".join(args.query),
                k=args.k,
                kinds=tuple(args.kind) if args.kind else None,
                tags=tuple(args.tag) if args.tag else None,
            )
        elif sub == "show":
            _blueprint_show(entry_id=args.entry_id)
        else:
            bp_parser.print_help()
    elif args.command == "evidence":
        if getattr(args, "evidence_command", None) == "verify":
            _evidence_verify(
                pack=args.pack,
                public_key=args.public_key,
                sources=args.source,
                output=args.output,
                as_json=args.json,
            )
        else:
            evidence_parser.print_help()
    else:
        parser.print_help()


def _evidence_verify(
    *, pack: str, public_key: str, sources: list[str], output: str | None, as_json: bool
) -> None:
    """Verify a run evidence pack file and exit with the verdict."""
    import sys
    from pathlib import Path

    from cemaf.run_evidence.command import ExitCode, verify_pack_file

    exit_code, text = verify_pack_file(
        pack_path=Path(pack),
        public_key_path=Path(public_key),
        source_arguments=sources,
        output_path=None if output is None else Path(output),
        as_json=as_json,
    )
    stream = sys.stderr if exit_code is ExitCode.UNREADABLE else sys.stdout
    encoding = stream.encoding or "utf-8"
    print(text.encode(encoding, errors="backslashreplace").decode(encoding), file=stream)
    sys.exit(int(exit_code))


def _docs_export_okf(*, output: str, repo_root: str | None) -> None:
    from pathlib import Path

    from cemaf.meta.okf import build_cemaf_okf_bundle

    root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[2]
    if not (root / "docs").is_dir() or not (root / "src" / "cemaf").is_dir():
        raise ValueError("Pass --repo-root pointing to a CEMAF checkout with docs/ and src/cemaf/")
    bundle = build_cemaf_okf_bundle(repo_root=root)
    destination = bundle.write(output)
    print(f"Exported {len(bundle.documents)} concepts to {destination}")
    print(f"Bundle revision: {bundle.revision}")


def _inspect() -> None:
    """Dynamically introspect and display framework capabilities."""
    from cemaf.core.enums import MemoryScope, NodeType, ToolRiskLevel
    from cemaf.evals.protocols import EvalMetric

    print(f"CEMAF v{__version__}")
    print()

    # Node types — from actual enum
    print("Node Types:")
    for nt in NodeType:
        print(f"  {nt.value}")

    print()
    print("Tool Risk Levels:")
    for rl in ToolRiskLevel:
        print(f"  {rl.value}")

    print()
    print("Eval Metrics:")
    for em in EvalMetric:
        print(f"  {em.value}")

    print()
    print("Memory Scopes:")
    for ms in MemoryScope:
        print(f"  {ms.value}")

    print()
    print("Protocols (bring your own):")
    _list_protocols()

    print()
    print("Entry points:")
    print("  cemaf.create_executor(agent_registry=...) -> DAGExecutor")
    print("  cemaf.meta.bootstrap.create_meta_executor(...) -> DAGExecutor")
    print()
    print("Quick start:")
    print("  from cemaf import create_executor, AgentRegistry, DAG, Node")
    print("  See: examples/hello_world.py")


def _docs_search(
    *,
    query: str,
    k: int,
    kinds: tuple[str, ...] | None,
) -> None:
    """Search CEMAF docs and print ranked results."""
    from cemaf.docs_api import build_default_index
    from cemaf.docs_api.index import DocEntryKind

    index = build_default_index()
    kind_filter: tuple[DocEntryKind, ...] | None = None
    if kinds:
        kind_filter = tuple(DocEntryKind(k) for k in kinds)

    results = index.search(query=query, k=k, kinds=kind_filter)
    if not results:
        print(f"No matches for: {query}")
        return
    print(f"Query: {query}   ({len(results)} result(s), index size {len(index)})\n")
    for entry, score in results:
        print(f"  [{score:5.1f}]  {entry.kind.value:<8}  {entry.title}")
        print(f"            id: {entry.id}")
        if entry.anchors:
            print(f"            anchors: {', '.join(entry.anchors[:3])}")
        print()
    print("Show full body:  cemaf docs show <id>")


def _docs_show(*, entry_id: str) -> None:
    """Print one entry's full body."""
    from cemaf.docs_api import build_default_index

    index = build_default_index()
    entry = index.get(entry_id)
    if entry is None:
        print(f"No entry with id: {entry_id}")
        return
    print(f"# {entry.title}")
    print(f"id:     {entry.id}")
    print(f"kind:   {entry.kind.value}")
    print(f"source: {entry.source}")
    if entry.path:
        print(f"path:   {entry.path}")
    print()
    print(entry.body)


def _blueprint_list(*, kinds: tuple[str, ...] | None) -> None:
    """Print every entry in the env-configured library."""
    from cemaf.blueprint.factories import create_blueprint_library_from_env
    from cemaf.blueprint.library import BlueprintEntryKind

    library = create_blueprint_library_from_env()
    if len(library) == 0:
        print("Library is empty. Set CEMAF_BLUEPRINT_CATALOG to a JSON catalog path.")
        return

    kind_filter: set[BlueprintEntryKind] | None = None
    if kinds:
        kind_filter = {BlueprintEntryKind(k) for k in kinds}

    shown = 0
    for entry in library:
        if kind_filter is not None and entry.kind not in kind_filter:
            continue
        print(f"  [{entry.kind.value:<8}]  {entry.title}")
        print(f"              id: {entry.id}")
        if entry.tags:
            print(f"              tags: {', '.join(entry.tags)}")
        print()
        shown += 1
    print(f"{shown} shown, {len(library)} total")


def _blueprint_search(
    *,
    query: str,
    k: int,
    kinds: tuple[str, ...] | None,
    tags: tuple[str, ...] | None,
) -> None:
    """Search the env-configured library."""
    from cemaf.blueprint.factories import create_blueprint_library_from_env
    from cemaf.blueprint.library import BlueprintEntryKind

    library = create_blueprint_library_from_env()
    kind_filter: tuple[BlueprintEntryKind, ...] | None = None
    if kinds:
        kind_filter = tuple(BlueprintEntryKind(k) for k in kinds)

    results = library.search(query=query, k=k, kinds=kind_filter, tags=tags)
    if not results:
        print(f"No matches for: {query}")
        return
    print(f"Query: {query}   ({len(results)} result(s), library size {len(library)})\n")
    for entry, score in results:
        print(f"  [{score:5.1f}]  {entry.kind.value:<8}  {entry.title}")
        print(f"            id: {entry.id}")
        if entry.tags:
            print(f"            tags: {', '.join(entry.tags)}")
        print()
    print("Show prompt:  cemaf blueprint show <id>")


def _blueprint_show(*, entry_id: str) -> None:
    """Resolve an entry and print its rendered prompt."""
    from cemaf.blueprint.factories import create_blueprint_library_from_env
    from cemaf.blueprint.library import BlueprintNotFound, BlueprintResolutionError

    library = create_blueprint_library_from_env()
    try:
        blueprint = library.resolve(entry_id=entry_id)
    except BlueprintNotFound:
        print(f"No entry with id: {entry_id}")
        return
    except BlueprintResolutionError as exc:
        print(f"Entry {entry_id!r} failed to resolve: {exc}")
        return

    entry = library.get(entry_id)
    assert entry is not None
    print(f"# {entry.title}")
    print(f"id:     {entry.id}")
    print(f"kind:   {entry.kind.value}")
    print(f"source: {entry.source}")
    if entry.tags:
        print(f"tags:   {', '.join(entry.tags)}")
    print()
    print("--- Rendered Prompt ---")
    print(blueprint.to_prompt())


def _docs_serve() -> None:
    """Run an MCP stdio server exposing the CEMAF docs index."""
    import asyncio

    from cemaf.docs_api import build_default_index
    from cemaf.docs_api.mcp_server import create_docs_mcp_server
    from cemaf.mcp.transport.stdio import StdioTransport

    index = build_default_index()
    server = create_docs_mcp_server(index=index, transport=StdioTransport())
    asyncio.run(server.serve())


def _list_protocols() -> None:
    """Discover @runtime_checkable protocols from key modules."""
    import inspect

    from cemaf import agents, context, evals, events, llm, memory, tools

    modules = [agents, tools, evals, context, llm, memory, events]
    seen: set[str] = set()

    for mod in modules:
        for name in dir(mod):
            obj = getattr(mod, name)
            if inspect.isclass(obj) and hasattr(obj, "__protocol_attrs__") and name not in seen:
                seen.add(name)
                mod_name = getattr(mod, "__name__", "")
                short = mod_name.replace("cemaf.", "")
                print(f"  {short}.{name}")


if __name__ == "__main__":
    main()
