# 🐳 PerfViz container

PerfViz is a FastMCP 4.2.10 server with the Apps extra. Use [Aspire](../../aspire/README.md#-perfviz) for normal development. The Compose configurations below support existing deployments and isolated diagnostics. Run only one deployment on port 8119 at a time.

## 🔌 Compose compatibility

| Launch mode | Configuration | Access |
|---|---|---|
| Full Windows or Mac stack | `docker/.env` from [the stack example](../.env.example) | Gateway on 8125 and direct HTTP on 8119 |
| Standalone | Optional `docker/perfviz-mcp/.env` from [the local example](.env.example) | Direct HTTP on 8119 |

From `docker/perfviz-mcp/`, run the following for standalone diagnostics.

```powershell
docker compose config --quiet
docker compose up --build -d
docker compose ps
```

Use `docker compose down` in the same directory to stop the standalone service.

Both modes default to `PERFVIZ_ENABLED=true`. Set lowercase `false` in the applicable file and reapply the same Compose project with `up -d` to select zero replicas. The service definition remains visible in `compose config`. In the full stack, the Gateway skips the mount. Set `true` to restore it. A shell variable takes precedence over the file.

[Shared service settings](compose.service.yaml) are inherited by the three Compose entrypoints. Do not launch that file directly. The service gets no shared credentials. Only the deployment mode is passed from Compose into the container. The host port binds to loopback and the shared `mcp-perf-suite/artifacts` directory mounts read/write. PerfViz writes only derived files under `<test_run_id>/visualizations/performance/`. The YAML artifact setting alone does not change that host mount.

## 🛠️ Direct Docker build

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
  --mount "type=bind,source=D:\PerfResults,target=/app/artifacts" `
  perfpilot-mcp-perfviz:latest
```

Leave `artifacts.artifacts_path` empty for this mount. For a different container destination, set it to the absolute Linux path inside the container. Grant the non-root process read and directory traversal permissions, plus permission to create and update each run’s visualization directory. With a read-only mount the dashboard can still render without saving new timelines. Do not mount credentials or unrelated directories.

## 🔧 Operations

- The build copies [config/config.example.yaml](config/config.example.yaml) and any local `config/config.yaml` override into the image. Rebuild and recreate the container after changing the file or source. The `:latest` tag alone does not refresh a running container.
- For corporate CA support, add `--build-arg ENABLE_CORP_CA=true` when building with the approved certificates in `docker/certs/corporate/`.
- `DEPLOYMENT_MODE=local` selects console logging. Use `cloud` for structured JSON logging. Keep the same image tag for both.
- If the health check fails, verify the port mapping and prefix. A healthy response confirms the server is listening. It does not check artifact availability.

Aspire is the primary integration target. The standalone commands above support isolated diagnostics. See the [service guide](../../mcp-perf-suite/perfviz-mcp/README.md) for Aspire integration and dashboard behavior.
