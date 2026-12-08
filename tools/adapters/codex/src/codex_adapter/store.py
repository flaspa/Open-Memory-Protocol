"""Read-only store: projects Codex's native Markdown memory files as OMP memories.

Codex writes its memory as generated Markdown under a memory root
(`$CODEX_HOME/memories/` or `$CODEX_HOME/memories_v2/`):

    memory_summary.md            consolidated summary injected into sessions
    MEMORY.md                    consolidated handbook (v1 layout only)
    rollout_summaries/<stem>.md  one summary per source thread

This store never writes. Codex's files carry no per-memory identifier,
revision or checksum, so the prototype derives them on every read:

- identifier: UUIDv5. Rollout summaries key on the `thread_id` header line;
  the two consolidated documents key on origin + relative path.
- rev: the first 16 hex digits of the SHA-256 of the file's bytes.

The memory directory is always supplied explicitly; nothing is auto-detected.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = "0.6"

# Fixed namespace so identifiers are reproducible across machines and runs.
OMP_CODEX_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://openmemoryprotocol.org/adapters/codex")

SUMMARY_FILE = "memory_summary.md"
HANDBOOK_FILE = "MEMORY.md"
ROLLOUT_DIR = "rollout_summaries"

TAG_SUMMARY = "codex:memory-summary"
TAG_HANDBOOK = "codex:memory-handbook"
TAG_ROLLOUT = "codex:rollout-summary"

# Header lines Codex writes at the top of a rollout summary, before a blank line.
_HEADER_KEYS = ("thread_id", "updated_at", "rollout_path", "cwd", "git_branch")
_HEADER_RE = re.compile(r"^(%s):\s?(.*)$" % "|".join(_HEADER_KEYS))
# Rollout file stem: <YYYY-MM-DDTHH-MM-SS>-<4 chars>[-<slug>]
_STEM_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})(?:-[A-Za-z0-9]{4})?(?:-(.+))?$")
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def _to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _file_time_iso(path: Path) -> str:
    st = path.stat()
    ts = getattr(st, "st_birthtime", None) or st.st_mtime
    return _to_iso(datetime.fromtimestamp(ts, tz=timezone.utc))


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text or "")]


@dataclass
class Memory:
    """One Codex memory file projected as an OMP memory object."""

    identifier: str
    rev: str
    body: str
    created_at: str
    path: str
    title: str
    tags: list[str]
    media_type: str = "text/markdown"
    updated_at: str | None = None
    links: list[dict[str, Any]] = field(default_factory=list)
    extensions: dict[str, Any] = field(default_factory=dict)

    def to_runtime(self) -> dict[str, Any]:
        """Harness shape of RUNTIME.md 4.0.

        Never carries scope, access or checksum (RUNTIME.md 1.2). `provenance`
        is left out because the files do not say who wrote them (SPEC.md 3.1),
        which is also why `auditable` is false.
        """
        d: dict[str, Any] = {
            "identifier": self.identifier,
            "rev": self.rev,
            "media_type": self.media_type,
            "body": self.body,
            "title": self.title,
            "tags": list(self.tags),
            "path": self.path,
            "created_at": self.created_at,
        }
        if self.updated_at:
            d["updated_at"] = self.updated_at
        if self.links:
            d["links"] = [dict(link) for link in self.links]
        d["auditable"] = False
        d.update(self.extensions)
        return d


class CodexMemoryStore:
    """Read-only view over one explicitly supplied Codex memory directory."""

    def __init__(self, memory_dir: str | Path, *, origin: str | None = None):
        if not memory_dir:
            raise ValueError("memory_dir is required; this adapter never auto-detects it")
        self.memory_dir = Path(memory_dir).expanduser().resolve()
        # SPEC.md 4.1 asks for an id generated once per store. A read-only
        # adapter has nowhere to persist one, so the default is derived from
        # the directory path (hashed, so the path itself is not disclosed).
        self.origin = origin or "store:" + str(
            uuid.uuid5(OMP_CODEX_NAMESPACE, "memory-dir:" + self.memory_dir.as_posix())
        )

    # ----- discovery -----

    def _memory_files(self) -> list[Path]:
        root = self.memory_dir
        if not root.is_dir():
            return []
        files = [root / SUMMARY_FILE, root / HANDBOOK_FILE]
        rollouts = root / ROLLOUT_DIR
        if rollouts.is_dir():
            files.extend(sorted(rollouts.glob("*.md")))
        return [p for p in files if p.is_file() and not p.is_symlink()]

    # ----- parsing -----

    def _load(self, path: Path) -> Memory | None:
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        rel = path.relative_to(self.memory_dir).as_posix()
        rev = hashlib.sha256(raw).hexdigest()[:16]
        if rel.startswith(ROLLOUT_DIR + "/"):
            return self._load_rollout(path, rel, text, rev)
        return self._load_document(path, rel, text, rev)

    def _load_document(self, path: Path, rel: str, text: str, rev: str) -> Memory:
        is_summary = rel == SUMMARY_FILE
        return Memory(
            identifier=str(uuid.uuid5(OMP_CODEX_NAMESPACE, f"{self.origin}/{rel}")),
            rev=rev,
            body=text,
            created_at=_file_time_iso(path),
            path=rel,
            title="Codex memory summary" if is_summary else "Codex memory handbook",
            tags=[TAG_SUMMARY if is_summary else TAG_HANDBOOK],
        )

    def _load_rollout(self, path: Path, rel: str, text: str, rev: str) -> Memory:
        header, body = _split_rollout_header(text)
        stem = path.stem
        m = _STEM_RE.match(stem)

        thread_id = header.get("thread_id")
        key = f"thread:{thread_id}" if thread_id else f"{self.origin}/{rel}"

        updated = _parse_iso(header.get("updated_at"))
        updated_at = _to_iso(updated) if updated else None
        if m:
            created_at = f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}Z"
        else:
            created_at = updated_at or _file_time_iso(path)

        title = None
        for line in body.splitlines():
            if line.startswith("#"):
                title = line.lstrip("#").strip()
                break
        if not title:
            slug = m.group(5) if m else None
            title = slug.replace("_", " ") if slug else stem

        extensions: dict[str, Any] = {}
        links: list[dict[str, Any]] = []
        if thread_id:
            extensions[".codex.thread_id"] = thread_id
            # The summary was derived from a session transcript the adapter
            # does not read or export, so the link is kept and marked dangling.
            links.append({
                "rel": "derived_from",
                "type": "transcript",
                "target": f"codex-thread:{thread_id}",
                "dangling": True,
            })
        for k in ("cwd", "git_branch"):
            if header.get(k):
                extensions[f".codex.{k}"] = header[k]

        return Memory(
            identifier=str(uuid.uuid5(OMP_CODEX_NAMESPACE, key)),
            rev=rev,
            body=body,
            created_at=created_at,
            updated_at=updated_at,
            path=rel,
            title=title,
            tags=[TAG_ROLLOUT],
            links=links,
            extensions=extensions,
        )

    def load_all(self) -> list[Memory]:
        return [m for m in (self._load(p) for p in self._memory_files()) if m]

    # ----- runtime calls -----

    def lookup(
        self, identifier: str, *, rev: str | None = None, origin: str | None = None
    ) -> dict[str, Any]:
        """RUNTIME.md 4.3: exact read; every miss is the same `not_found`."""
        not_found = {"error": "not_found"}
        if origin and origin != self.origin:
            return not_found
        for mem in self.load_all():
            if mem.identifier == identifier:
                # No history is kept: only the revision currently on disk exists.
                if rev and rev != mem.rev:
                    return not_found
                return {"results": [{"memory": mem.to_runtime()}]}
        return not_found

    def recall(
        self,
        query: str,
        *,
        tags: list[str] | None = None,
        path_prefix: str | None = None,
        created_after: str | None = None,
        created_before: str | None = None,
        valid_at: str | None = None,  # accepted; Codex memories carry no validity window
        limit: int = 10,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """RUNTIME.md 4.2: lexical search, results in the runtime shape."""
        after, before = _parse_iso(created_after), _parse_iso(created_before)
        candidates: list[Memory] = []
        for mem in self.load_all():
            if tags and not all(t in mem.tags for t in tags):
                continue
            if path_prefix and not mem.path.startswith(path_prefix):
                continue
            created = _parse_iso(mem.created_at)
            if after and created and created < after:
                continue
            if before and created and created > before:
                continue
            candidates.append(mem)

        q_tokens = list(dict.fromkeys(_tokens(query)))
        scored: list[tuple[float, Memory, str | None]] = []
        if not q_tokens:
            for mem in candidates:
                scored.append((0.0, mem, None))
            scored.sort(key=lambda s: s[1].updated_at or s[1].created_at, reverse=True)
        else:
            for mem in candidates:
                title_tokens = _tokens(mem.title)
                body_tokens = _tokens(mem.body)
                score = 0.0
                for tok in q_tokens:
                    score += 2.0 * title_tokens.count(tok) + min(body_tokens.count(tok), 5)
                if score > 0:
                    scored.append((score, mem, _highlight(mem.body, q_tokens)))
            scored.sort(key=lambda s: (-s[0], s[1].path))

        try:
            offset = max(0, int(cursor)) if cursor else 0
        except ValueError:
            offset = 0
        limit = max(1, min(int(limit), 100))
        page = scored[offset : offset + limit]

        results: list[dict[str, Any]] = []
        for score, mem, highlight in page:
            entry: dict[str, Any] = {"memory": mem.to_runtime()}
            if q_tokens:
                entry["score"] = round(score, 3)
            if highlight:
                entry["highlight"] = highlight
            results.append(entry)
        response: dict[str, Any] = {"results": results}
        if offset + limit < len(scored):
            response["next_cursor"] = str(offset + limit)
        return response

    # ----- capability declaration -----

    def capability(self) -> dict[str, Any]:
        """RUNTIME.md 4.7. Unsupported calls are declared `false`, not hidden."""
        return {
            "protocol_version": PROTOCOL_VERSION,
            "origin": self.origin,
            "profiles": [],
            "read_only": True,
            "runtime": {
                "calls": {
                    "remember": False,
                    "recall": True,
                    "lookup": True,
                    "forget": False,
                    "observe": False,
                    "decorate": False,
                },
                "bindings": ["tools"],
                "system_fields": "reject",
                "recall": {"shape": False, "extra_parameters": [], "risk_assessed": False},
                "async_remember": False,
            },
            "store": {
                "kind": "codex-markdown",
                "memory_dir": str(self.memory_dir),
                "memory_dir_exists": self.memory_dir.is_dir(),
                "memory_count": len(self.load_all()),
                "media_types": ["text/markdown"],
            },
            "limitations": [
                "Read-only prototype: remember and forget are not implemented, so no "
                "SPEC.md or RUNTIME.md conformance profile is claimed.",
                "Identifiers are deterministic UUIDv5 values. For memory_summary.md and "
                "MEMORY.md they derive from origin + path, which RUNTIME.md 3.1 does not allow.",
                "rev is a hash of the file's current bytes. No revision history is kept: "
                "only the revision on disk can be looked up, and ancestors are not reported.",
                "No provenance, checksum, scope or tombstones. auditable is always false.",
                "recall is lexical token matching; no embeddings, no shape projection.",
            ],
        }


def _split_rollout_header(text: str) -> tuple[dict[str, str], str]:
    """Split Codex's `key: value` header lines from the summary body."""
    lines = text.splitlines()
    header: dict[str, str] = {}
    i = 0
    while i < len(lines):
        m = _HEADER_RE.match(lines[i])
        if not m:
            break
        header[m.group(1)] = m.group(2).strip()
        i += 1
    if not header:
        return {}, text
    if i < len(lines) and not lines[i].strip():
        i += 1
    body = "\n".join(lines[i:])
    if text.endswith("\n") and body:
        body += "\n"
    return header, body


def _highlight(body: str, q_tokens: list[str]) -> str | None:
    low = body.lower()
    for tok in q_tokens:
        idx = low.find(tok)
        if idx != -1:
            start, end = max(0, idx - 40), min(len(body), idx + 80)
            return " ".join(body[start:end].split())
    return None
