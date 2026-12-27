# 📊 PerfViz MCP

PerfViz displays saved performance results from PerfPilot's shared artifacts directory. The standalone FastMCP 4.2.10 server supports stdio and HTTP. It serves one interactive dashboard with a text summary for clients without MCP Apps support.

## 💬 PerfPilot Web-UI

With PerfViz enabled and the BlazeMeter results already saved, ask in the main chat, “Show the performance dashboard for test run 12345678.” Substitute your numeric BlazeMeter run ID. The Execution Agent reads the saved results. The Orchestrator summarizes the metrics, and the interactive view opens below the reply.

Select **Summary**, **Timeline Report**, or **Request Stats** to explore the run. If the timeline is still being prepared, reopen the dashboard after processing finishes. If the view fails to load, **Retry dashboard** reloads the view without starting a load test or sending a new chat message.

The message stores a task reference and dashboard index. AG-UI checks the thread and task owners before requesting the current view from PerfViz through the Gateway. The view reflects the artifacts at load time, so replacing them can change the charts while the original text remains unchanged. The browser runs the bundled Prefab renderer in a sandboxed frame. Keep the backend and PerfViz `prefab-ui` versions aligned when upgrading.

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

On Linux or macOS use an absolute path such as `/srv/perfpilot/results`. Relative overrides are rejected. Mount the shared directory at `/app/artifacts` in containers. PerfViz never creates missing source runs.

For HTTP, follow the [container instructions](../../docker/perfviz-mcp/README.md). Use the prefixed health endpoint for readiness and list tools to verify MCP connectivity.

## 📁 Saved BlazeMeter results

The [reader](adapters/blazemeter.py) reads existing files under `<artifacts_path>/<test_run_id>/blazemeter/` and makes no network calls. The same export layout applies to BlazeMeter runs using JMeter, Gatling or Locust scripts.

| File | Use | Size limit |
|---|---|---|
| `aggregate_performance_report.csv` | Required. Read the ALL summary and individual request values directly. | 65,536 bytes |
| `test-results.csv` | Required. Group request starts by UTC minute for timeline charts. | Streamed in 50,000-row batches |

If the BlazeMeter folder is missing, pull the results for that run or start a new test. If either CSV is missing, PerfViz names the missing file and stops immediately. It never starts a test, waits for extraction or generates missing source data. Sample counts and failures must match each request in the aggregate. The reader rejects redirected source files. A UTC minute with no samples has zero hits and errors, with unknown latency and user count. A sequence of idle minutes is displayed as one labeled break. It returns only selected fields and keeps all requests for the [dashboard](dashboards/performance/README.md) to rank.

Rates use a 60-second denominator even for partial edge minutes. Each point includes its sample count and P90 with Pandas linear interpolation across the complete minute. Virtual users are estimated by summing per-engine thread peaks when Hostname is present. Otherwise the chart uses the minute maximum. Memory usage depends on distinct durations and engines per minute, plus the current batch. Treat percentiles from small buckets with care.

Run `python -m pytest -q tests/perfviz_mcp` from the repository root. The reference check skips when the saved CSVs are unavailable. Synthetic tests use temporary files.

## 🔌 Aspire integration

Aspire starts `perfpilot-mcp-perfviz` by default on port 8119 and supplies its URL to the Gateway. See the [Aspire guide](../../aspire/README.md#-perfviz) to opt out with `PERFVIZ_ENABLED=false`. Changing the YAML path does not change the AppHost bind mount.

Call `perfviz_show_test_run_dashboard` through the Gateway or `show_test_run_dashboard` directly. Pass the numeric BlazeMeter master ID as a string in `test_run_id`. Free-form artifact directory names are unsupported for this BlazeMeter dashboard. For example, for a saved run numbered 12345678, use the following arguments.

```json
{"test_run_id": "12345678"}
```

Only expose the server to users authorized to view **all saved runs** under the mounted directory. A numeric ID selects a run and does not grant per-user authorization. Request names appear exactly as exported, so avoid sensitive data in labels. The renderer is bundled. Leave `PREFAB_RENDERER_URL` unset.

## 📦 Dependency maintenance

Keep direct imports synchronized across `pyproject.toml`, the local requirements file and the [image requirements](../../docker/perfviz-mcp/requirements.txt). Document each dependency's purpose and verify the image with `pip check`.

### Timeline reuse

The dashboard stores `timeline.csv` and `metadata.json` under `<test_run_id>/visualizations/performance/`. The shared mount is writable. The application limits writes to derived files in the selected run. Use a trusted artifact tree and trusted callers. A numeric ID does not grant per-user authorization.

PerfViz validates both source paths and reads the small aggregate report on every request. A cache hit checks the aggregate hash, sample file identity, size and timestamps, calculation version, and the checksum of the cached timeline and metadata. It does not open `test-results.csv`. Treat completed exports as immutable. An in-place edit that preserves all tracked metadata can go undetected. To force a rebuild after such an edit, remove only the generated `metadata.json` for that run when no build is active.

Concurrent hits can read the same timeline. During a cache miss, only one worker per run in the process builds the timeline. Another caller immediately receives the published Summary and Request Stats with an in-progress notice. Reopen the dashboard to retrieve the timeline. Independent processes can duplicate work. Missing files or detected inconsistencies still fail explicitly.

Temporary files are replaced individually with metadata published last. Damaged or incompatible pairs trigger recalculation. Unwritable cache directories allow display without persistence.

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
