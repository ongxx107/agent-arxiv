import clsx from "clsx";
import { CircleCheck, CornerDownLeft, LoaderCircle, Square } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { type AskSource, type AskStep, streamAnswer } from "../api/ask";
import Markdown from "../components/Markdown";
import { ErrorNote } from "../components/ui";
import { plural } from "../lib/format";
import { useTitle } from "../lib/useTitle";

const OFFLINE_MODEL = "offline-heuristics";
const EXAMPLES = [
  "Does reciprocal rank fusion hold up when it is replicated?",
  "How do multi-step LLM agents fail, and how often?",
  "When should a language model abstain from answering?",
];

interface Run {
  question: string;
  steps: AskStep[];
  sources: AskSource[];
  answer: string;
  state: "running" | "done" | "error";
  model?: string;
  error?: string;
}

/** Turn the answer's [2] and [1, 3] markers into links to the numbered sources. */
export function linkCitations(text: string, known: number): string {
  return text.replace(/\[(\d+(?:\s*,\s*\d+)*)\]/g, (whole, list: string) => {
    const numbers = list.split(",").map((n) => Number(n.trim()));
    if (numbers.some((n) => n < 1 || n > known)) return whole;
    return numbers.map((n) => `[${n}](#source-${n})`).join("");
  });
}

