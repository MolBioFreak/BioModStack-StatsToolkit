"""Compact stdio MCP adapter for durable Stats Toolkit services."""

from bms_stats_toolkit.mcp.server import StdioMcpServer, build_tool_definitions, main

__all__ = ["StdioMcpServer", "build_tool_definitions", "main"]
