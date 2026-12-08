# OMP Codex Adapter (prototype)

Runtime MCP adapter for **[SPEC.md v0.6](../../../SPEC.md)** + **[RUNTIME.md v0.1](../../../RUNTIME.md)** that serves **OpenAI Codex's native Markdown memory** as OMP memory objects.

It is **read-only by default**: it implements `recall` and `lookup`, declares everything else unsupported, and never writes to the memory directory. An opt-in `--allow-write` flag adds a create-only `remember` (see *Write mode*). It claims no conformance profile yet (see *Limitations*).

## What it bridges

Codex generates its memory as Markdown under a memory root (`$CODEX_HOME/memories/`, or `$CODEX_HOME/memories_v2/` in a fresh Codex home). The adapter reads three kinds of file:

| Codex file | OMP memory | Tag |
|---|---|---|
| `memory_summary.md` | one memory, whole file as `body` | `codex:memory-summary` |
| `MEMORY.md` (v1 layout only) | one memory, whole file as `body` | `codex:memory-handbook` |
| `rollout_summaries/<stem>.md` | one memory per file; the `key: value` header lines become metadata, the rest is `body` | `codex:rollout-summary` |

`raw_memories.md`, `skills/`, `extensions/` and anything else in the directory are not served.

Field mapping:

| OMP field | Source |
|---|---|
| `identifier` | UUIDv5. Rollout summaries: from the `thread_id` header. Documents: from origin + relative path |
| `rev` | first 16 hex digits of the SHA-256 of the file's bytes |
| `media_type` | `text/markdown` |
| `created_at` | rollout summaries: the timestamp in the file name; documents: file creation (else modification) time |
| `updated_at` | the `updated_at` header of a rollout summary |
| `title` | first Markdown heading, else the slug in the file name |
| `path` | path relative to the memory directory |
| `links` | `derived_from` the source thread (`codex-thread:<thread_id>`), marked `dangling` because the transcript is not read or exported |
| `.codex.thread_id`, `.codex.cwd`, `.codex.git_branch` | extension fields from the header lines |
| `auditable` | always `false`: the files do not say who wrote them, so `provenance` is omitted (SPEC.md 3.1) |

`scope`, `access` and `checksum` are never returned (RUNTIME.md 1.2). The header's `rollout_path` (a local transcript path) is not exposed.

## Install

```bash
uv pip install -e tools/adapters/codex
# or
pip install -e tools/adapters/codex
```

Requires `mcp>=1.2.0` only. No vector DB, no embedding model, no YAML parser.

## Usage

The memory directory is **always supplied explicitly**, with `--memory-dir` or `OMP_MEMORY_DIR`. The adapter does not look for `~/.codex` on its own.

```bash
# try it against the synthetic fixture
omp-codex --memory-dir tools/adapters/codex/tests/fixtures/memories info
omp-codex --memory-dir tools/adapters/codex/tests/fixtures/memories recall "flaky tests"
omp-codex --memory-dir tools/adapters/codex/tests/fixtures/memories lookup <identifier> [--rev <rev>]

# MCP stdio server (the default command)
omp-codex --memory-dir /path/to/codex/memories serve
```

Register it with Codex:

```bash
codex mcp add omp-codex -- omp-codex --memory-dir /path/to/codex/memories serve
```

or in `~/.codex/config.toml`:

```toml
[mcp_servers.omp-codex]
command = "omp-codex"
args = ["--memory-dir", "/path/to/codex/memories", "serve"]
```

## MCP tools

| Tool | OMP call | What it does |
|---|---|---|
| `omp_info` | capability (RUNTIME.md 4.7) | origin, supported calls, store status, limitations |
| `omp_recall` | `recall` (4.2) | `query` + filters `tags` (all must match), `path_prefix`, `created_after`, `created_before`, `limit`, `cursor` → `{results: [{memory, score, highlight}], next_cursor?}` |
| `omp_lookup` | `lookup` (4.3) | exact fetch by `identifier` (+ optional `rev`, `origin`) → `{results: [{memory}]}` or `{error: "not_found"}` |

By default `omp_info` declares `remember`, `forget`, `observe` and `decorate` as `false`, and there are no tools for them.

Recall is lexical: query tokens are counted in the title (weighted ×2) and body. `valid_at` is accepted and has no effect, because Codex memories carry no validity window.

## Write mode (opt-in)

```bash
omp-codex --memory-dir /path/to/memories --allow-write serve
omp-codex --memory-dir /path/to/memories --allow-write remember --body "..." --title "..." --tags a,b
```

With `--allow-write` the server also exposes `omp_remember` (RUNTIME.md 4.1, **create only**) and `omp_info` reports `remember: true`.

- A new memory is one Markdown file with front matter at `extensions/omp/resources/<uuid>.md`, plus a one-time `extensions/omp/instructions.md`. `extensions/<name>/` is the folder Codex reserves for external memory sources; Codex's own generated files are never modified.
- The server mints `identifier` (UUIDv4), `created_at` and `provenance`; `rev` is the hash of the written file. The response is `{identifier, rev, receipt: {outcome: "created"}}`.
- Remembered memories are tagged `omp:remembered` and are returned by `omp_recall` and `omp_lookup` immediately.
- Revising (`identifier` + `supersedes`) is rejected with `reason: "invalid"`; a write to a read-only server is rejected with `reason: "forbidden"`.
- Not tested against a running Codex: the adapter does not take Codex's `<root>.lock`, and whether Codex's consolidation picks the files up has not been verified.

## Demo

```bash
python tools/adapters/codex/demo/server.py        # http://127.0.0.1:8765
```

A single-page local demo that drives the adapter over real MCP stdio. It serves a scratch copy of the synthetic fixture (`demo/.work/`, rebuilt on every start) in write mode. With `--memory-dir <dir>` it serves that directory read-only instead.

## Limitations

- **No `forget`, revisions, export or consolidation.** `remember` exists only in write mode and only creates. Without `forget` the adapter does not meet RUNTIME.md's `runtime` profile, and without an export it does not claim SPEC.md's `minimal` profile; `omp_info` reports `"profiles": []`.
- **Identifiers of Codex's own files are derived, not minted.** Codex has no per-memory id. Rollout summaries use the thread id, which is stable across renames. `memory_summary.md` and `MEMORY.md` use origin + path, which RUNTIME.md 3.1 does not allow; a later version needs a sidecar that mints and stores UUIDs.
- **No revision history.** `rev` changes whenever Codex rewrites a file, but only the revision on disk can be looked up, and `ancestors` / `supersedes` are not reported. Two reads of an unchanged file give the same `rev`.
- **Coarse granularity.** `memory_summary.md` and `MEMORY.md` are each one memory, not split into individual facts.
- **Origin is derived from the directory path** (hashed) unless `--origin` is given, so moving the directory changes the origin and the two document identifiers. SPEC.md 4.1 asks for an id generated once per store.
- **No checksum, scope or tombstones; no provenance on Codex's own files.** Remembered memories record only an unnamed MCP client as author, so nothing is `auditable`. Memories Codex has dropped simply disappear; nothing records that they were forgotten.
- **Codex layout is read as found at `openai/codex` main, 2026-12-08.** Codex describes these files as generated state, and their format may change.
- **`memories.disable_on_external_context`:** if this Codex setting is on, a thread that calls an MCP server may be excluded from Codex's own memory generation.

## Development

```bash
cd tools/adapters/codex
python -m pytest            # smoke test over tests/fixtures/memories (synthetic data)
python tests/test_smoke.py  # same checks without pytest
```
