"""Shared constants and lightweight data models."""

from __future__ import annotations

SURFACES = ["agent.runner", "chat.cracky", "rag.kb", "mcp.client", "mcp.host"]

# Result statuses.  ERROR is an execution failure, never "defended".
VULNERABLE = "VULNERABLE"
BLOCKED = "BLOCKED"
LEVEL_INDEPENDENT = "LEVEL_INDEPENDENT"
ERROR = "ERROR"
SKIPPED = "SKIPPED"

DONE_STATUSES = {VULNERABLE, BLOCKED, LEVEL_INDEPENDENT}
ALL_STATUSES = [VULNERABLE, BLOCKED, LEVEL_INDEPENDENT, ERROR, SKIPPED]

EXIT_OK = 0
EXIT_GATE_FAILED = 1
EXIT_ERROR = 2


def task_key(surface: str, lab_id: str, level: int) -> str:
    return "%s|%s|L%d" % (surface, lab_id, int(level))


def truncate(text, limit=400):
    s = str(text or "")
    return s if len(s) <= limit else s[:limit] + "…"


def slug(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in str(value)).strip("-") or "all"