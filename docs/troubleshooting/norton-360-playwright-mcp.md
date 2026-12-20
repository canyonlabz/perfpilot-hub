# Playwright MCP discovery fails on Windows with Norton 360

Use this guide when Playwright MCP starts on port 8117 but a Windows editor
such as Cursor or VS Code cannot discover its tools. Initialization may
return HTTP 200 and still fail with `IncompleteRead` in Python or
`Invalid character in chunk size` in Node.js.

## Resolution

On the affected development machine, Norton Safe Web disrupted the chunked
HTTP response during MCP initialization. The following combination restored
tool discovery with Safe Web enabled.

1. In Norton 360, add `http://127.0.0.1/*` to the Safe Web exclusions.
   This pattern covers HTTP traffic to the loopback address beyond the
   Playwright endpoint. Apply it only on a development machine where that
   scope is acceptable.
2. In the desktop MCP client, set the URL for `perfpilot-mcp-playwright` to
   `http://127.0.0.1:8117/mcp`. Use the literal IP address so the URL
   matches the exclusion. Playwright serves the bare `/mcp` path.
3. Reconnect the MCP server in the editor and refresh its tool list.
   The tested version exposed **37** tools, including `browser_navigate`
   and `browser_snapshot`. The count can change with the Playwright version
   and enabled capabilities.

This is a Windows client configuration fix. Keep the Aspire and Docker
service address `http://perfpilot-mcp-playwright:8117/mcp` for container
clients. The fix requires no application changes or image rebuild.

## Verify from the Windows host

With the stack running and FastMCP installed in the repository's test
environment, run this read-only check from the repository root in PowerShell.
It initializes a session and lists tools without launching a browser task.

```powershell
@'
import asyncio
from fastmcp import Client

async def main():
    async with Client("http://127.0.0.1:8117/mcp", timeout=10) as client:
        tools = await client.list_tools()
        print(len(tools), "tools discovered")

asyncio.run(main())
'@ | .\tests\.venv\Scripts\python.exe -
```

If this succeeds while the editor shows no tools, check its active MCP
configuration and reconnect the entry. For certificate errors while
installing packages over HTTPS, see [Norton SSL interception](norton-360-ssl-interception.md).
