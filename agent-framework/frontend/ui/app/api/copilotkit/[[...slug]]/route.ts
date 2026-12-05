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

// Single handler for every method and subpath under /api/copilotkit.
//
// The CopilotKit runtime endpoint is a single route mounted at the base path:
// it serves the chat GraphQL POST at /api/copilotkit and also answers a
// runtime-availability probe at GET /api/copilotkit/info. A fixed route that
// only matched the exact base path (and only exported POST) left that info
// probe unmatched, so it fell through to the backend rewrite and returned 404.
// The optional catch-all route ([[...slug]]) still matches the base path for
// the chat POST and now also matches /info, forwarding both to this handler.
async function handle(req: NextRequest) {
  const cookie = req.headers.get("cookie") || "";
  const token = extractToken(cookie);

  const headers: Record<string, string> = { cookie };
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
}

export const GET = handle;
export const POST = handle;
