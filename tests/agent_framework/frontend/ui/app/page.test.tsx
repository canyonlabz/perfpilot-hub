import type { ReactNode } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import HomePage from "@/app/page";

const storageKey = "perfpilot_active_thread_id";

// Observe the props passed to CopilotKit without starting a chat runtime.
vi.mock("@copilotkit/react-core", () => ({
  CopilotKit: ({ threadId, children }: { threadId: string; children: ReactNode }) => (
    <section aria-label={threadId}>{children}</section>
  ),
}));
vi.mock("@/components/chat/chat-panel", () => ({
  ChatPanel: ({ threadId }: { threadId: string }) => <input aria-label={"Draft " + threadId} />,
}));
vi.mock("@/components/sidebar/thread-sidebar", () => ({
  ThreadSidebar: ({ onSelectThread }: { onSelectThread: (id: string) => void }) => (
    <button onClick={() => onSelectThread("beta")}>Open beta</button>
  ),
}));
vi.mock("@/components/layout/header", () => ({ Header: () => null }));
vi.mock("@/components/catalog/catalog-panel", () => ({ CatalogPanel: () => null }));
vi.mock("@/components/tasks/task-progress-panel", () => ({ TaskProgressPanel: () => null }));

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

function serveThreads(ids: string[], session = Promise.resolve(Response.json({
  user_id: "visitor", session_id: "session-a",
}))) {
  const request = vi.fn(async (url: string, options?: RequestInit) => {
    if (url === "/api/sessions/me") return session;
    if (url === "/api/settings") return Response.json({ context_indicator: { enabled: true } });
    if (url.split("?")[0] === "/api/threads") {
      if (options?.method === "POST") return Response.json({ thread_id: "new" });
      return Response.json({ threads: ids.map(thread_id => ({ thread_id })) });
    }
    throw new Error("Unexpected request: " + url);
  });
  vi.stubGlobal("fetch", request);
  return request;
}

it("waits for session bootstrap before loading threads and restoring a valid selection", async () => {
  let release!: (response: Response) => void;
  const session = new Promise<Response>(resolve => { release = resolve; });
  localStorage.setItem(storageKey, "beta");
  const request = serveThreads(["alpha", "beta"], session);
  render(<HomePage />);
  expect(request.mock.calls).toEqual([["/api/sessions/me"]]);
  expect(screen.queryByRole("region")).toBeNull();

  release(Response.json({ user_id: "visitor", session_id: "session-a" }));
  await screen.findByRole("region", { name: "beta" });
});

it("ignores a saved thread outside the current user's list", async () => {
  localStorage.setItem(storageKey, "unavailable");
  serveThreads(["alpha"]);
  render(<HomePage />);
  await screen.findByRole("region", { name: "alpha" });
  expect(localStorage.getItem(storageKey)).toBe("alpha");
});

it("creates a new conversation when no threads are available", async () => {
  localStorage.setItem(storageKey, "unavailable");
  const request = serveThreads([]);
  render(<HomePage />);
  await screen.findByRole("region", { name: "new" });
  expect(request).toHaveBeenCalledWith("/api/threads", expect.objectContaining({ method: "POST" }));
  expect(localStorage.getItem(storageKey)).toBe("new");
});

it("remounts the conversation on selection so local state cannot follow the user to another thread", async () => {
  serveThreads(["alpha", "beta"]);
  render(<HomePage />);
  const draft = await screen.findByRole("textbox", { name: "Draft alpha" });
  fireEvent.change(draft, { target: { value: "only in alpha" } });
  fireEvent.click(screen.getByRole("button", { name: "Open beta" }));
  expect(screen.queryByRole("region", { name: "alpha" })).toBeNull();
  expect(screen.getByRole("region", { name: "beta" })).toBeTruthy();
  expect(screen.getByRole<HTMLInputElement>("textbox", { name: "Draft beta" }).value).toBe("");
  expect(localStorage.getItem(storageKey)).toBe("beta");
});
