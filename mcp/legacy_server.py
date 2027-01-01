"""Compatibility entry point. The direct-database MCP server has been retired."""
from server import mcp


if __name__ == "__main__":
    mcp.run()
