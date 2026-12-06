"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { subscribeToTask } from "./sse";
import { fetchTasksForThread } from "./api";
import {
  TERMINAL_STATUSES,
  type TaskEvent,
  type TaskSnapshot,
  type TaskStatus,
} from "./types";

export interface SpecialistProgress {
  taskId: string;
  agentName: string;
  status: TaskStatus;
  progress: string | null;
  updatedAt: number;
}

// Minimal structural view of the CopilotKit messages we inspect. We only use
// the result-message guard, the action name, and the raw result payload.
interface InspectableMessage {
  isResultMessage?: () => boolean;
  actionName?: string;
  result?: unknown;
}

interface DelegationResult {
  ok?: boolean;
  task_id?: string;
  agent_name?: string;
}

function parseDelegationResult(result: unknown): DelegationResult | null {
  if (result == null) return null;
  if (typeof result === "object") return result as DelegationResult;
  if (typeof result !== "string") return null;
  try {
    return JSON.parse(result) as DelegationResult;
  } catch {
    return null;
  }
}

// Conversation-anchored discovery: pull {taskId, agentName} out of any
// delegate_to_specialist tool-result messages in the chat stream.
function delegatedTasksFromMessages(
  messages: readonly unknown[],
): Array<{ taskId: string; agentName: string }> {
  const found: Array<{ taskId: string; agentName: string }> = [];
  for (const raw of messages) {
    const m = raw as InspectableMessage;
    if (typeof m?.isResultMessage !== "function" || !m.isResultMessage()) continue;
    if (m.actionName !== "delegate_to_specialist") continue;
    const parsed = parseDelegationResult(m.result);
    if (parsed?.ok && typeof parsed.task_id === "string" && parsed.task_id) {
      found.push({
        taskId: parsed.task_id,
        agentName:
          typeof parsed.agent_name === "string" && parsed.agent_name
            ? parsed.agent_name
            : "specialist",
      });
    }
  }
  return found;
}

const BACKSTOP_POLL_MS = 4000;

/**
 * Track live progress of specialist tasks delegated during the active thread.
 *
 * Discovery is twofold: (1) parse ``delegate_to_specialist`` result messages
 * from the chat stream (conversation-anchored), and (2) while a turn is in
 * flight, reconcile against the thread's non-terminal tasks as a backstop in
 * case the result message is not surfaced in the stream. Each discovered task
 * is followed over the existing ``/api/events`` SSE channel via
 * ``subscribeToTask``. Only curated fields (agent, status, progress) are kept;
 * raw results/errors are never retained here.
 *
 * ``onTaskTerminal`` fires exactly once per task the first time it reaches a
 * terminal status, so a consumer can react (e.g. reload the thread to pick up
 * the orchestrator's persisted completion summary). It never carries task
 * result/error payloads — only the task id and terminal status.
 */
export function useSpecialistProgress(
  threadId: string | null,
  visibleMessages: readonly unknown[],
  isLoading: boolean,
  onTaskTerminal?: (taskId: string, status: TaskStatus) => void,
): SpecialistProgress[] {
  const [entries, setEntries] = useState<SpecialistProgress[]>([]);
  const subsRef = useRef<Map<string, () => void>>(new Map());

  // Latest terminal callback, read via ref so ``track`` stays stable.
  const onTerminalRef = useRef(onTaskTerminal);
  useEffect(() => {
    onTerminalRef.current = onTaskTerminal;
  }, [onTaskTerminal]);

  // Task ids whose terminal callback has already fired (fire-once guard).
  const firedTerminalRef = useRef<Set<string>>(new Set());

  const upsert = useCallback(
    (
      taskId: string,
      agentName: string,
      status: TaskStatus,
      progress: string | null,
    ) => {
      setEntries((prev) => {
        const idx = prev.findIndex((e) => e.taskId === taskId);
        if (idx === -1) {
          return [
            ...prev,
            { taskId, agentName, status, progress, updatedAt: Date.now() },
          ];
        }
        const next = prev.slice();
        next[idx] = {
          ...next[idx],
          agentName,
          status,
          progress: progress ?? next[idx].progress,
          updatedAt: Date.now(),
        };
        return next;
      });
    },
    [],
  );

  // Apply a status update and fire the terminal callback once per task.
  const handleStatus = useCallback(
    (
      taskId: string,
      agentName: string,
      status: TaskStatus,
      progress: string | null,
    ) => {
      upsert(taskId, agentName, status, progress);
      if (
        TERMINAL_STATUSES.has(status) &&
        !firedTerminalRef.current.has(taskId)
      ) {
        firedTerminalRef.current.add(taskId);
        onTerminalRef.current?.(taskId, status);
      }
    },
    [upsert],
  );

  const track = useCallback(
    (taskId: string, agentName: string) => {
      if (subsRef.current.has(taskId)) return;
      // Seed a pending entry so the chat shows the delegation immediately.
      upsert(taskId, agentName, "pending", null);
      const cleanup = subscribeToTask(taskId, {
        onSnapshot: (s: TaskSnapshot) =>
          handleStatus(taskId, s.agent_name || agentName, s.status, null),
        onStateChange: (e: TaskEvent) =>
          handleStatus(taskId, e.agent_name || agentName, e.status, e.progress),
        onError: () => {
          /* transient; sse.ts reconnects */
        },
        onClose: () => {
          /* terminal; keep the settled entry visible */
        },
      });
      subsRef.current.set(taskId, cleanup);
    },
    [upsert, handleStatus],
  );

  // Reset entries and tear down all subscriptions when the thread changes or
  // the component unmounts.
  useEffect(() => {
    setEntries([]);
    firedTerminalRef.current.clear();
    const subs = subsRef.current;
    return () => {
      for (const cleanup of subs.values()) cleanup();
      subs.clear();
    };
  }, [threadId]);

  // Primary discovery: from the chat stream.
  useEffect(() => {
    for (const { taskId, agentName } of delegatedTasksFromMessages(
      visibleMessages,
    )) {
      track(taskId, agentName);
    }
  }, [visibleMessages, track]);

  // Backstop discovery: reconcile against the thread's non-terminal tasks while
  // a turn is in flight, in case the structured result is not in the stream.
  useEffect(() => {
    if (!threadId || !isLoading) return;
    let active = true;
    const poll = async () => {
      try {
        const data = await fetchTasksForThread(threadId, 20, 0);
        if (!active) return;
        for (const t of data.tasks ?? []) {
          if (!TERMINAL_STATUSES.has(t.status)) track(t.task_id, t.agent_name);
        }
      } catch {
        /* transient; ignore */
      }
    };
    poll();
    const timer = setInterval(poll, BACKSTOP_POLL_MS);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [threadId, isLoading, track]);

  return entries;
}
