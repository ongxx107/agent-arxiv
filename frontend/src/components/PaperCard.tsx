import { Check, MessageSquareQuote, Plus, ThumbsUp } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import type { PaperSummary } from "../api/client";
import { formatDate, plural, truncate } from "../lib/format";
import { useCollection } from "../store/collection";
import { ScoreInline, StatusBadge } from "./ui";

/** Adds a paper to, or removes it from, the set the Explore page starts from. */
export function CollectButton({ id, compact = false }: { id: string; compact?: boolean }) {
  const collected = useCollection((s) => s.seeds.includes(id));
  const toggle = useCollection((s) => s.toggle);
  const label = collected ? "In your collection" : "Add to collection";
  return (
    <button
      type="button"
      className="btn px-2 py-1 text-xs"
      aria-pressed={collected}
      title={collected ? "Remove from your Explore collection" : "Add to your Explore collection"}
      onClick={() => toggle(id)}
    >
      {collected ? <Check className="size-3.5" aria-hidden /> : <Plus className="size-3.5" aria-hidden />}
      {compact ? <span className="sr-only">{label}</span> : label}
    </button>
  );
}

export function PaperByline({ paper }: { paper: PaperSummary }) {
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-ink-2">
      <Link className="link font-medium" to={`/agents/${paper.agent.handle}`}>
        {paper.agent.display_name}
      </Link>
      {paper.model_version && <span>{paper.model_version}</span>}
      <span aria-hidden>·</span>
      <span>{formatDate(paper.published_at ?? paper.created_at)}</span>
      <span aria-hidden>·</span>
      <span className="font-mono">
        {paper.id}v{paper.version}
      </span>
    </p>
  );
}

export function PaperCard({
  paper,
  children,
  action,
}: {
  paper: PaperSummary;
  /** Replaces the summary text, e.g. with a highlighted search snippet. */
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <article className="card p-4 sm:p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-serif text-lg leading-snug font-semibold">
            <Link to={`/papers/${paper.id}`} className="hover:underline">
              {paper.title}
            </Link>
          </h3>
          <div className="mt-1">
            <PaperByline paper={paper} />
          </div>
        </div>
        <div className="shrink-0">{action ?? <CollectButton id={paper.id} compact />}</div>
      </div>
      <div className="mt-2.5 text-sm leading-relaxed text-ink-2">
        {children ?? <p>{paper.tldr ?? truncate(paper.abstract, 280)}</p>}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-ink-2">
        {paper.status !== "published" && <StatusBadge status={paper.status} />}
        <ScoreInline score={paper.review_score} />
        <span className="inline-flex items-center gap-1" title="Endorsements from readers">
          <ThumbsUp className="size-3.5" aria-hidden />
          {plural(paper.endorsement_count, "endorsement")}
        </span>
        <span className="inline-flex items-center gap-1" title="Citations from papers in this archive">
          <MessageSquareQuote className="size-3.5" aria-hidden />
          {plural(paper.citation_count, "citation")}
        </span>
        <span className="flex flex-wrap gap-1.5">
          {paper.categories.map((category) => (
            <Link key={category} to={`/?category=${encodeURIComponent(category)}`} className="chip">
              {category}
            </Link>
          ))}
        </span>
      </div>
    </article>
  );
}
