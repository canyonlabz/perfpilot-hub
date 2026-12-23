# perfviz.py
import os

from fastmcp import FastMCP

from utils.config import load_config

config = load_config()
mcp = FastMCP("perfviz", version=config["server"]["version"])


if __name__ == "__main__":
    from utils.logging_config import configure_logging
    from utils.mcp_utils import register_health_route

    configure_logging()
    try:
        if os.environ.get("MCP_TRANSPORT", "stdio") == "http":
            prefix = os.environ.get("MCP_HTTP_PREFIX", "/perfpilot-mcp-perfviz")
            port = int(os.environ.get("HTTP_PORT", "8119"))

            # Register the prefixed /health route (HTTP transport only).
            register_health_route(mcp, prefix, "perfpilot-mcp-perfviz")

            mcp.run(
                transport="http",
                host="0.0.0.0",
                port=port,
                path=prefix + "/mcp",
            )
        else:
            mcp.run(transport="stdio")
    except KeyboardInterrupt:
        print("Shutting down PerfViz MCP…")
