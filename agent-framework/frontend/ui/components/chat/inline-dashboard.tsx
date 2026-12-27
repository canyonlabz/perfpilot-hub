"use client";

import { useEffect, useRef, useState } from "react";
import { fetchTaskDashboard } from "@/lib/api";
import type { PerformanceDashboard } from "@/lib/types";

export interface DashboardLink {
  task_id: string;
  index: number;
}

// Share the static bundle across views. Never share a task response.
let renderer: Promise<string> | undefined;
function rendererHead() {
  return renderer ??= fetch("/api/dashboards/renderer")
    .then(async (response) => {
      if (!response.ok || !response.headers.get("content-type")?.startsWith("text/plain")) {
        throw new Error("Renderer unavailable");
      }
      return response.text();
    })
    .catch((error) => {
      renderer = undefined;
      throw error;
    });
}

function frameDocument(head: string, dashboard: PerformanceDashboard) {
  // Match Prefab's standalone document. Only the installed bundle is executable.
  const data = JSON.stringify(dashboard.app).replace(/</g, "\\u003c");
  const dark = document.documentElement.dataset.theme === "dark";
  return `<!doctype html><html lang="en" class="${dark ? "dark" : ""}"><head>
    <meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'">
    ${head}
    <style>body{margin:0}#root{padding:clamp(12px,3vw,24px);min-width:0}</style>
    </head><body><div id="root"></div>
    <script id="prefab:initial-data" type="application/json">${data}</script>
    <script>
      const root = document.getElementById("root");
      new ResizeObserver(() => {
        if (root.childElementCount) parent.postMessage({
          type: "perfpilot:dashboard-size", height: root.offsetHeight,
          rendered: !!root.querySelector('[role="tablist"]')
        }, "*");
      }).observe(root);
    </script></body></html>`;
}

interface InlineDashboardProps extends DashboardLink {
  threadId: string;
  onRendered: (key: string) => void;
}

export function InlineDashboard({ threadId, task_id, index, onRendered }: InlineDashboardProps) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState("");
  const [height, setHeight] = useState(0);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    let reported = false;
    function resize(event: MessageEvent) {
      if (!frame.current || event.source !== frame.current.contentWindow ||
          event.data?.type !== "perfpilot:dashboard-size") return;
      const size = event.data.height;
      if (!Number.isFinite(size) || size <= 0) return;
      clearTimeout(timer);
      setHeight(Math.min(1800, Math.ceil(size)));
      if (!reported && event.data.rendered === true) {
        reported = true;
        onRendered(`${task_id}:${index}`);
      }
    }
    window.addEventListener("message", resize);
    Promise.all([rendererHead(), fetchTaskDashboard(threadId, task_id, index, signal)])
      .then(([head, dashboard]) => {
        if (signal.aborted) return;
        setPage(frameDocument(head, dashboard));
        timer = setTimeout(() => setFailed(true), 15000);
      })
      .catch(() => { if (!signal.aborted) setFailed(true); });
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener("message", resize);
    };
  }, [threadId, task_id, index, attempt, onRendered]);

  return (
    <div className="pp-msg-row">
      <section aria-label="Performance dashboard" className="w-full min-w-0 overflow-hidden rounded-xl border border-[var(--border)]">
        {failed ? (
          <div role="status" className="flex items-center justify-between gap-3 p-4 text-sm">
            Dashboard unavailable. The summary is still available above.
            <button className="underline" onClick={() => {
              setFailed(false);
              setHeight(0);
              setPage("");
              setAttempt((value) => value + 1);
            }}>Retry dashboard</button>
          </div>
        ) : (
          <>
            {!height && <p role="status" className="p-4 text-sm">Loading performance dashboard…</p>}
            {page && <iframe
              ref={frame}
              title="Interactive performance results"
              sandbox="allow-scripts"
              referrerPolicy="no-referrer"
              className="block w-full border-0"
              style={{ height: height || 1 }}
              srcDoc={page}
            />}
          </>
        )}
      </section>
    </div>
  );
}
