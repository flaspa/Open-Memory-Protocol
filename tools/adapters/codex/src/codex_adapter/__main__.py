"""CLI entrypoint: omp-codex. Parity with the MCP tools.

Global options (before the subcommand): --memory-dir, --origin
Subcommands: serve (default), info, recall, lookup

Exit codes: 0 on success, 1 on not_found, 2 on usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from codex_adapter import __version__


def _jprint(obj: Any) -> None:
    json.dump(obj, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")


def _store(args: argparse.Namespace):
    from codex_adapter.server import MEMORY_DIR_ENV
    from codex_adapter.store import CodexMemoryStore
    import os

    memory_dir = args.memory_dir or os.environ.get(MEMORY_DIR_ENV)
    if not memory_dir:
        sys.stderr.write(f"error: pass --memory-dir or set {MEMORY_DIR_ENV}\n")
        sys.exit(2)
    return CodexMemoryStore(memory_dir, origin=args.origin)


def cmd_serve(args: argparse.Namespace) -> None:
    from codex_adapter.server import run

    try:
        run(memory_dir=args.memory_dir, origin=args.origin)
    except ValueError as e:
        sys.stderr.write(f"error: {e}\n")
        sys.exit(2)


def cmd_info(args: argparse.Namespace) -> None:
    info = _store(args).capability()
    info["version"] = __version__
    _jprint(info)


def cmd_recall(args: argparse.Namespace) -> None:
    tags = [t.strip() for v in (args.tags or []) for t in v.split(",") if t.strip()] or None
    _jprint(
        _store(args).recall(
            args.query,
            tags=tags,
            path_prefix=args.path_prefix,
            created_after=args.created_after,
            created_before=args.created_before,
            limit=args.limit,
            cursor=args.cursor,
        )
    )


def cmd_lookup(args: argparse.Namespace) -> None:
    result = _store(args).lookup(args.identifier, rev=args.rev)
    _jprint(result)
    if result.get("error"):
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="omp-codex",
        description="Read-only OMP adapter for OpenAI Codex's Markdown memory",
    )
    p.add_argument("--memory-dir", default=None, help="Codex memory directory (required; or $OMP_MEMORY_DIR)")
    p.add_argument("--origin", default=None, help="Override the store origin (default: derived from memory dir)")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", metavar="<command>")

    sub.add_parser("serve", help="Run the MCP stdio server (default)").set_defaults(func=cmd_serve)
    sub.add_parser("info", help="Capability declaration as JSON (MCP: omp_info)").set_defaults(func=cmd_info)

    s = sub.add_parser("recall", help="Search memories (MCP: omp_recall)")
    s.add_argument("query", help="Free-text query")
    s.add_argument("--tags", action="append", default=None, help="Comma-separated tags (all must match); repeatable")
    s.add_argument("--path-prefix", default=None)
    s.add_argument("--created-after", default=None, help="ISO 8601 lower bound on created_at")
    s.add_argument("--created-before", default=None, help="ISO 8601 upper bound on created_at")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--cursor", default=None)
    s.set_defaults(func=cmd_recall)

    s = sub.add_parser("lookup", help="Exact fetch by identifier (MCP: omp_lookup)")
    s.add_argument("identifier")
    s.add_argument("--rev", default=None, help="Pin to an exact rev")
    s.set_defaults(func=cmd_lookup)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    getattr(args, "func", cmd_serve)(args)


if __name__ == "__main__":
    main()
