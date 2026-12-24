FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tini ca-certificates wget \
    && rm -rf /var/lib/apt/lists/*

ARG ENABLE_CORP_CA=false
RUN --mount=type=bind,source=docker/certs/corporate,target=/tmp/certs \
    if [ "$ENABLE_CORP_CA" = true ]; then \
      for cert in /tmp/certs/*.pem; do \
        [ -f "$cert" ] || continue; \
        cp "$cert" "/usr/local/share/ca-certificates/$(basename "$cert" .pem).crt"; \
      done; \
      update-ca-certificates; \
    fi
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt

COPY docker/perfviz-mcp/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && pip check
WORKDIR /app/perfviz-mcp
COPY mcp-perf-suite/perfviz-mcp/perfviz.py ./
COPY mcp-perf-suite/perfviz-mcp/utils/ ./utils/
COPY mcp-perf-suite/perfviz-mcp/adapters/ ./adapters/
COPY mcp-perf-suite/perfviz-mcp/processors/ ./processors/
COPY mcp-perf-suite/perfviz-mcp/dashboards/ ./dashboards/
COPY docker/perfviz-mcp/config/config*.yaml ./
COPY docker/perfviz-mcp/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/entrypoint.sh \
    && chmod +x /usr/local/bin/entrypoint.sh \
    && useradd --system --create-home app
USER app
ENV PERFPILOT_DOCKER=true DEPLOYMENT_MODE=local MCP_TRANSPORT=http \
    MCP_HTTP_PREFIX=/perfpilot-mcp-perfviz HTTP_PORT=8119 \
    OTEL_SERVICE_NAME=perfpilot-mcp-perfviz FASTMCP_JSON_RESPONSE=true \
    FASTMCP_CHECK_FOR_UPDATES=off PYTHONDONTWRITEBYTECODE=1
EXPOSE 8119
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD wget -q -O /dev/null "http://127.0.0.1:${HTTP_PORT}${MCP_HTTP_PREFIX}/health" || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
