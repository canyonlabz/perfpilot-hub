"use client";

import {
  Fragment,
  useState,
  useEffect,
  useLayoutEffect,
  useRef,
  useCallback,
  FormEvent,
} from "react";
import { useCopilotChat } from "@copilotkit/react-core";
import { TextMessage, Role } from "@copilotkit/runtime-client-gql";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { fetchMessages } from "@/lib/api";
import type { Message as DbMessage } from "@/lib/types";
import { useSpecialistProgress } from "@/lib/useSpecialistProgress";
import { SpecialistProgressList } from "./specialist-progress";
import { InlineDashboard, type DashboardLink } from "./inline-dashboard";
import { ArrowUp, Check, Mic, Plus, Square } from "lucide-react";

interface ChatPanelProps {
  threadId: string | null;
  onRendered: (key: string) => void;
}

function extractText(content: string | Record<string, unknown>): string {
  if (typeof content === "string") return content;
  if (content && typeof content.text === "string") return content.text;
  if (content && typeof content.content === "string") return content.content;
  return JSON.stringify(content);
}

function extractLiveContent(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content))
    return content
      .map((c: Record<string, unknown>) =>
        typeof c.text === "string" ? c.text : ""
      )
      .join("");
  return "";
}

interface HistoryMessage {
  id: string;
  threadId: string;
  role: "user" | "assistant";
  content: string;
  dashboards: DashboardLink[];
}

function dashboardLinks(message: DbMessage): DashboardLink[] {
  if (message.role !== "assistant" || message.agent_name !== "orchestrator" ||
      typeof message.content !== "object" || !message.content) return [];
  const links = message.content.dashboards;
  if (!Array.isArray(links)) return [];
  return links.filter((link): link is DashboardLink =>
    typeof link?.task_id === "string" && /^[0-9a-f-]{36}$/i.test(link.task_id) &&
    Number.isSafeInteger(link.index) && link.index >= 0);
}

// Map a /api/threads/{id}/messages payload into renderable history rows.
// Shared by the initial load, the post-turn reload, and the completion-summary
// capture so all three stay consistent.
function mapDbMessages(data: { messages?: DbMessage[] }): HistoryMessage[] {
  return (data.messages ?? [])
    .filter((m: DbMessage) => m.role === "user" || m.role === "assistant")
    .map((m: DbMessage) => ({
      id: String(m.id),
      threadId: m.thread_id,
      role: m.role as "user" | "assistant",
      content: extractText(m.content),
      dashboards: dashboardLinks(m),
    }))
    .filter((m: HistoryMessage) => m.content.length > 0);
}

// The backend tags the orchestrator's pushed specialist-completion summary with
// this source marker (conversation_messages.content.source).
const COMPLETION_CALLBACK_SOURCE = "task_executor_callback";

// True when the most recent message is a pushed completion summary — the signal
// that a specialist's result has just landed in the thread.
function endsWithCompletionSummary(data: { messages?: DbMessage[] }): boolean {
  const messages = data.messages ?? [];
  const last = messages[messages.length - 1];
  return (
    !!last &&
    typeof last.content === "object" &&
    last.content !== null &&
    (last.content as Record<string, unknown>).source ===
      COMPLETION_CALLBACK_SOURCE
  );
}

function MessageBubble({
  role,
  content,
}: {
  role: "user" | "assistant";
  content: string;
}) {
  const isUser = role === "user";
  return (
    <div className="pp-msg-row" data-role={isUser ? "user" : "assistant"}>
      <div className="pp-msg" data-role={isUser ? "user" : "assistant"}>
        {isUser ? (
          <span className="whitespace-pre-wrap">{content}</span>
        ) : (
          <div className="prose prose-sm max-w-none [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {content}
            </ReactMarkdown>
          </div>
        )}
      </div>
    </div>
  );
}

