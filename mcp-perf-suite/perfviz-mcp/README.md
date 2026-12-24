# 📊 PerfViz MCP

PerfViz displays saved performance results from PerfPilot's shared artifacts directory. The standalone FastMCP server supports stdio and HTTP. It serves one interactive dashboard with a text summary for clients without MCP Apps support.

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

## 📁 Saved BlazeMeter results

The [reader](adapters/blazemeter.py) reads existing files under `<artifacts_path>/<test_run_id>/blazemeter/` and makes no network calls. The same export layout applies to BlazeMeter runs using JMeter, Gatling or Locust scripts.

| File | Use | Size limit |
|---|---|---|
| `aggregate_performance_report.csv` | Required. Read the ALL summary and individual request values directly. | 65,536 bytes |
| `test-results.csv` | Required. Group request starts by UTC minute for timeline charts. | Streamed in 50,000-row batches |

If the BlazeMeter folder is missing, pull the results for that run or start a new test. If either CSV is missing, PerfViz names the missing file and stops immediately. It never starts a test, waits for extraction or generates missing source data. Sample counts and failures must match each request in the aggregate. The reader rejects redirected files and gaps between minutes. It returns only selected fields and keeps all requests for the [dashboard](dashboards/performance/README.md) to rank.

Rates use a 60-second denominator even for partial edge minutes. Each point includes its sample count and P90 with Pandas linear interpolation across the complete minute. Virtual users are estimated by summing per-engine thread peaks when Hostname is present. Otherwise the chart uses the minute maximum. Memory usage depends on distinct durations and engines per minute, plus the current batch. Treat percentiles from small buckets with care.

Run `python -m pytest -q tests/perfviz_mcp` from the repository root. The reference check skips when the saved CSVs are unavailable. Synthetic tests use temporary files.

## 🔌 Aspire integration

Aspire starts `perfpilot-mcp-perfviz` by default on port 8119 and supplies its URL to the Gateway. See the [Aspire guide](../../aspire/README.md#-perfviz) to opt out with `PERFVIZ_ENABLED=false`. Changing the YAML path does not change the AppHost bind mount.

Call `perfviz_show_test_run_dashboard` through the Gateway or `show_test_run_dashboard` directly. Pass the numeric BlazeMeter master ID as a string in `test_run_id`. For example, for a saved run numbered 12345678, use the following arguments.

```json
{"test_run_id": "12345678"}
```

Only expose the server to users authorized to view **all saved runs** under the mounted directory. A numeric ID selects a run and does not grant per-user authorization. Request names appear exactly as exported, so avoid sensitive data in labels. The renderer is bundled. Leave `PREFAB_RENDERER_URL` unset.

## 📦 Dependency maintenance

Keep direct imports synchronized across `pyproject.toml`, the local requirements file and the [image requirements](../../docker/perfviz-mcp/requirements.txt). Document each dependency's purpose and verify the image with `pip check`.

### 🧪 Optional reader benchmarks

From the repository root, use the PerfViz Python environment with the additional benchmark dependency `psutil`. Start small.

**Windows (PowerShell)**

```powershell
python tests/perfviz_mcp/benchmark_reader.py 100MB
python tests/perfviz_mcp/benchmark_reader.py 100MB --workers 2
```

**macOS (Terminal)**

Use a Python 3.12 virtual environment with the PerfViz requirements installed. Run from the repository root.

```bash
python3 -m pip install psutil
python3 tests/perfviz_mcp/benchmark_reader.py 100MB
python3 tests/perfviz_mcp/benchmark_reader.py 100MB --workers 2
```

macOS reports peak resident memory in bytes through `resource.getrusage`. The benchmark converts it to MiB for comparison with Windows and Linux.

Supported cases include `below` and `above` the former 1 MB limit, `100MB`, `1GB`, `3GB`, `dense100MB` and `dense1GB`. Each run creates one synthetic CSV and aggregate in a temporary directory. Allow space for the selected decimal file size plus 1 GB free. Dense cases have 40,000 distinct durations per minute and require more memory.

The benchmark checks counts, rates, mean, P90, virtual users and input hashes. Each timing is one reader call in seconds. The default repeats the workload twice in a fresh process per invocation. Use `--repeat 1` for a single pass. Peak resident memory includes Python, Pandas and all workers. Generation and hashing can warm the filesystem cache. Results exclude rendering and transport.
