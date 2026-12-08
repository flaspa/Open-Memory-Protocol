"""MCP server exposing OMP runtime tools over Codex's Markdown memory.

Read-only by default; `allow_write=True` adds `omp_remember` (create only).
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

try:  # mcp 2.x, where FastMCP was renamed to MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP  # type: ignore[attr-defined]
except (ModuleNotFoundError, ImportError):
    from mcp.server.fastmcp import FastMCP  # type: ignore[no-redef]

from codex_adapter.store import CodexMemoryStore

log = logging.getLogger(__name__)

MEMORY_DIR_ENV = "OMP_MEMORY_DIR"


def resolve_memory_dir(cli_dir: str | None) -> Path:
    """Explicit only: --memory-dir, else $OMP_MEMORY_DIR. Never auto-detected."""
    chosen = cli_dir or os.environ.get(MEMORY_DIR_ENV)
    if not chosen:
        raise ValueError(
            f"a memory directory is required: pass --memory-dir or set {MEMORY_DIR_ENV}. "
            "This adapter does not look for Codex's memory directory on its own."
        )
    return Path(chosen).expanduser().resolve()


def create_mcp(memory_dir: str | Path, origin: str | None = None,
               allow_write: bool = False) -> FastMCP:
    store = CodexMemoryStore(memory_dir, origin=origin, writable=allow_write)

    mcp = FastMCP(
        name="omp-codex",
        instructions=(
            "Open Memory Protocol (OMP) adapter for OpenAI Codex's native Markdown "
            "memory (memory_summary.md, MEMORY.md, rollout_summaries/). "
            "Use omp_recall to search and omp_lookup to fetch one memory by identifier. "
            + ("Use omp_remember to save a new memory. forget is not supported; "
               if allow_write else "remember and forget are not supported; ")
            + "omp_info declares what is."
        ),
    )

    @mcp.tool()
    def omp_info() -> dict[str, Any]:
        """Capability declaration: which OMP runtime calls this adapter supports."""
        return store.capability()

    @mcp.tool()
    def omp_recall(
        query: str,
        tags: list[str] | None = None,
        path_prefix: str | None = None,
        created_after: str | None = None,
        created_before: str | None = None,
        valid_at: str | None = None,
        limit: int = 10,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Search Codex memories by free text. Returns {results: [{memory, score, highlight}]}.

        Filters: tags (all must match; codex:memory-summary, codex:memory-handbook,
        codex:rollout-summary), path_prefix, created_after/created_before (ISO 8601).
        """
        return store.recall(
            query,
            tags=tags,
            path_prefix=path_prefix,
            created_after=created_after,
            created_before=created_before,
            valid_at=valid_at,
            limit=limit,
            cursor=cursor,
        )

    @mcp.tool()
    def omp_lookup(
        identifier: str,
        rev: str | None = None,
        origin: str | None = None,
    ) -> dict[str, Any]:
        """Exact fetch by identifier. Returns {results: [{memory}]} or {error: "not_found"}."""
        return store.lookup(identifier, rev=rev, origin=origin)

    if allow_write:
        @mcp.tool()
        def omp_remember(
            body: str,
            title: str | None = None,
            tags: list[str] | None = None,
            media_type: str | None = None,
            identifier: str | None = None,
            supersedes: list[str] | None = None,
            session_id: str | None = None,
        ) -> dict[str, Any]:
            """Save a new memory. Returns {identifier, rev, receipt: {outcome: "created"}}.

            Create only: passing identifier or supersedes (a revision) is rejected with
            reason "invalid". identifier, rev, created_at and provenance are set by the server.
            """
            return store.remember(body, title=title, tags=tags, media_type=media_type,
                                  identifier=identifier, supersedes=supersedes)

    mcp._omp_store = store  # type: ignore[attr-defined]  # reachable for tests
    return mcp


def run(memory_dir: str | None = None, origin: str | None = None,
        allow_write: bool = False) -> None:
    """Start the MCP stdio server."""
    logging.basicConfig(
        level=os.environ.get("OMP_LOG_LEVEL", "INFO").upper(),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    dir_path = resolve_memory_dir(memory_dir)
    log.info("omp-codex: memory_dir=%s origin=%s allow_write=%s",
             dir_path, origin or "(derived)", allow_write)
    create_mcp(dir_path, origin=origin, allow_write=allow_write).run(transport="stdio")
