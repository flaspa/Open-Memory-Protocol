"""Local demo for the OMP Codex adapter.

Starts the real adapter as an MCP stdio server (a child process), speaks
JSON-RPC to it over stdin/stdout, and serves one HTML page that drives it.
Nothing is mocked: every result on the page is the adapter's own response.

By default the demo serves a scratch copy of the synthetic fixture
(demo/.work/memories, rebuilt on every start) with writing enabled, so
omp_remember can be shown without touching the fixture itself.

Pass --memory-dir to point the adapter at another directory, for example a
real Codex memory root. That mode is always read-only: nothing is written.

    python tools/adapters/codex/demo/server.py     ->  http://127.0.0.1:8765
    python tools/adapters/codex/demo/server.py --memory-dir ~/.codex/memories
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent
ADAPTER_DIR = DEMO_DIR.parent
FIXTURE_DIR = ADAPTER_DIR / "tests" / "fixtures" / "memories"
HOST = "127.0.0.1"
PORT = int(os.environ.get("OMP_DEMO_PORT", "8765"))
WORK_DIR = DEMO_DIR / ".work" / "memories"
ALLOWED_TOOLS = {"omp_info", "omp_recall", "omp_lookup", "omp_remember"}


class McpStdioClient:
    """Minimal MCP client: newline-delimited JSON-RPC 2.0 over a child's stdio."""

    def __init__(self, memory_dir: Path, allow_write: bool) -> None:
        self.memory_dir = memory_dir
        self.allow_write = allow_write
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ADAPTER_DIR / "src") + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["OMP_LOG_LEVEL"] = "WARNING"
        self.command = [sys.executable, "-m", "codex_adapter",
                        "--memory-dir", str(memory_dir)]
        if allow_write:
            self.command.append("--allow-write")
        self.command.append("serve")
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env=env, cwd=str(ADAPTER_DIR), encoding="utf-8", bufsize=1,
        )
        self._lock = threading.Lock()
        self._next_id = 0
        self.handshake: list[dict] = []
        self._initialize()

    def _send(self, message: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _read_response(self, request_id: int) -> dict:
        assert self.proc.stdout is not None
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("the MCP server closed its output (did it fail to start?)")
            line = line.strip()
            if not line:
                continue
            message = json.loads(line)
            if message.get("id") == request_id:
                return message

    def request(self, method: str, params: dict | None = None) -> tuple[dict, dict, float]:
        with self._lock:
            self._next_id += 1
            req: dict = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
            if params is not None:
                req["params"] = params
            started = time.perf_counter()
            self._send(req)
            resp = self._read_response(self._next_id)
            return req, resp, round((time.perf_counter() - started) * 1000, 1)

    def _initialize(self) -> None:
        req, resp, ms = self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "omp-codex-demo", "version": "0.1.0"},
        })
        self.handshake.append({"label": "initialize", "request": req, "response": resp, "ms": ms})
        note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        with self._lock:
            self._send(note)
        self.handshake.append({"label": "notifications/initialized", "request": note,
                               "response": None, "ms": None})
        req, resp, ms = self.request("tools/list", {})
        self.handshake.append({"label": "tools/list", "request": req, "response": resp, "ms": ms})

    def call_tool(self, name: str, arguments: dict) -> dict:
        req, resp, ms = self.request("tools/call", {"name": name, "arguments": arguments})
        result = None
        error = None
        if "error" in resp:
            error = resp["error"].get("message", "MCP error")
        else:
            body = resp.get("result", {})
            if body.get("isError"):
                error = "tool reported an error"
            for item in body.get("content", []):
                if item.get("type") == "text":
                    try:
                        result = json.loads(item["text"])
                    except json.JSONDecodeError:
                        result = {"text": item["text"]}
                    break
        return {"label": f"tools/call {name}", "request": req, "response": resp,
                "result": result, "error": error, "ms": ms}

    def close(self) -> None:
        try:
            self.proc.terminate()
        except OSError:
            pass


class Handler(BaseHTTPRequestHandler):
    client: McpStdioClient

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/", "/index.html"):
            data = (DEMO_DIR / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/api/session":
            self._json(200, {
                "command": "python -m codex_adapter --memory-dir "
                           + ("demo/.work/memories --allow-write" if self.client.allow_write
                              else str(self.client.memory_dir)) + " serve",
                "source": "fixture" if self.client.allow_write else "custom",
                "writable": self.client.allow_write,
                "memory_dir": str(self.client.memory_dir),
                "transport": "MCP stdio (JSON-RPC 2.0)",
                "handshake": self.client.handshake,
            })
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/call":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            tool = body.get("tool")
            arguments = body.get("arguments") or {}
            if tool not in ALLOWED_TOOLS or not isinstance(arguments, dict):
                self._json(400, {"error": f"unknown tool: {tool!r}"})
                return
            self._json(200, self.client.call_tool(tool, arguments))
        except Exception as exc:  # surface the real failure to the page
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def log_message(self, *args) -> None:  # keep the terminal quiet during the demo
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="OMP Codex adapter demo")
    parser.add_argument("--memory-dir", default=None,
                        help="memory directory to serve read-only (default: the synthetic fixture)")
    args = parser.parse_args()
    if args.memory_dir:
        # A directory the user named (possibly real Codex memory): read-only, always.
        memory_dir = Path(args.memory_dir).expanduser().resolve()
        allow_write = False
        if not memory_dir.is_dir():
            sys.exit(f"memory directory not found: {memory_dir}")
    else:
        # Fresh scratch copy of the synthetic fixture; writes land only here.
        if not FIXTURE_DIR.is_dir():
            sys.exit(f"fixture directory not found: {FIXTURE_DIR}")
        shutil.rmtree(WORK_DIR, ignore_errors=True)
        shutil.copytree(FIXTURE_DIR, WORK_DIR)
        memory_dir = WORK_DIR
        allow_write = True
    client = McpStdioClient(memory_dir, allow_write)
    Handler.client = client
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"OMP Codex adapter demo:  http://{HOST}:{PORT}")
    print(f"MCP server (stdio):      {' '.join(client.command[1:])}")
    if allow_write:
        print(f"Scratch copy of the fixture (writable): {memory_dir}")
    else:
        print(f"LIVE memory directory (read-only): {memory_dir}")
    print("Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        client.close()


if __name__ == "__main__":
    main()