function ToolCallBubble({ name, args }: { name: string; args?: Record<string, unknown> }) {
  const isDelegation = name === "delegate_to_specialist";
  const targetAgent = isDelegation && args?.agent_name
    ? String(args.agent_name).replace(/-/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())
    : null;

  if (isDelegation) {
    return (
      <div className="pp-chip-row">
        <span className="pp-chip">
          <Check className="h-3 w-3" />
          Task delegated to {targetAgent ?? "specialist"}
        </span>
      </div>
    );
  }

  return (
    <div className="pp-chip-row">
      <span className="pp-chip">
        Using tool: <span className="font-mono">{name}</span>
      </span>
    </div>
  );
}

export function ChatPanel({ threadId, onRendered }: ChatPanelProps) {
  const {
    visibleMessages = [],
    appendMessage,
    isLoading,
    stopGeneration,
  } = useCopilotChat();

  const [historyMessages, setHistoryMessages] = useState<HistoryMessage[]>([]);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const [input, setInput] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const prevLoadingRef = useRef(false);

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    if (typeof CSS !== "undefined" && CSS.supports?.("field-sizing", "content")) {
      return;
    }
    textarea.style.height = "auto";
    const max = parseFloat(getComputedStyle(textarea).maxHeight) || 400;
    textarea.style.height = `${Math.min(textarea.scrollHeight, max)}px`;
  }, [input]);

  useEffect(() => {
    setHistoryLoaded(false);
    setHistoryMessages([]);
    if (!threadId) return;

    let active = true;
    async function load() {
      try {
        const data = await fetchMessages(threadId!);
        if (active) setHistoryMessages(mapDbMessages(data));
      } catch (err) {
        console.error("Failed to load thread history:", err);
      } finally {
        if (active) setHistoryLoaded(true);
      }
    }
    load();
    return () => { active = false; };
  }, [threadId]);

  // When streaming finishes, reload DB history to capture the new exchange
  useEffect(() => {
    if (prevLoadingRef.current && !isLoading && threadId) {
      fetchMessages(threadId).then((data) => {
        if (threadIdRef.current === threadId) setHistoryMessages(mapDbMessages(data));
      });
    }
    prevLoadingRef.current = isLoading;
  }, [isLoading, threadId]);

  // Mirrors of the latest thread id and loading flag, read inside async
  // retries without re-creating the callback on every render.
  const threadIdRef = useRef(threadId);
  useEffect(() => {
    threadIdRef.current = threadId;
  }, [threadId]);

  const isLoadingRef = useRef(isLoading);
  useEffect(() => {
    isLoadingRef.current = isLoading;
  }, [isLoading]);

  // A specialist delegated earlier in this thread finishes in the background,
  // and the orchestrator's completion summary is persisted to the thread just
  // after the terminal event. Reload the thread to surface it live — with a
  // bounded retry to beat that injection race — so the user never has to
  // navigate away and back. Never mutate history mid-stream: while a turn is
  // in flight the live messages render it, and the post-turn reload already
  // covers the completed-during-streaming case.
  const captureCompletionSummary = useCallback(() => {
    if (!threadId) return;
    const tid = threadId;
    const deadline = Date.now() + 15000;
    let tries = 0;
    const maxTries = 5;
    const run = async () => {
      if (threadIdRef.current !== tid) return; // thread switched; abort
      if (isLoadingRef.current) {
        if (Date.now() < deadline) setTimeout(run, 900);
        return; // wait out the active turn without consuming the retry budget
      }
      tries += 1;
      try {
        const data = await fetchMessages(tid);
        if (threadIdRef.current !== tid) return;
        setHistoryMessages(mapDbMessages(data));
        if (endsWithCompletionSummary(data)) return; // summary surfaced
      } catch (err) {
        console.error(
          "Failed to reload thread after specialist completion:",
          err,
        );
      }
      if (tries < maxTries && threadIdRef.current === tid) {
        setTimeout(run, 900);
      }
    };
    run();
  }, [threadId]);

  // Always show DB history. During streaming, show all visibleMessages below.
  // After streaming completes (and DB reloads), clear live to avoid duplicates.
  const liveMessages = isLoading ? visibleMessages : [];

  // Live, curated progress for specialists delegated during this thread. Fed by
  // the existing /api/events SSE channel; renders inline below the messages.
  // On terminal, pull in the orchestrator's persisted completion summary.
  const specialistProgress = useSpecialistProgress(
    threadId,
    visibleMessages,
    isLoading,
    captureCompletionSummary,
  );

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [historyMessages.length, visibleMessages.length, isLoading, specialistProgress.length]);

  async function handleSend(e?: FormEvent) {
    e?.preventDefault();
    const text = input.trim();
    if (!text || isLoading) return;
    setInput("");
    await appendMessage(new TextMessage({ content: text, role: Role.User }));
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  }

  if (!threadId) {
    return (
      <div className="pp-chat flex-1 flex items-center justify-center text-[var(--text-muted)]">
        <p className="text-sm">
          Select a thread or create a new one to start chatting.
        </p>
      </div>
    );
  }

  return (
    <div className="pp-chat flex-1 flex flex-col h-full overflow-hidden">
      <div ref={scrollRef} className="pp-messages flex-1 overflow-y-auto">
        {!historyLoaded && (
          <div className="flex items-center justify-center py-8">
            <p className="text-sm text-[var(--text-muted)] animate-pulse">
              Loading conversation...
            </p>
          </div>
        )}

        {historyMessages.map((msg) => msg.threadId === threadId && (
          <Fragment key={`db-${threadId}-${msg.id}`}>
            <MessageBubble role={msg.role} content={msg.content} />
            {msg.dashboards.map(({ task_id, index }) => (
              <InlineDashboard key={`${task_id}-${index}`} threadId={threadId}
                task_id={task_id} index={index} onRendered={onRendered} />
            ))}
          </Fragment>
        ))}

        {liveMessages.map((msg) => {
          if (msg.isTextMessage()) {
            return (
              <MessageBubble
                key={msg.id}
                role={msg.role === Role.User ? "user" : "assistant"}
                content={extractLiveContent(msg.content)}
              />
            );
          }
          if (msg.isActionExecutionMessage()) {
            return (
              <ToolCallBubble
                key={msg.id}
                name={msg.name}
                args={msg.arguments as Record<string, unknown> | undefined}
              />
            );
          }
          return null;
        })}

        <SpecialistProgressList items={specialistProgress} />

        {historyLoaded &&
          historyMessages.length > 0 &&
          liveMessages.length === 0 &&
          !isLoading && (
            <div className="pp-divider">
              End of history — continue the conversation below
            </div>
          )}

        {isLoading &&
          liveMessages.filter(
            (m) => m.isTextMessage() && m.role !== Role.User
          ).length === 0 && (
            <div className="pp-msg-row" data-role="assistant">
              <div className="pp-msg" data-role="assistant">
                <p className="animate-pulse text-[var(--text-muted)]">
                  PerfPilot is thinking...
                </p>
              </div>
            </div>
          )}
      </div>

      <div className="pp-composer-wrap shrink-0">
        <form onSubmit={handleSend} className="pp-composer">
          <textarea
            ref={textareaRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask PerfPilot anything about performance testing…"
            className="pp-composer-input"
            rows={2}
            disabled={isLoading}
            aria-label="Message PerfPilot"
          />
          <div className="pp-composer-actions">
            <div className="flex items-center gap-1">
              <button
                type="button"
                className="pp-icon-btn"
                title="Attach file"
                aria-label="Attach file"
              >
                <Plus className="h-[18px] w-[18px]" />
              </button>
              <span className="pp-composer-hint">
                Enter to send · Shift+Enter for new line
              </span>
            </div>
            <div className="flex items-center gap-1">
              <button
                type="button"
                className="pp-icon-btn"
                title="Dictate"
                aria-label="Dictate message"
              >
                <Mic className="h-4 w-4" />
              </button>
              <button
                type={isLoading ? "button" : "submit"}
                onClick={isLoading ? stopGeneration : undefined}
                disabled={!isLoading && !input.trim()}
                className="pp-send"
                aria-label={isLoading ? "Stop generating" : "Send message"}
              >
                {isLoading ? (
                  <Square className="h-3.5 w-3.5" />
                ) : (
                  <ArrowUp className="h-4 w-4" />
                )}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
