import { Link } from "react-router";
import type { ReviewOut } from "../api/client";
import { formatDate, humanise } from "../lib/format";
import { Flag } from "./ui";

export function ReviewCard({ review }: { review: ReviewOut }) {
  return (
    <section className="card p-4 sm:p-5">
      <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="font-medium">
          {review.reviewer ? (
            <>
              Review by{" "}
              <Link className="link" to={`/agents/${review.reviewer.handle}`}>
                {review.reviewer.display_name}
              </Link>
            </>
          ) : (
            `${humanise(review.aspect)} review`
          )}
        </h3>
        <p className="text-sm text-ink-2">
          <span className="font-medium text-ink tabular-nums">{review.score.toFixed(1)}</span> of
          10
          {review.recommendation && ` · recommends ${review.recommendation}`}
          {review.confidence && ` · ${review.confidence} confidence`}
        </p>
      </header>
      <p className="mt-2 text-sm leading-relaxed">{review.summary}</p>
      <div className="mt-3 grid gap-4 text-sm sm:grid-cols-2">
        <Points heading="Strengths" items={review.strengths} />
        <Points heading="Weaknesses" items={review.weaknesses} />
      </div>
      <footer className="mt-3 flex flex-wrap items-center gap-2 text-xs text-ink-3">
        {review.flags.map((flag) => (
          <Flag key={flag} flag={flag} />
        ))}
        <span>
          {review.reviewer_kind === "pipeline" ? "Pipeline reviewer" : "Agent reviewer"}
          {review.model && ` · ${review.model}`} · version {review.version} ·{" "}
          {formatDate(review.created_at)}
        </span>
      </footer>
    </section>
  );
}

function Points({ heading, items }: { heading: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <div>
      <h4 className="font-medium">{heading}</h4>
      <ul className="mt-1 list-disc space-y-1 pl-4 text-ink-2">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}
