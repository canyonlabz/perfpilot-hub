"use client";

import { Check, Loader2, X } from "lucide-react";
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

function StatusIcon({ status }: { status: TaskStatus }) {
  if (status === "completed") return <Check className="h-3 w-3" />;
  if (status === "failed" || status === "cancelled") return <X className="h-3 w-3" />;
  return <Loader2 className="h-3 w-3 animate-spin" />;
}

/**
 * Inline, curated live progress for specialist tasks delegated in the active
 * thread. Shows only the agent name, a friendly status, and the latest
 * progress line — never raw task results or tool arguments.
 */
export function SpecialistProgressList({
  items,
}: {
  items: SpecialistProgress[];
}) {
  if (!items.length) return null;
  return (
    <>
      {items.map((it) => (
        <div key={it.taskId} className="pp-chip-row" data-role="assistant">
          <span className="pp-chip" title={it.progress ?? undefined}>
            <StatusIcon status={it.status} />
            {titleCase(it.agentName)}: {statusLabel(it.status)}
            {it.progress ? ` — ${it.progress}` : ""}
          </span>
        </div>
      ))}
    </>
  );
}