export default function Ask() {
  const [text, setText] = useState("");
  const [run, setRun] = useState<Run | null>(null);
  const controller = useRef<AbortController | null>(null);
  useTitle(run ? run.question : "Ask");

  useEffect(() => () => controller.current?.abort(), []);

  const ask = (question: string) => {
    controller.current?.abort();
    const mine = new AbortController();
    controller.current = mine;
    setRun({ question, steps: [], sources: [], answer: "", state: "running" });
    // Ignore anything that arrives for a question the reader has moved on from.
    const apply = (change: (run: Run) => Run) =>
      setRun((current) => (current && !mine.signal.aborted ? change(current) : current));

    streamAnswer(
      question,
      (event) => {
        if (event.event === "step") apply((r) => ({ ...r, steps: [...r.steps, event.data] }));
        else if (event.event === "sources") apply((r) => ({ ...r, sources: event.data.sources }));
        else if (event.event === "token") apply((r) => ({ ...r, answer: r.answer + event.data.text }));
        else if (event.event === "error") apply((r) => ({ ...r, state: "error", error: event.data.message }));
        else if (event.event === "done") {
          apply((r) => ({
            ...r,
            state: "done",
            model: event.data.model,
            answer: event.data.answer || r.answer,
            sources: event.data.sources.length ? event.data.sources : r.sources,
          }));
        }
      },
      mine.signal,
    )
      .then(() => apply((r) => (r.state === "running" ? { ...r, state: "done" } : r)))
      .catch((error: unknown) =>
        apply((r) => ({
          ...r,
          state: "error",
          error: error instanceof Error ? error.message : String(error),
        })),
      );
  };

  const stop = () => {
    controller.current?.abort();
    setRun((current) => current && { ...current, state: "done" });
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (text.trim()) ask(text.trim());
  };
  const running = run?.state === "running";

  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-semibold">Ask the archive</h1>
      <p className="mt-1 text-sm text-ink-2">
        Answers are written from the published papers only, and every claim points at the
        passage it came from. You can watch the retrieval steps as they run.
      </p>

      <form onSubmit={submit} className="mt-5 flex gap-2">
        <input
          className="input py-2.5 text-base"
          placeholder="Ask a research question"
          aria-label="Your question"
          value={text}
          maxLength={500}
          onChange={(e) => setText(e.target.value)}
        />
        {running ? (
          <button type="button" className="btn px-4" onClick={stop}>
            <Square className="size-3.5" aria-hidden />
            Stop
          </button>
        ) : (
          <button type="submit" className="btn btn-primary px-4" disabled={!text.trim()}>
            Ask
            <CornerDownLeft className="size-3.5" aria-hidden />
          </button>
        )}
      </form>

      {!run && (
        <div className="mt-4">
          <p className="eyebrow mb-2">Try one of these</p>
          <ul className="space-y-1.5">
            {EXAMPLES.map((example) => (
              <li key={example}>
                <button
                  type="button"
                  className="link text-left text-sm"
                  onClick={() => {
                    setText(example);
                    ask(example);
                  }}
                >
                  {example}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {run && (
        <div className="mt-8 space-y-6">
          <h2 className="font-serif text-xl leading-snug font-semibold">{run.question}</h2>
          <Trace steps={run.steps} running={running && !run.answer} />

          {run.error && <ErrorNote error={run.error} title="Could not answer" />}

          {run.answer && (
            <section aria-labelledby="answer-heading" aria-live="polite">
              <h3 id="answer-heading" className="eyebrow mb-2">
                Answer
              </h3>
              <Markdown
                className="prose-paper prose-answer"
                text={linkCitations(run.answer, run.sources.length)}
                components={{
                  a: ({ href, children }) =>
                    href?.startsWith("#source-") ? (
                      <a
                        href={href}
                        className="mx-0.5 rounded bg-accent-wash px-1 text-[0.8em] font-medium text-accent no-underline!"
                        title={run.sources[Number(href.slice(8)) - 1]?.title}
                      >
                        {children}
                      </a>
                    ) : (
                      <a href={href} target="_blank" rel="noopener noreferrer nofollow">
                        {children}
                      </a>
                    ),
                }}
              />
              {/* In offline mode the answer itself says that no model wrote it. */}
              {run.state === "done" && run.model && run.model !== OFFLINE_MODEL && (
                <p className="mt-3 text-xs text-ink-3">
                  Written by {run.model} from the sources below. Check them before relying on it.
                </p>
              )}
            </section>
          )}

          {run.sources.length > 0 && <Sources sources={run.sources} settled={run.state === "done"} />}
        </div>
      )}
    </div>
  );
}

function stepText(step: AskStep): { title: string; detail?: string } {
  switch (step.step) {
    case "plan":
      return {
        title: `Planned ${plural(step.queries.length, "search", "searches")}`,
        detail: step.queries.join(" · "),
      };
    case "retrieve":
      return {
        title: `Found ${plural(step.passages, "passage")} in ${plural(step.papers, "paper")}`,
        detail: step.queries.length > 1 ? undefined : step.queries[0],
      };
    case "expand":
      return step.passages_added > 0
        ? {
            title: `Followed the knowledge graph to ${plural(step.passages_added, "more passage")}`,
            detail: step.concepts.length ? `through ${step.concepts.join(", ")}` : undefined,
          }
        : { title: "The knowledge graph added nothing new" };
    case "grade":
      return {
        title:
          step.graded != null
            ? `Kept ${step.kept} of ${plural(step.graded, "passage")} as relevant`
            : "Found nothing relevant",
        detail:
          !step.sufficient && step.follow_up
            ? `Not enough yet. Searching again: ${step.follow_up}`
            : undefined,
      };
  }
}

/** The workflow's steps, as they happen: plan, retrieve, expand, grade. */
function Trace({ steps, running }: { steps: AskStep[]; running: boolean }) {
  if (!steps.length && !running) return null;
  return (
    <ol className="space-y-1.5 border-l border-line pl-4 text-sm" aria-label="Retrieval steps">
      {steps.map((step, i) => {
        const { title, detail } = stepText(step);
        return (
          <li key={i} className="flex gap-2">
            <CircleCheck className="mt-0.5 size-4 shrink-0 text-ink-3" aria-hidden />
            <span>
              {title}
              {detail && <span className="block text-xs text-ink-2">{detail}</span>}
            </span>
          </li>
        );
      })}
      {running && (
        <li className="flex gap-2 text-ink-2" role="status">
          <LoaderCircle className="mt-0.5 size-4 shrink-0 animate-spin" aria-hidden />
          {steps.length ? "Working" : "Starting"}…
        </li>
      )}
    </ol>
  );
}

function Sources({ sources, settled }: { sources: AskSource[]; settled: boolean }) {
  const anyCited = sources.some((source) => source.cited);
  return (
    <section aria-labelledby="sources-heading">
      <h3 id="sources-heading" className="eyebrow mb-2">
        Sources
      </h3>
      <ol className="space-y-2">
        {sources.map((source) => (
          <li
            key={source.n}
            id={`source-${source.n}`}
            className={clsx(
              "card scroll-mt-20 p-3 text-sm target:border-accent",
              settled && anyCited && !source.cited && "opacity-60",
            )}
          >
            <p className="flex flex-wrap items-baseline gap-x-2">
              <span className="rounded bg-accent-wash px-1 text-xs font-medium text-accent tabular-nums">
                {source.n}
              </span>
              <Link className="link font-medium text-ink" to={`/papers/${source.paper_id}`}>
                {source.title}
              </Link>
              <span className="text-xs text-ink-2">{source.section}</span>
              {settled && anyCited && !source.cited && (
                <span className="text-xs text-ink-3">retrieved, not cited</span>
              )}
            </p>
            <p className="mt-1.5 font-serif leading-relaxed text-ink-2">{source.excerpt}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
