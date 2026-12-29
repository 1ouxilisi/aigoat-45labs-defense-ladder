"""Live HTTP adapters for the five AIGoat surfaces."""

from .agent import AgentAdapter
from .chat import ChatAdapter
from .rag import RagAdapter
from .mcp_client import McpClientAdapter
from .mcp_host import McpHostAdapter

ADAPTERS = {
    "agent.runner": AgentAdapter,
    "chat.cracky": ChatAdapter,
    "rag.kb": RagAdapter,
    "mcp.client": McpClientAdapter,
    "mcp.host": McpHostAdapter,
}

__all__ = ["ADAPTERS", "AgentAdapter", "ChatAdapter", "RagAdapter", "McpClientAdapter", "McpHostAdapter"]