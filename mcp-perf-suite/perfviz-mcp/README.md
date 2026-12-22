# 📊 PerfViz MCP

PerfViz will display saved performance results from PerfPilot's shared artifacts directory. The service is being developed in stages. This package layout has no runnable server yet.

The first [dashboard](dashboards/README.md) will read BlazeMeter exports from a read-only mount at `/app/artifacts`. BlazeMeter produces the same files for runs using JMeter, Gatling or Locust scripts. PerfViz will leave these files unchanged.

Aspire is the primary deployment target. The planned service will be enabled by default with `PERFVIZ_ENABLED=false` as the opt-out. Docker Compose remains a compatibility option.
