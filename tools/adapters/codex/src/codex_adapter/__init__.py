"""OMP read-only runtime adapter for OpenAI Codex's native Markdown memory."""

from codex_adapter.store import CodexMemoryStore, Memory

__version__ = "0.1.0"

__all__ = ["CodexMemoryStore", "Memory", "__version__"]
