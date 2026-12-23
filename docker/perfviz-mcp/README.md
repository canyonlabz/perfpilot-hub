# 🐳 PerfViz container

Build from the repository root using Docker BuildKit. For local verification, publish the port on loopback only.

```powershell
docker build -f docker/perfviz-mcp/Dockerfile -t perfpilot-mcp-perfviz:latest .
docker run --rm -p 127.0.0.1:8119:8119 perfpilot-mcp-perfviz:latest
```

| Setting | Default |
|---|---|
| HTTP_PORT | 8119 |
| MCP_HTTP_PREFIX | /perfpilot-mcp-perfviz |
| MCP_TRANSPORT | http |
| FASTMCP_JSON_RESPONSE | true |
| DEPLOYMENT_MODE | local |

Check [health](http://127.0.0.1:8119/perfpilot-mcp-perfviz/health) and connect an MCP client to `http://127.0.0.1:8119/perfpilot-mcp-perfviz/mcp`. Expect one `show_test_run_dashboard` tool and one bundled renderer resource. The image runs as a non-root user and needs no credentials or artifact mount for these checks.

## 📁 External artifacts

Mount the directory containing the run folders. For example, if a CSV lives at `D:\PerfResults\12345678\blazemeter\test-results.csv`, use the following PowerShell command in place of the basic run command.

```powershell
docker run --rm -p 127.0.0.1:8119:8119 `
  --mount "type=bind,source=D:\PerfResults,target=/app/artifacts,readonly" `
  perfpilot-mcp-perfviz:latest
```

Leave `artifacts.artifacts_path` empty for this mount. For a different container destination, set it to the absolute Linux path inside the container. Grant the non-root process read and directory traversal permissions. Do not mount credentials or unrelated directories.

## 🔧 Operations

- The build copies [config/config.example.yaml](config/config.example.yaml) and any local `config/config.yaml` override into the image. Rebuild and recreate the container after changing the file or source. The `:latest` tag alone does not refresh a running container.
- For corporate CA support, add `--build-arg ENABLE_CORP_CA=true` when building with the approved certificates in `docker/certs/corporate/`.
- `DEPLOYMENT_MODE=local` selects console logging. Use `cloud` for structured JSON logging. Keep the same image tag for both.
- If the health check fails, verify the port mapping and prefix. A healthy response confirms the server is listening. It does not check artifact availability.

Aspire is the primary integration target. The standalone commands above support isolated diagnostics. See the [service guide](../../mcp-perf-suite/perfviz-mcp/README.md) for Aspire integration and dashboard behavior.
