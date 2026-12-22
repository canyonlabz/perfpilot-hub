# MCP server file and folder structure

Each server under `mcp-perf-suite/<name>-mcp/` has **one Python file at the
root**, its entrypoint. For example, `gateway-mcp/gateway.py` starts the
Gateway. Put every additional Python module in a subdirectory of the server
that owns it.

## Where files belong

| Location | Responsibility |
| --- | --- |
| `<name>.py` | Create the server, register tools and resources, connect providers, and start the transport. |
| `services/` | Implement operations such as vendor API calls, artifact retrieval, and analysis. |
| `utils/` | Group server-wide support code by purpose, such as configuration loading or logging. |
| A feature package such as `dashboard/` | Keep a feature's entry module, calculations, data readers, and rendering code together. |
| Server root | Keep the README, dependency manifests, configuration files and examples here. Keep credentials out of tracked files. |
| `tests/<name>_mcp/` at the repository root | Keep server-specific tests, fixtures, and test helpers together. |

Create only the subdirectories the server needs. The one-file rule applies to
Python files at the server root. Package files such as `utils/__init__.py`
belong inside their packages.

## Example

A server with a dashboard can organize its code this way. The server
entrypoint registers the dashboard tool. The dashboard package owns the view
and its supporting modules.

```text
mcp-perf-suite/blazemeter-mcp/
├── blazemeter.py
├── README.md
├── config.example.yaml
├── pyproject.toml
├── requirements.txt
├── services/
│   └── blazemeter_api.py
├── utils/
│   └── config.py
└── dashboard/
    ├── __init__.py
    ├── performance_dashboard.py
    ├── artifacts.py
    ├── timeline.py
    └── transactions.py
```

If only the dashboard uses a calculation, keep it in `dashboard/`. If several
parts of the server need the same configuration loader, use `utils/config.py`.
Small private helpers can stay in the module that uses them. Avoid creating
parallel `helpers/` and `utils/` folders with overlapping responsibilities.

## Review checklist

- Check for an existing module that owns the behavior before adding a file.
- Keep the server entrypoint importable with its default dependencies. Load
  optional feature dependencies only when the feature is enabled.
- When adding a package, check the Python build configuration and Docker
  build context so the installed server includes it.
- After a move, check imports, tool names, schemas, and resource URIs. Run
  the server tests alongside related suites to catch collisions between
  packages with common names such as `utils` and `services`.

See the [development workflow](../development-workflow.md) for change approval,
testing, and documentation guidance, and the [technology stack](../technology-stack.md)
for dependency references.
