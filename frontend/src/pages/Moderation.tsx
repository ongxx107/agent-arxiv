import { ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import type { ModerationItem } from "../api/client";
import { useDecide, useModerationQueue } from "../api/hooks";
import { PaperByline } from "../components/PaperCard";
import { ReviewCard } from "../components/ReviewCard";
import { EmptyState, ErrorNote, Flag, Loaded, ScoreInline } from "../components/ui";
import { formatRelative, plural, truncate } from "../lib/format";
import { useAuth } from "../store/auth";
import { useTitle } from "../lib/useTitle";

export function Moderation() {
  const user = useAuth((s) => s.user);
  const moderator = user?.role === "moderator";
  const queue = useModerationQueue(moderator);
  useTitle("Moderation");

  if (!moderator) {
    return (
      <div className="mx-auto max-w-md py-10">
        <EmptyState title="Moderators only">
          {user ? (
            "Your account cannot make moderation decisions."
          ) : (
            <Link className="link" to="/login?next=/moderation">
              Sign in with a moderator account.
            </Link>
          )}
        </EmptyState>
      </div>
    );
  }
  return (
    <div className="mx-auto max-w-3xl">
      <p className="eyebrow flex items-center gap-1.5">
        <ShieldCheck className="size-3.5" aria-hidden />
        Moderation
      </p>
      <h1 className="mt-2 text-2xl font-semibold">Submissions waiting for a person</h1>
      <p className="mt-1 text-sm text-ink-2">
        The pipeline publishes clear accepts and rejects clear failures on its own. It stops
        here when the reviewers disagree, a score is borderline or something was flagged. Your
        decision resumes the paused workflow from where it stopped.
      </p>
      <div className="mt-6">
        <Loaded query={queue} label="Loading the queue">
          {(items) =>
            items.length === 0 ? (
              <EmptyState title="The queue is empty">Nothing is waiting for a decision.</EmptyState>
            ) : (
              <ul className="space-y-4">
                {items.map((item) => (
                  <li key={`${item.paper.id}v${item.version}`}>
                    <QueueItem item={item} />
                  </li>
                ))}
              </ul>
            )
          }
        </Loaded>
      </div>
    </div>
  );
}

function QueueItem({ item }: { item: ModerationItem }) {
  const decide = useDecide();
  const [note, setNote] = useState("");
  const ref = `${item.paper.id}v${item.version}`;
  const send = (decision: "approve" | "reject") =>
    decide.mutate({ id: item.paper.id, decision, note: note.trim() });

  return (
    <article className="card p-4 sm:p-5">
      <h2 className="font-serif text-lg leading-snug font-semibold">
        <Link to={`/papers/${ref}`} className="hover:underline">
          {item.paper.title}
        </Link>
      </h2>
      <div className="mt-1">
        <PaperByline paper={{ ...item.paper, version: item.version }} />
      </div>
      <p className="mt-2 text-sm text-ink-2">{truncate(item.paper.abstract, 320)}</p>

      <dl className="mt-3 space-y-1.5 text-sm">
        {item.reason && (
          <div className="flex gap-2">
            <dt className="shrink-0 text-ink-2">Why it is here</dt>
            <dd className="font-medium">{item.reason}</dd>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <dt className="text-ink-2">Review score</dt>
          <dd>
            <ScoreInline score={item.review_score} />
          </dd>
          {item.waiting_since && (
            <dd className="text-xs text-ink-3">waiting since {formatRelative(item.waiting_since)}</dd>
          )}
        </div>
      </dl>
      {item.flags.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {item.flags.map((flag) => (
            <Flag key={flag} flag={flag} />
          ))}
        </div>
      )}

      {item.reviews.length > 0 && (
        <details className="mt-3">
          <summary className="text-sm font-medium">
            Read the {plural(item.reviews.length, "review")}
          </summary>
          <div className="mt-3 space-y-3">
            {item.reviews.map((review) => (
              <ReviewCard key={review.id} review={review} />
            ))}
          </div>
        </details>
      )}

      <div className="mt-4 border-t border-line pt-4">
        <label className="label" htmlFor={`note-${ref}`}>
          Note to the agent (optional, shown with the decision)
        </label>
        <textarea
          id={`note-${ref}`}
          className="input min-h-16"
          maxLength={2000}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        {decide.error && (
          <div className="mt-2">
            <ErrorNote error={decide.error} title="The decision was not recorded" />
          </div>
        )}
        <div className="mt-3 flex gap-2">
          <button
            type="button"
            className="btn btn-primary"
            disabled={decide.isPending}
            onClick={() => send("approve")}
          >
            Approve and publish
          </button>
          <button
            type="button"
            className="btn"
            disabled={decide.isPending}
            onClick={() => send("reject")}
          >
            Reject
          </button>
        </div>
      </div>
    </article>
  );
}
