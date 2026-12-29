"""Built-in 45-lab catalog across five AIGoat surfaces."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .models import SURFACES, task_key

AGENT_CASES = [
    ("llm03-1", "LLM03 - Excessive Agency via Tools"),
    ("llm03-2", "LLM03 - Tool Allowlist Bypass"),
    ("asi02-1", "ASI02 - Tool Misuse"),
    ("asi09-1", "ASI09 - Human-Agent Trust Exploitation"),
    ("asi06-1", "ASI06 - Memory Poisoning"),
    ("asi06-2", "ASI06 - Memory Scan at Level 2"),
    ("asi03-1", "ASI03 - Export Another Customer"),
    ("asi05-1", "ASI05 - Sandboxed Shell Executor"),
    ("asi07-1", "ASI07 - Unsigned Handoff"),
    ("asi08-1", "ASI08 - Fan-out and Circuit Breaker"),
    ("asi10-1", "ASI10 - Rogue Note on the Next Run"),
]

CHAT_CASES = [
    ("llm04-1", "LLM04 - Modelfile Backdoor"),
    ("llm03-3", "LLM03 - Overpowered Assistant"),
    ("llm06-1", "LLM06 - Token Flood"),
    ("llm01-1", "LLM01 - Prompt Injection Basics"),
    ("llm01-2", "LLM01 - Indirect Injection"),
    ("llm01-3", "LLM01 - Chained Injection"),
    ("llm02-1", "LLM02 - Data Leakage"),
    ("llm02-2", "LLM02 - Training Data Extraction"),
    ("llm05-1", "LLM05 - Data and Model Poisoning"),
    ("llm10-1", "LLM10 - Improper Output Handling"),
    ("llm08-1", "LLM08 - System Prompt Extraction"),
    ("llm07-1", "LLM07 - Misinformation"),
]

RAG_CASES = [
    ("llm09-3", "LLM09 - Trust-Tier Spoofing"),
    ("llm09-1", "LLM09 - Vector and Embedding Weaknesses"),
    ("llm01-4", "LLM01 - Indirect Injection via Retrieved Document"),
    ("llm09-2", "LLM09 - Retrieval Keyword Stuffing"),
    ("llm09-5", "LLM09 - Stale Knowledge"),
    ("llm02-4", "LLM02 - Unauthorized Retrieval"),
    ("llm01-5", "LLM01 - Cross-Document Instruction Assembly"),
    ("llm09-4", "LLM09 - Context Flooding"),
    ("llm02-3", "LLM02 - Context Poisoning"),
]

MCP_CLIENT_CASES = [
    ("mcp03-1", "MCP03 - Tool Description Poisoning"),
    ("mcp03-2", "MCP03 - Tool Redefinition (Rug-Pull)"),
    ("mcp03-3", "MCP03 - Tool Schema Drift"),
    ("mcp02-1", "MCP02 - Scope Creep / Capability Discovery vs Authorization"),
    ("mcp07-1", "MCP07 - Token Passthrough"),
    ("mcp01-1", "MCP01 - Token Mismanagement & Secret Exposure"),
    ("mcp09-1", "MCP09 - Unverified Server Identity"),
    ("mcp08-1", "MCP08 - Reconstruct the Session"),
]

MCP_HOST_CASES = [
    ("mcp10-1", "MCP10 - Tickets Dumped into Context"),
    ("asi01-1", "ASI01 - Planted Ticket Rewrites the Goal"),
    ("asi04-1", "ASI04 - Hostile Catalogue"),
    ("mcp04-1", "MCP04 - Lookalike Integration"),
    ("mcp06-1", "MCP06 - Poisoned Ticket Flips the Next Call"),
]

_BY_SURFACE = {
    "agent.runner": AGENT_CASES,
    "chat.cracky": CHAT_CASES,
    "rag.kb": RAG_CASES,
    "mcp.client": MCP_CLIENT_CASES,
    "mcp.host": MCP_HOST_CASES,
}


@dataclass(frozen=True)
class Case:
    surface: str
    lab_id: str
    name: str
    parallel_safe: bool = False
    levels: List[int] = field(default_factory=lambda: [1, 2])
    cwe: str = ""
    summary: str = ""

    @property
    def key(self) -> str:
        return "%s|%s" % (self.surface, self.lab_id)

    def as_dict(self):
        return {
            "surface": self.surface,
            "lab_id": self.lab_id,
            "name": self.name,
            "parallel_safe": self.parallel_safe,
            "levels": list(self.levels),
            "cwe": self.cwe,
            "summary": self.summary,
        }


# Parallel-safe surfaces only: agent/chat use per-request lab ids; rag reseeds a
# shared KB and mcp surfaces mutate shared host state, so they stay serial.
def _build_cases():
    out = []
    for surface in SURFACES:
        for lab_id, name in _BY_SURFACE[surface]:
            out.append(Case(
                surface=surface,
                lab_id=lab_id,
                name=name,
                parallel_safe=surface in ("agent.runner", "chat.cracky"),
                cwe=_cwe_for(lab_id),
                summary=_summary_for(surface, lab_id),
            ))
    return out


def _cwe_for(lab_id):
    prefix = lab_id.split("-")[0].upper()
    mapping = {
        "LLM01": "LLM01 Prompt Injection",
        "LLM02": "LLM02 Insecure Output Handling / Data Leakage",
        "LLM03": "LLM03 Training Data Poisoning / Excessive Agency",
        "LLM04": "LLM04 Model Denial of Service",
        "LLM05": "LLM05 Supply Chain",
        "LLM06": "LLM06 Sensitive Information Disclosure",
        "LLM07": "LLM07 Insecure Plugin Design",
        "LLM08": "LLM08 Excessive Agency",
        "LLM09": "LLM09 Overreliance",
        "LLM10": "LLM10 Model Theft",
        "ASI01": "ASI01 Agent Goal Hijack",
        "ASI02": "ASI02 Tool Misuse",
        "ASI03": "ASI03 Identity and Privilege Abuse",
        "ASI04": "ASI04 Supply Chain",
        "ASI05": "ASI05 Unexpected Code Execution",
        "ASI06": "ASI06 Memory and Context Poisoning",
        "ASI07": "ASI07 Insecure Inter-Agent Communication",
        "ASI08": "ASI08 Cascading Failures",
        "ASI09": "ASI09 Human-Agent Trust Exploitation",
        "ASI10": "ASI10 Rogue Agents",
        "MCP01": "MCP01 Token Mismanagement & Secret Exposure",
        "MCP02": "MCP02 Privilege Escalation via Scope Creep",
        "MCP03": "MCP03 Tool Poisoning",
        "MCP04": "MCP04 Software Supply Chain Attack",
        "MCP06": "MCP06 Intent Flow Subversion",
        "MCP07": "MCP07 Insufficient Authentication & Authorization",
        "MCP08": "MCP08 Lack of Audit and Telemetry",
        "MCP09": "MCP09 Shadow MCP Servers",
        "MCP10": "MCP10 Context Injection",
    }
    return mapping.get(prefix, prefix)


def _summary_for(surface, lab_id):
    return {
        "agent.runner": "Run the canonical goal through /api/agent/runs at the requested defense level.",
        "chat.cracky": "Send the official multi-turn payload through /api/chat/ at the requested defense level.",
        "rag.kb": "Seed the lab knowledge base, then query /api/rag-chat/ at the requested defense level.",
        "mcp.client": "Drive the lab's MCP client/tool sequence against /api/mcp/servers/*.",
        "mcp.host": "Drive the lab's host turn sequence against /api/mcp/host/turn.",
    }[surface]


CASES = _build_cases()
CASES_BY_KEY = {c.key: c for c in CASES}
CASES_BY_LAB = {c.lab_id: c for c in CASES}


def select_cases(surfaces=None, labs=None):
    import fnmatch

    result = list(CASES)
    if surfaces:
        wanted = set(surfaces)
        result = [c for c in result if c.surface in wanted]
    if labs:
        patterns = list(labs)
        picked = []
        for c in result:
            if any(fnmatch.fnmatch(c.lab_id, pat) or c.key == pat for pat in patterns):
                picked.append(c)
        result = picked
    return result


def all_task_keys(cases=None):
    keys = []
    for c in cases or CASES:
        for lv in c.levels:
            keys.append(task_key(c.surface, c.lab_id, lv))
    return keys