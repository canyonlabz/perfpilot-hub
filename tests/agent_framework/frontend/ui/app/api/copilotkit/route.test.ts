// @vitest-environment node
import { NextRequest } from "next/server";
import { expect, it, vi } from "vitest";
import { POST } from "@/app/api/copilotkit/route";

// Echo the selected agent's outgoing headers instead of contacting AG-UI.
vi.mock("@ag-ui/client", () => ({
  HttpAgent: class {
    constructor(public options: { headers: Record<string, string> }) {}
  },
}));
vi.mock("@copilotkit/runtime", () => {
  type Agent = { options: { headers: Record<string, string> } };
  class CopilotRuntime {
    constructor(public options: { agents: Record<string, Agent> }) {}
  }
  return {
    CopilotRuntime,
    copilotRuntimeNextJSAppRouterEndpoint: ({ runtime }: { runtime: CopilotRuntime }) => ({
      async handleRequest() {
        await Promise.resolve();
        return Response.json(runtime.options.agents["perfpilot-orchestrator"].options.headers);
      },
    }),
  };
});

async function forwardedHeaders(cookie: string) {
  const response = await POST(new NextRequest("http://localhost/api/copilotkit", {
    method: "POST",
    headers: { cookie },
  }));
  expect(response.status).toBe(200);
  return response.json();
}

it("keeps overlapping CopilotKit requests bound to their own browser cookies", async () => {
  const first = "theme=light; perfpilot_token=synthetic-a";
  const second = "perfpilot_token=synthetic-b; theme=dark";
  const [a, b] = await Promise.all([forwardedHeaders(first), forwardedHeaders(second)]);
  expect(a).toMatchObject({ cookie: first, "X-PerfPilot-Token": "synthetic-a" });
  expect(b).toMatchObject({ cookie: second, "X-PerfPilot-Token": "synthetic-b" });
});

it("does not reuse an earlier token when the next request has no identity cookie", async () => {
  await forwardedHeaders("perfpilot_token=synthetic-a");
  const headers = await forwardedHeaders("old_perfpilot_token=unrelated");
  expect(headers.cookie).toBe("old_perfpilot_token=unrelated");
  expect(headers).not.toHaveProperty("X-PerfPilot-Token");
});
