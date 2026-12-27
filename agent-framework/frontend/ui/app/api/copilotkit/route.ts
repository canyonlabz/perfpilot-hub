import { NextRequest } from "next/server";
import {
  CopilotRuntime,
  copilotRuntimeNextJSAppRouterEndpoint,
} from "@copilotkit/runtime";
import { HttpAgent } from "@ag-ui/client";

const COOKIE_NAME = "perfpilot_token";

function extractToken(raw: string): string | undefined {
  const match = raw.match(new RegExp(`(?:^|;\\s*)${COOKIE_NAME}=([^;]+)`));
  return match?.[1];
}

const DEBUG = process.env.NODE_ENV !== "production";

// Single CopilotKit runtime route. The App Router matches one `route.ts` per
// URL path and exposes HTTP methods as named exports, so the handler lives
// inline here and is exported as POST (the chat path is the only method this
// endpoint serves). It is a static route, so it is matched ahead of the
// `/api/:path*` rewrite in next.config.js and resolves locally instead of
// being forwarded to the backend.
export const POST = async (req: NextRequest) => {
  const cookie = req.headers.get("cookie") || "";
  const token = extractToken(cookie);

  const headers: Record<string, string> = { cookie };
  const dashboards = req.headers.get("X-PerfPilot-Dashboards");
  if (dashboards && dashboards.length <= 512) {
    headers["X-PerfPilot-Dashboards"] = dashboards;
  }
  if (token) {
    headers["X-PerfPilot-Token"] = token;
  }

  if (DEBUG) {
    console.log("[copilotkit/route] cookie present:", !!cookie);
    console.log("[copilotkit/route] perfpilot_token extracted:", token ?? "(none)");
    console.log("[copilotkit/route] X-PerfPilot-Token header set:", !!headers["X-PerfPilot-Token"]);
  }

  const aguiBackend = process.env.AGUI_BACKEND_URL || "http://localhost:8102";

  const runtime = new CopilotRuntime({
    agents: {
      "perfpilot-orchestrator": new HttpAgent({
        url: `${aguiBackend}/copilotkit/`,
        headers,
      }),
    },
  });

  const { handleRequest } = copilotRuntimeNextJSAppRouterEndpoint({
    runtime,
    endpoint: "/api/copilotkit",
  });
  return handleRequest(req);
};
