"""Smoke test: recall and lookup over the synthetic Codex memory fixture.

Run with `pytest` from tools/adapters/codex, or directly:
    python tests/test_smoke.py
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from codex_adapter.store import CodexMemoryStore  # noqa: E402

FIXTURE = HERE / "fixtures" / "memories"
NEVER_AT_RUNTIME = {"scope", "access", "checksum"}  # RUNTIME.md 1.2


def _snapshot(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_loads_only_native_memory_files():
    paths = sorted(m.path for m in CodexMemoryStore(FIXTURE).load_all())
    assert paths == [
        "MEMORY.md",
        "memory_summary.md",
        "rollout_summaries/2026-11-02T09-15-30-aB3x-northwind_ci_flaky_tests.md",
        "rollout_summaries/2026-11-20T14-05-00-Zk91-status_update_schedule.md",
    ]


def test_recall_returns_runtime_shape():
    store = CodexMemoryStore(FIXTURE)
    results = store.recall("flaky integration tests", tags=["codex:rollout-summary"])["results"]
    assert len(results) == 1
    top = results[0]
    assert top["score"] > 0 and "highlight" in top
    mem = top["memory"]
    assert mem["title"] == "Flaky integration tests in northwind CI"
    assert mem["media_type"] == "text/markdown"
    assert mem["created_at"] == "2026-11-02T09:15:30Z"
    assert mem["updated_at"] == "2026-11-02T10:02:11Z"
    assert mem["auditable"] is False
    assert uuid.UUID(mem["identifier"]) and mem["identifier"] == mem["identifier"].lower()
    assert mem["rev"]
    # Codex's header lines are metadata, not body, and the transcript path is not exposed.
    assert mem["body"].startswith("# Flaky integration tests")
    assert "rollout_path" not in mem["body"] and "rollout-fixture" not in str(mem)
    assert mem[".codex.thread_id"] == "019aa000-0000-7000-8000-000000000001"
    assert mem[".codex.git_branch"] == "fix/ci-ports"
    assert mem["links"] == [{
        "rel": "derived_from",
        "type": "transcript",
        "target": "codex-thread:019aa000-0000-7000-8000-000000000001",
        "dangling": True,
    }]
    assert "provenance" not in mem
    assert not NEVER_AT_RUNTIME & mem.keys()


def test_recall_ranking_filters_and_paging():
    store = CodexMemoryStore(FIXTURE)
    ranked = store.recall("status updates Friday")["results"]
    assert ranked[0]["memory"]["path"] in {
        "memory_summary.md",
        "rollout_summaries/2026-11-20T14-05-00-Zk91-status_update_schedule.md",
    }
    assert store.recall("zebra")["results"] == []  # raw_memories.md is not served
    assert store.recall("xyzzyplugh")["results"] == []

    by_prefix = store.recall("northwind", path_prefix="rollout_summaries/")["results"]
    assert by_prefix and all(r["memory"]["path"].startswith("rollout_summaries/") for r in by_prefix)

    recent = store.recall("northwind", created_after="2026-11-10T00:00:00Z",
                          tags=["codex:rollout-summary"])["results"]
    assert recent == []  # the only matching rollout summary dates from 2026-11-02

    first = store.recall("northwind", limit=1)
    assert len(first["results"]) == 1 and first["next_cursor"] == "1"
    second = store.recall("northwind", limit=1, cursor=first["next_cursor"])
    assert second["results"][0]["memory"]["identifier"] != first["results"][0]["memory"]["identifier"]


def test_lookup_by_identifier_and_rev():
    store = CodexMemoryStore(FIXTURE)
    mem = store.recall("flaky integration tests", tags=["codex:rollout-summary"])["results"][0]["memory"]

    assert store.lookup(mem["identifier"]) == {"results": [{"memory": mem}]}
    assert store.lookup(mem["identifier"], rev=mem["rev"]) == {"results": [{"memory": mem}]}
    assert store.lookup(mem["identifier"], origin=store.origin)["results"]

    not_found = {"error": "not_found"}
    assert store.lookup(mem["identifier"], rev="0000000000000000") == not_found
    assert store.lookup(mem["identifier"], origin="store:someone-else") == not_found
    assert store.lookup(str(uuid.uuid4())) == not_found


def test_identifiers_and_revs_are_deterministic():
    a = {m.path: (m.identifier, m.rev) for m in CodexMemoryStore(FIXTURE).load_all()}
    b = {m.path: (m.identifier, m.rev) for m in CodexMemoryStore(FIXTURE).load_all()}
    assert a == b
    assert len({i for i, _ in a.values()}) == len(a)

    # A rollout summary's identifier comes from its thread id, not its origin or path.
    other = CodexMemoryStore(FIXTURE, origin="store:another-origin")
    rollout = "rollout_summaries/2026-11-02T09-15-30-aB3x-northwind_ci_flaky_tests.md"
    assert {m.path: m.identifier for m in other.load_all()}[rollout] == a[rollout][0]

    # rev is the hash of the file's bytes.
    expected = hashlib.sha256((FIXTURE / rollout).read_bytes()).hexdigest()[:16]
    assert a[rollout][1] == expected


def test_info_declares_unsupported_calls():
    info = CodexMemoryStore(FIXTURE).capability()
    calls = info["runtime"]["calls"]
    assert calls == {"remember": False, "recall": True, "lookup": True,
                     "forget": False, "observe": False, "decorate": False}
    assert info["read_only"] is True and info["profiles"] == []
    assert info["store"]["memory_count"] == 4
    assert info["origin"].startswith("store:")


def test_adapter_never_writes():
    before = _snapshot(FIXTURE)
    store = CodexMemoryStore(FIXTURE)
    store.capability()
    store.recall("northwind")
    store.lookup(store.load_all()[0].identifier)
    assert _snapshot(FIXTURE) == before


def test_missing_directory_is_empty_not_created(tmp_path=None):
    missing = (tmp_path or HERE) / "does-not-exist"
    store = CodexMemoryStore(missing)
    assert store.load_all() == [] and store.recall("x") == {"results": []}
    assert not missing.exists()


def test_remember_is_refused_when_read_only():
    before = _snapshot(FIXTURE)
    result = CodexMemoryStore(FIXTURE).remember("should not be written")
    assert result == {"receipt": {"outcome": "rejected", "reason": "forbidden"}}
    assert _snapshot(FIXTURE) == before


def test_remember_then_recall_and_lookup():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "memories"
        shutil.copytree(FIXTURE, work)
        native_before = {k: v for k, v in _snapshot(work).items()}
        store = CodexMemoryStore(work, writable=True)

        made = store.remember("The staging database is called quokka-db.",
                              title="Staging database name", tags=["infra"])
        assert made["receipt"] == {"outcome": "created"}
        assert uuid.UUID(made["identifier"]).version == 4 and made["rev"]

        # Codex's own files are untouched; the memory lives in the extension folder.
        after = _snapshot(work)
        assert {k: after[k] for k in native_before} == native_before
        assert f"extensions/omp/resources/{made['identifier']}.md" in after
        assert "extensions/omp/instructions.md" in after

        hit = store.recall("quokka")["results"]
        assert len(hit) == 1
        mem = hit[0]["memory"]
        assert mem["identifier"] == made["identifier"] and mem["rev"] == made["rev"]
        assert mem["title"] == "Staging database name"
        assert mem["tags"] == ["omp:remembered", "infra"]
        assert mem["body"] == "The staging database is called quokka-db.\n"
        assert mem["provenance"][0]["kind"] == "agent" and mem["auditable"] is False
        assert not NEVER_AT_RUNTIME & mem.keys()

        assert store.lookup(made["identifier"], rev=made["rev"]) == {"results": [{"memory": mem}]}
        # A second, read-only store over the same directory sees the same memory.
        assert CodexMemoryStore(work).lookup(made["identifier"])["results"][0]["memory"] == mem

        calls = store.capability()["runtime"]["calls"]
        assert calls["remember"] is True and calls["forget"] is False
        assert store.capability()["read_only"] is False

        rejected = {"receipt": {"outcome": "rejected", "reason": "invalid"}}
        assert store.remember("   ") == rejected
        assert store.remember("revise", identifier=made["identifier"], supersedes=[made["rev"]]) == rejected


def test_mcp_server_adds_remember_only_with_allow_write():
    try:
        from codex_adapter.server import create_mcp
    except ImportError:
        print("  (mcp not installed: skipping MCP server check)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        tools = asyncio.run(create_mcp(tmp, allow_write=True).list_tools())
        assert sorted(t.name for t in tools) == ["omp_info", "omp_lookup", "omp_recall", "omp_remember"]


def test_mcp_server_exposes_exactly_three_tools():
    try:
        from codex_adapter.server import create_mcp
    except ImportError:
        print("  (mcp not installed: skipping MCP server check)")
        return
    mcp = create_mcp(FIXTURE)
    tools = asyncio.run(mcp.list_tools())
    assert sorted(t.name for t in tools) == ["omp_info", "omp_lookup", "omp_recall"]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"ok  {name}")
    print(f"{len(tests)} passed")
