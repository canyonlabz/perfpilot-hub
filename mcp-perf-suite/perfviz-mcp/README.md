# 📊 PerfViz MCP

PerfViz will display saved performance results from PerfPilot's shared artifacts directory. The standalone FastMCP server supports stdio and HTTP. Its tool and resource catalogs are empty until the dashboard migration.

## 🚀 Standalone checks

For stdio, install `requirements.txt` in a Python 3.12 virtual environment and launch `python perfviz.py` through an MCP client. No credentials are required.

## ⚙️ Configuration

The server reads the first available file beside `perfviz.py`. Windows checks `config.windows.yaml` first and macOS checks `config.mac.yaml` first. All platforms then check `config.yaml` and finally [config.example.yaml](config.example.yaml). Copy the example to your preferred local configuration file before customizing it.

The YAML service name is `perfviz-mcp`. FastMCP identifies the server as `perfviz`. The server version comes from `server.version` and `server.build.date` records the build date.

Leave `artifacts.artifacts_path` empty to use `mcp-perf-suite/artifacts` regardless of the current working directory. To read results outside the repository, set an absolute path to the parent of the run directories.

```yaml
artifacts:
  artifacts_path: 'D:\PerfResults'
```

On Linux or macOS use an absolute path such as `/srv/perfpilot/results`. Relative overrides are rejected. PerfViz does not create missing directories. Container users should mount the host directory read-only at `/app/artifacts`.

For HTTP, follow the [container instructions](../../docker/perfviz-mcp/README.md). Use the prefixed health endpoint for readiness and list tools to verify MCP connectivity.

The first [dashboard](dashboards/README.md) will read BlazeMeter exports from a read-only mount at `/app/artifacts`. BlazeMeter produces the same files for runs using JMeter, Gatling or Locust scripts. PerfViz will leave these files unchanged.

## 🔌 Aspire integration

Aspire starts `perfpilot-mcp-perfviz` by default on port 8119 and supplies its URL to the Gateway. See the [Aspire guide](../../aspire/README.md#-perfviz) to opt out with `PERFVIZ_ENABLED=false`. Changing the YAML path does not change the AppHost bind mount.

 The Gateway will expose `perfviz_show_test_run_dashboard` with a string `run_id`. The first reference run is `84264638`. The dashboard tool is pending migration.

## 📦 Dependency maintenance

Keep direct imports synchronized across `pyproject.toml`, the local requirements file and the [image requirements](../../docker/perfviz-mcp/requirements.txt). Document each dependency's purpose and verify the image with `pip check`. Add the Prefab dependency when migrating the dashboard.
