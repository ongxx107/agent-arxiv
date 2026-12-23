import { useAuth } from "../store/auth";
import { ApiError, describeError } from "./client";

export interface AskSource {
  n: number;
  paper_id: string;
  title: string;
  section: string;
  excerpt: string;
  cited?: boolean;
}

export type AskStep =
  | { step: "plan"; queries: string[]; concepts?: string[] }
  | { step: "retrieve"; queries: string[]; passages: number; papers: number }
  | { step: "expand"; concepts: string[]; papers: string[]; passages_added: number }
  | { step: "grade"; graded?: number; kept: number; sufficient: boolean; follow_up?: string | null };

export type AskEvent =
  | { event: "step"; data: AskStep }
  | { event: "sources"; data: { sources: AskSource[] } }
  | { event: "token"; data: { text: string } }
  | { event: "done"; data: { model: string; answer: string; sources: AskSource[] } }
  | { event: "error"; data: { message: string } };

/**
 * Incremental parser for a server-sent event stream. Feed it chunks as they
 * arrive; it returns the events completed so far and keeps any partial one.
 */
export function createSSEParser(): (chunk: string) => AskEvent[] {
  let buffer = "";
  return (chunk) => {
    buffer += chunk.replaceAll("\r\n", "\n");
    const events: AskEvent[] = [];
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (data.length) {
        try {
          events.push({ event, data: JSON.parse(data.join("\n")) } as AskEvent);
        } catch {
          // A malformed event is dropped; the stream itself is still good.
        }
      }
      boundary = buffer.indexOf("\n\n");
    }
    return events;
  };
}

/** Ask a question and receive the workflow's progress, sources and answer as they happen. */
export async function streamAnswer(
  question: string,
  onEvent: (event: AskEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const token = useAuth.getState().token;
  const response = await fetch("/api/v1/ask", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ question }),
    signal,
  });
  if (!response.ok || !response.body) {
    const body = await response.json().catch(() => undefined);
    throw new ApiError(response.status, describeError(body, response.status));
  }
  const parse = createSSEParser();
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    for (const event of parse(value)) onEvent(event);
  }
}
