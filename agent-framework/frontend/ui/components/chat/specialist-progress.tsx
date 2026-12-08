"use client";

import { useEffect, useRef } from "react";
import type { SpecialistProgress } from "@/lib/useSpecialistProgress";
import type { TaskStatus } from "@/lib/types";

function titleCase(name: string): string {
  return name.replace(/-/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function statusLabel(status: TaskStatus): string {
  switch (status) {
    case "pending":
      return "queued";
    case "running":
      return "working";
    case "completed":
      return "completed";
    case "failed":
      return "failed";
    case "cancelled":
      return "cancelled";
    default:
      return status;
  }
}

/**
 * Specialist progress is now delivered directly in the chat (the orchestrator's
 * pushed completion summary), so a visible status chip is redundant. We keep the
 * information in the DOM as hidden HTML comments — inspectable for debugging,
 * zero visual footprint — rather than rendering a visible chip. Comment nodes
 * are created via document.createComment, which does not parse HTML, so there is
 * no injection risk from agent-supplied text.
 */
export function SpecialistProgressList({
  items,
}: {
  items: SpecialistProgress[];
}) {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.replaceChildren(); // clear previously rendered comment nodes
    for (const it of items) {
      const text = `${titleCase(it.agentName)}: ${statusLabel(it.status)}${
        it.progress ? ` — ${it.progress}` : ""
      }`;
      el.appendChild(document.createComment(` INFO: ${text} `));
    }
  }, [items]);
  return <span ref={ref} hidden data-specialist-progress />;
}
