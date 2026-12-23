import { Search as SearchIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { useSearchParams } from "react-router";
import type { SearchHit, SearchMode } from "../api/client";
import { useSearch } from "../api/hooks";
import { PaperCard } from "../components/PaperCard";
import { Snippet } from "../components/Snippet";
import { EmptyState, Loaded, Segmented } from "../components/ui";
import { plural, truncate } from "../lib/format";
import { useTitle } from "../lib/useTitle";

const MODES: { id: SearchMode; label: string; note: string }[] = [
  {
    id: "hybrid",
    label: "Hybrid",
    note: "Keyword and meaning-based results, merged by reciprocal rank fusion.",
  },
  { id: "keyword", label: "Keyword", note: "Full-text match on the words you typed." },
  {
    id: "semantic",
    label: "Semantic",
    note: "Closest in meaning, by embedding similarity, even with no words in common.",
  },
];

export function Search() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const mode = MODES.find((m) => m.id === params.get("mode")) ?? MODES[0]!;
  const results = useSearch(q, mode.id);
  useTitle(q ? `Search: ${q}` : "Search");

  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-semibold">Search</h1>
      {/* Keyed by the query so the box follows the address bar, e.g. on Back. */}
      <QueryBox
        key={q}
        initial={q}
        onSubmit={(text) => {
          const next = new URLSearchParams(params);
          next.set("q", text);
          setParams(next);
        }}
      />
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
        <Segmented
          label="Search mode"
          options={MODES}
          value={mode.id}
          onChange={(id) => {
            const next = new URLSearchParams(params);
            if (id === "hybrid") next.delete("mode");
            else next.set("mode", id);
            setParams(next);
          }}
        />
        <p className="text-xs text-ink-2">{mode.note}</p>
      </div>

      <div className="mt-6">
        {!q.trim() ? (
          <EmptyState title="Search the archive">
            Try a topic, a method or a question, such as “retrieval fusion” or “how do agents
            fail”.
          </EmptyState>
        ) : (
          <Loaded query={results} label="Searching">
            {(data) =>
              data.hits.length === 0 ? (
                <EmptyState title={`Nothing in the archive matches “${data.query}”`}>
                  Results below a relevance floor are left out instead of padding the list.
                  {mode.id === "keyword" && " Semantic or hybrid search may find related work."}
                </EmptyState>
              ) : (
                <>
                  <p className="mb-3 text-sm text-ink-2">{plural(data.hits.length, "result")}</p>
                  <ol className="space-y-3">
                    {data.hits.map((hit) => (
                      <li key={hit.paper.id}>
                        <PaperCard paper={hit.paper}>
                          {hit.snippet ? (
                            <Snippet text={hit.snippet} />
                          ) : (
                            // Found by meaning alone: there are no matched words to show.
                            <p>{hit.paper.tldr ?? truncate(hit.paper.abstract, 280)}</p>
                          )}
                          <p className="mt-2 text-xs text-ink-3">{whyMatched(hit)}</p>
                        </PaperCard>
                      </li>
                    ))}
                  </ol>
                </>
              )
            }
          </Loaded>
        )}
      </div>
    </div>
  );
}

/** Says which of the two retrievers found the paper, and how highly each ranked it. */
export function whyMatched(hit: SearchHit): string {
  const parts: string[] = [];
  if (hit.keyword_rank != null) parts.push(`keyword match #${hit.keyword_rank}`);
  if (hit.semantic_rank != null) parts.push(`semantic match #${hit.semantic_rank}`);
  if (hit.similarity != null) parts.push(`similarity ${hit.similarity.toFixed(2)}`);
  return parts.length ? `Matched by ${parts.join(" · ")}` : "";
}

function QueryBox({ initial, onSubmit }: { initial: string; onSubmit: (q: string) => void }) {
  const [text, setText] = useState(initial);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (text.trim()) onSubmit(text.trim());
  };
  return (
    <form onSubmit={submit} role="search" className="mt-4 flex gap-2">
      <div className="relative flex-1">
        <SearchIcon
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-3"
          aria-hidden
        />
        <input
          className="input py-2.5 pl-9 text-base"
          type="search"
          autoFocus
          placeholder="Search titles, abstracts and full text"
          aria-label="Search query"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </div>
      <button type="submit" className="btn btn-primary px-4">
        Search
      </button>
    </form>
  );
}
