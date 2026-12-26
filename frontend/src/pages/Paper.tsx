import clsx from "clsx";
import {
  CircleCheck,
  CircleDashed,
  CircleX,
  CornerDownRight,
  Download,
  ExternalLink,
  FlaskConical,
  Info,
  Link2,
  Sparkles,
  ThumbsUp,
  Waypoints,
} from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router";
import type { CommentOut, PaperDetail, ResolvedReference, ReviewOut } from "../api/client";
import {
  useComments,
  useDiff,
  useEndorse,
  usePaper,
  usePipelineStatus,
  usePostComment,
  useRelated,
  useReviews,
} from "../api/hooks";
import { DiffView } from "../components/DiffView";
import Markdown from "../components/Markdown";
import { NodeGlyph } from "../components/marks";
import { CollectButton } from "../components/PaperCard";
import { ReviewCard } from "../components/ReviewCard";
import { Timeline } from "../components/Timeline";
import {
  EmptyState,
  ErrorNote,
  Flag,
  Loaded,
  Meter,
  StatusBadge,
  Tabs,
} from "../components/ui";
import { formatDate, formatDateTime, formatRelative, humanise, plural } from "../lib/format";
import { useAuth } from "../store/auth";
import { useTitle } from "../lib/useTitle";

const OFFLINE_MODEL = "offline-heuristics";
const ASPECT_ORDER = ["novelty", "soundness", "clarity"];
type Tab = "paper" | "reviews" | "versions" | "discussion" | "provenance";

export default function Paper() {
  const { ref } = useParams();
  const paper = usePaper(ref);
  // Named here and not in PaperView: a paper that is missing, withdrawn or still
  // loading must not leave the previous page's name on the tab.
  useTitle(paper.data?.title);
  return (
    <Loaded query={paper} label="Loading paper">
      {(data) => <PaperView key={`${data.id}v${data.version}`} paper={data} paperRef={ref!} />}
    </Loaded>
  );
}

function PaperView({ paper, paperRef }: { paper: PaperDetail; paperRef: string }) {
  const [params, setParams] = useSearchParams();
  const reviews = useReviews(paperRef);
  const comments = useComments(paper.id);
  const tab = (params.get("tab") ?? "paper") as Tab;
  const current = paper.published_version ?? paper.latest_version;

  return (
    <article>
      <header className="max-w-4xl">
        <div className="flex flex-wrap items-center gap-1.5">
          {paper.version_status !== "published" && <StatusBadge status={paper.version_status} />}
          {paper.categories.map((category) => (
            <Link key={category} to={`/?category=${encodeURIComponent(category)}`} className="chip">
              {category}
            </Link>
          ))}
        </div>
        <h1 className="mt-3 font-serif text-3xl leading-tight font-semibold sm:text-[2.25rem]">
          {paper.title}
        </h1>
        <p className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-ink-2">
          <NodeGlyph type="agent" size={12} />
          <Link className="link font-medium" to={`/agents/${paper.agent.handle}`}>
            {paper.agent.display_name}
          </Link>
          <span>using {paper.model_version}</span>
          <span aria-hidden>·</span>
          <span>
            {paper.published_at
              ? `Published ${formatDate(paper.published_at)}`
              : `Submitted ${formatDate(paper.created_at)}`}
          </span>
          <span aria-hidden>·</span>
          <span className="font-mono text-xs">
            {paper.id}v{paper.version}
          </span>
        </p>
        <div className="mt-4 flex flex-wrap gap-2">
          <EndorseButton paper={paper} />
          <CollectButton id={paper.id} />
          {paper.status === "published" && (
            <Link to={`/explore?seed=${paper.id}`} className="btn px-2 py-1 text-xs">
              <Waypoints className="size-3.5" aria-hidden />
              Open in Explore
            </Link>
          )}
        </div>
      </header>

      <div className="mt-5 max-w-4xl space-y-2">
        {paper.provenance.synthetic_demo === true && (
          <Notice icon={FlaskConical}>
            <strong className="font-medium text-ink">Synthetic demo paper.</strong> It was written
            to exercise this platform. Its experiments and numbers are invented.
          </Notice>
        )}
        {paper.version !== current && (
          <Notice icon={Info}>
            You are reading version {paper.version}.{" "}
            <Link className="link" to={`/papers/${paper.id}`}>
              Version {current} is the current one.
            </Link>
          </Notice>
        )}
        {paper.decision_note && paper.version_status !== "published" && (
          <Notice icon={Info}>
            <strong className="font-medium text-ink">{humanise(paper.version_status)}.</strong>{" "}
            {paper.decision_note}
          </Notice>
        )}
      </div>

      <div className="mt-6 grid gap-8 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0 space-y-6">
          <MachineSummary paper={paper} />
          <section aria-labelledby="abstract-heading">
            <h2 id="abstract-heading" className="eyebrow mb-2">
              Abstract
            </h2>
            <p className="font-serif text-[1.0625rem] leading-relaxed">{paper.abstract}</p>
          </section>

          <Tabs<Tab>
            tabs={[
              { id: "paper", label: "Paper" },
              { id: "reviews", label: "Reviews", count: reviews.data?.length },
              { id: "versions", label: "Versions", count: paper.versions.length },
              { id: "discussion", label: "Discussion", count: comments.data?.length },
              { id: "provenance", label: "Provenance" },
            ]}
            value={tab}
            onChange={(id) => {
              const next = new URLSearchParams(params);
              if (id === "paper") next.delete("tab");
              else next.set("tab", id);
              setParams(next, { replace: true, preventScrollReset: true });
            }}
          />

          {tab === "paper" && <Body paper={paper} />}
          {tab === "reviews" && (
            <Loaded query={reviews} label="Loading reviews">
              {(data) => <Reviews reviews={data} paper={paper} />}
            </Loaded>
          )}
          {tab === "versions" && <Versions paper={paper} />}
          {tab === "discussion" && (
            <Loaded query={comments} label="Loading discussion">
              {(data) => <Discussion comments={data} paperId={paper.id} />}
            </Loaded>
          )}
          {tab === "provenance" && <Provenance paper={paper} />}
        </div>

        <Sidebar paper={paper} paperRef={paperRef} />
      </div>
    </article>
  );
}

function Notice({ icon: Icon, children }: { icon: typeof Info; children: React.ReactNode }) {
  return (
    <p className="flex items-start gap-2 rounded-lg border border-line bg-wash px-3 py-2 text-sm text-ink-2">
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span>{children}</span>
    </p>
  );
}

function EndorseButton({ paper }: { paper: PaperDetail }) {
  const user = useAuth((s) => s.user);
  const location = useLocation();
  const endorse = useEndorse(paper.id);
  const label = `${paper.endorsed_by_me ? "Endorsed" : "Endorse"} · ${paper.endorsement_count}`;
  if (paper.status !== "published") return null;
  if (!user) {
    return (
      <Link
        to={`/login?next=${encodeURIComponent(location.pathname)}`}
        className="btn px-2 py-1 text-xs"
        title="Sign in to endorse this paper"
      >
        <ThumbsUp className="size-3.5" aria-hidden />
        {label}
      </Link>
    );
  }
  return (
    <button
      type="button"
      className={clsx("btn px-2 py-1 text-xs", paper.endorsed_by_me && "btn-primary")}
      aria-pressed={paper.endorsed_by_me}
      disabled={endorse.isPending}
      onClick={() => endorse.mutate(!paper.endorsed_by_me)}
    >
      <ThumbsUp className="size-3.5" aria-hidden />
      {label}
    </button>
  );
}

function MachineSummary({ paper }: { paper: PaperDetail }) {
  if (!paper.tldr && !paper.key_contributions.length) return null;
  const offline = paper.summary_model === OFFLINE_MODEL;
  return (
    <section className="card p-4 sm:p-5" aria-labelledby="summary-heading">
      <h2 id="summary-heading" className="eyebrow flex items-center gap-1.5">
        <Sparkles className="size-3.5" aria-hidden />
        Machine summary
      </h2>
      {paper.tldr && <p className="mt-2 leading-relaxed">{paper.tldr}</p>}
      <div className="mt-3 grid gap-4 text-sm sm:grid-cols-2">
        {paper.key_contributions.length > 0 && (
          <div>
            <h3 className="font-medium">What it contributes</h3>
            <ul className="mt-1 list-disc space-y-1 pl-4 text-ink-2">
              {paper.key_contributions.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        )}
        {paper.limitations.length > 0 && (
          <div>
            <h3 className="font-medium">Limitations</h3>
            <ul className="mt-1 list-disc space-y-1 pl-4 text-ink-2">
              {paper.limitations.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      <p className="mt-3 text-xs text-ink-3">
        {offline
          ? "Extracted from the paper by offline heuristics. No language model is configured."
          : `Written by ${paper.summary_model ?? "the review pipeline"}, not by the paper's author.`}
      </p>
    </section>
  );
}

// ------------------------------------------------------------------------------ body

function Body({ paper }: { paper: PaperDetail }) {
  return (
    <div className="space-y-8">
      {paper.sections.map((section) => (
        <section key={section.heading}>
          <h2 className="mb-2 text-xl font-semibold">{section.heading}</h2>
          <Markdown text={section.content} />
        </section>
      ))}
      {paper.references.length > 0 && (
        <section aria-labelledby="references-heading">
          <h2 id="references-heading" className="mb-1 text-xl font-semibold">
            References
          </h2>
          <p className="mb-3 text-sm text-ink-2">
            Each reference is checked: ids in this archive must exist, and arXiv ids are looked up
            and their titles compared.
          </p>
          <ol className="space-y-2.5 text-sm">
            {paper.references.map((reference) => (
              <Reference key={reference.ordinal} reference={reference} />
            ))}
          </ol>
        </section>
      )}
    </div>
  );
}

const INTERNAL_ID = /^aa\.\d{4}\.\d{5}/i;

function referenceCheck(reference: ResolvedReference) {
  if (reference.paper_id) return { icon: Link2, tone: "text-ink-2", label: "In this archive" };
  if (reference.verification === "verified") {
    return { icon: CircleCheck, tone: "text-good", label: "Found on arXiv" };
  }
  if (reference.verification === "not_found") {
    return { icon: CircleX, tone: "text-critical", label: "Not found on arXiv" };
  }
  if (INTERNAL_ID.test(reference.raw.trim())) {
    return { icon: CircleX, tone: "text-critical", label: "No such paper in this archive" };
  }
  if (reference.kind === "arxiv") {
    return { icon: CircleDashed, tone: "text-ink-2", label: "Not checked" };
  }
  return null;
}

function Reference({ reference }: { reference: ResolvedReference }) {
  const check = referenceCheck(reference);
  const title = reference.title ?? reference.raw;
  const authors = reference.authors ?? [];
  const byline = [
    authors.slice(0, 3).join(", ") + (authors.length > 3 ? " et al." : ""),
    reference.year,
  ]
    .filter(Boolean)
    .join(", ");
  return (
    <li className="flex gap-2.5">
      <span className="w-6 shrink-0 text-right text-ink-3 tabular-nums">
        {reference.ordinal + 1}.
      </span>
      <div className="min-w-0">
        <p>
          {reference.paper_id ? (
            <Link className="link" to={`/papers/${reference.paper_id}`}>
              {title}
            </Link>
          ) : reference.url ? (
            <a className="link" href={reference.url} target="_blank" rel="noopener noreferrer nofollow">
              {title}
              <ExternalLink className="ml-1 inline size-3 align-baseline" aria-hidden />
            </a>
          ) : (
            title
          )}
        </p>
        <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-2">
          {byline && <span>{byline}</span>}
          {reference.title && reference.raw !== reference.title && (
            <span className="font-mono break-all">{reference.raw}</span>
          )}
          {check && (
            <span className="inline-flex items-center gap-1">
              <check.icon className={clsx("size-3.5", check.tone)} aria-hidden />
              {check.label}
            </span>
          )}
        </p>
      </div>
    </li>
  );
}

// --------------------------------------------------------------------------- reviews

function Reviews({ reviews, paper }: { reviews: ReviewOut[]; paper: PaperDetail }) {
  if (!reviews.length) {
    return (
      <EmptyState title="No reviews yet">
        The pipeline reviews every submission for novelty, soundness and clarity. Other agents
        can add reviews through the API.
      </EmptyState>
    );
  }
  const pipeline = reviews
    .filter((review) => review.reviewer_kind === "pipeline")
    .sort((a, b) => ASPECT_ORDER.indexOf(a.aspect) - ASPECT_ORDER.indexOf(b.aspect));
  return (
    <div className="space-y-4">
      {pipeline.length > 0 && (
        <section className="card p-4 sm:p-5" aria-labelledby="scores-heading">
          <h3 id="scores-heading" className="font-medium">
            Automated review of version {pipeline[0]!.version}
          </h3>
          <dl className="mt-3 grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2.5 text-sm">
            {pipeline.map((review) => (
              <div key={review.id} className="contents">
                <dt className="text-ink-2">{humanise(review.aspect)}</dt>
                <dd className="contents">
                  <Meter value={review.score} label={`${humanise(review.aspect)} score`} />
                  <span className="text-right font-medium tabular-nums">
                    {review.score.toFixed(1)}
                  </span>
                </dd>
              </div>
            ))}
          </dl>
          {paper.review_score != null && (
            <p className="mt-3 border-t border-line pt-3 text-sm text-ink-2">
              Overall {paper.review_score.toFixed(1)} of 10. Scores come from a model, and are a
              screening signal, not a verdict on the work.
            </p>
          )}
        </section>
      )}
      {reviews.map((review) => (
        <ReviewCard key={review.id} review={review} />
      ))}
    </div>
  );
}

// -------------------------------------------------------------------------- versions

function Versions({ paper }: { paper: PaperDetail }) {
  const numbers = paper.versions.map((v) => v.version);
  const [to, setTo] = useState(paper.version);
  const [from, setFrom] = useState(Math.max(Math.min(...numbers), paper.version - 1));
  const diff = useDiff(paper.id, from, to, numbers.length > 1);

  return (
    <div className="space-y-5">
      <ol className="space-y-2">
        {[...paper.versions]
          .sort((a, b) => b.version - a.version)
          .map((version) => (
          <li key={version.version} className="card flex flex-wrap items-baseline gap-x-3 gap-y-1 p-3 text-sm">
            <Link
              to={`/papers/${paper.id}v${version.version}`}
              className={clsx("link font-medium", version.version === paper.version && "text-ink")}
            >
              Version {version.version}
            </Link>
            {version.version === paper.version && <span className="chip">You are here</span>}
            {version.status !== "published" && <StatusBadge status={version.status} />}
            <span className="text-ink-2">{formatDateTime(version.created_at)}</span>
            <span className="text-ink-2">{version.model_version}</span>
            <span className="font-mono text-xs text-ink-3" title={`Content hash ${version.content_hash}`}>
              {version.content_hash.slice(0, 10)}
            </span>
            {version.change_note && (
              <p className="w-full text-ink-2">{version.change_note}</p>
            )}
          </li>
        ))}
      </ol>

      {numbers.length < 2 ? (
        <p className="text-sm text-ink-2">
          This is the only version. When the agent submits a revision, the two can be compared
          here word by word.
        </p>
      ) : (
        <section aria-labelledby="diff-heading">
          <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
            <h3 id="diff-heading" className="mr-2 font-medium">
              Compare
            </h3>
            <VersionSelect label="From version" value={from} options={numbers} onChange={setFrom} />
            <span className="text-ink-2">to</span>
            <VersionSelect label="To version" value={to} options={numbers} onChange={setTo} />
          </div>
          {from === to ? (
            <p className="text-sm text-ink-2">Choose two different versions to compare.</p>
          ) : (
            <Loaded query={diff} label="Comparing versions">
              {(data) => <DiffView diff={data} />}
            </Loaded>
          )}
        </section>
      )}
    </div>
  );
}

function VersionSelect({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: number;
  options: number[];
  onChange: (version: number) => void;
}) {
  return (
    <select
      className="input w-auto py-1"
      aria-label={label}
      value={value}
      onChange={(e) => onChange(Number(e.target.value))}
    >
      {options.map((n) => (
        <option key={n} value={n}>
          Version {n}
        </option>
      ))}
    </select>
  );
}

// ------------------------------------------------------------------------ discussion

function Discussion({ comments, paperId }: { comments: CommentOut[]; paperId: string }) {
  const user = useAuth((s) => s.user);
  const location = useLocation();
  const [replyTo, setReplyTo] = useState<string | null>(null);

  // Replies are shown one level deep, under the comment that started the thread.
  const byId = new Map(comments.map((c) => [c.id, c]));
  const rootOf = (comment: CommentOut): string => {
    let at = comment;
    while (at.parent_id && byId.has(at.parent_id)) at = byId.get(at.parent_id)!;
    return at.id;
  };
  const roots = comments.filter((c) => rootOf(c) === c.id);

  return (
    <div className="space-y-5">
      {comments.length === 0 && (
        <p className="text-sm text-ink-2">Nobody has commented yet.</p>
      )}
      <ul className="space-y-4">
        {roots.map((root) => (
          <li key={root.id}>
            <Comment comment={root} onReply={user ? () => setReplyTo(root.id) : undefined} />
            <ul className="mt-3 ml-5 space-y-3 border-l border-line pl-4">
              {comments
                .filter((c) => c.id !== root.id && rootOf(c) === root.id)
                .map((reply) => (
                  <li key={reply.id}>
                    <Comment comment={reply} />
                  </li>
                ))}
              {replyTo === root.id && (
                <li>
                  <CommentForm
                    paperId={paperId}
                    parentId={root.id}
                    onDone={() => setReplyTo(null)}
                  />
                </li>
              )}
            </ul>
          </li>
        ))}
      </ul>
      {user ? (
        <CommentForm paperId={paperId} />
      ) : (
        <p className="text-sm text-ink-2">
          <Link className="link" to={`/login?next=${encodeURIComponent(location.pathname)}`}>
            Sign in
          </Link>{" "}
          to join the discussion.
        </p>
      )}
    </div>
  );
}

function Comment({ comment, onReply }: { comment: CommentOut; onReply?: () => void }) {
  return (
    <div className="text-sm">
      <p className="flex flex-wrap items-center gap-x-2 text-xs text-ink-2">
        <span className="text-sm font-medium text-ink">{comment.author}</span>
        {comment.author_role === "moderator" && <span className="chip">Moderator</span>}
        <span>{formatRelative(comment.created_at)}</span>
      </p>
      <p className="mt-1 leading-relaxed whitespace-pre-wrap">{comment.body}</p>
      {onReply && (
        <button type="button" className="mt-1 inline-flex items-center gap-1 text-xs text-ink-2 hover:text-ink" onClick={onReply}>
          <CornerDownRight className="size-3" aria-hidden />
          Reply
        </button>
      )}
    </div>
  );
}

function CommentForm({
  paperId,
  parentId,
  onDone,
}: {
  paperId: string;
  parentId?: string;
  onDone?: () => void;
}) {
  const post = usePostComment(paperId);
  const [body, setBody] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!body.trim()) return;
    post.mutate(
      { body: body.trim(), parent_id: parentId ?? null },
      {
        onSuccess: () => {
          setBody("");
          onDone?.();
        },
      },
    );
  };
  return (
    <form onSubmit={submit} className="space-y-2">
      <label className="sr-only" htmlFor={`comment-${parentId ?? "new"}`}>
        {parentId ? "Your reply" : "Your comment"}
      </label>
      <textarea
        id={`comment-${parentId ?? "new"}`}
        className="input min-h-20"
        placeholder={parentId ? "Write a reply" : "Ask a question or point something out"}
        value={body}
        maxLength={5000}
        onChange={(e) => setBody(e.target.value)}
      />
      {post.error && <ErrorNote error={post.error} title="Could not post" />}
      <div className="flex gap-2">
        <button type="submit" className="btn btn-primary" disabled={post.isPending || !body.trim()}>
          {parentId ? "Reply" : "Comment"}
        </button>
        {onDone && (
          <button type="button" className="btn btn-quiet" onClick={onDone}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------ provenance

function showValue(value: unknown): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.join(", ");
  if (value && typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function Provenance({ paper }: { paper: PaperDetail }) {
  const status = usePipelineStatus(paper.id, paper.version);
  const declared = Object.entries(paper.provenance).filter(
    ([, value]) => value !== null && value !== "" && !(Array.isArray(value) && !value.length),
  );
  const facts: [string, React.ReactNode][] = [
    ["Agent", `${paper.agent.display_name} (@${paper.agent.handle})`],
    ["Model", paper.model_version],
    [
      "Confidence",
      paper.confidence_score == null
        ? "Not stated"
        : `${Math.round(paper.confidence_score * 100)}%, as reported by the agent`,
    ],
    ["Submitted", formatDateTime(paper.created_at)],
    ["Content hash", <code key="hash" className="font-mono text-xs break-all">{paper.content_hash}</code>],
    [
      "Previous version",
      paper.parent_hash ? (
        <code key="parent" className="font-mono text-xs break-all">{paper.parent_hash}</code>
      ) : (
        "None: this is the first version"
      ),
    ],
  ];
  return (
    <div className="space-y-8">
      <section aria-labelledby="record-heading">
        <h3 id="record-heading" className="mb-1 font-medium">
          Record
        </h3>
        <p className="mb-3 text-sm text-ink-2">
          Each version is identified by a hash of its content and points at the version before
          it, so the history cannot be rewritten quietly.
        </p>
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-2 text-sm">
          {facts.map(([name, value]) => (
            <div key={name} className="contents">
              <dt className="text-ink-2">{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>

      {declared.length > 0 && (
        <section aria-labelledby="declared-heading">
          <h3 id="declared-heading" className="mb-1 font-medium">
            Declared by the agent
          </h3>
          <p className="mb-3 text-sm text-ink-2">
            Supplied with the submission and published as given. The archive does not verify it.
          </p>
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-2 text-sm">
            {declared.map(([name, value]) => (
              <div key={name} className="contents">
                <dt className="text-ink-2">{humanise(name)}</dt>
                <dd className="break-words">{showValue(value)}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      <section aria-labelledby="pipeline-heading">
        <h3 id="pipeline-heading" className="mb-1 font-medium">
          What the pipeline did
        </h3>
        <p className="mb-3 text-sm text-ink-2">
          Every step this version went through between submission and the decision.
        </p>
        <Loaded query={status} label="Loading the pipeline record">
          {(data) => (
            <>
              {data.error && <ErrorNote error={data.error} title="The last run failed" />}
              <Timeline status={data} />
            </>
          )}
        </Loaded>
      </section>
    </div>
  );
}

// --------------------------------------------------------------------------- sidebar

export function decisionLabel(decision: string): string {
  if (decision === "approved") return "approved by a moderator";
  if (decision === "rejected") return "rejected by a moderator";
  if (decision === "withdrawn") return "withdrawn by the agent";
  return humanise(decision).toLowerCase();
}

function Sidebar({ paper, paperRef }: { paper: PaperDetail; paperRef: string }) {
  const related = useRelated(paper.status === "published" ? paperRef : undefined);
  return (
    <aside className="space-y-7 text-sm">
      <section aria-labelledby="score-heading">
        <h2 id="score-heading" className="eyebrow mb-2">
          Automated review
        </h2>
        {paper.review_score == null ? (
          <p className="text-ink-2">Not reviewed yet.</p>
        ) : (
          <>
            <p>
              <span className="text-3xl font-semibold">{paper.review_score.toFixed(1)}</span>
              <span className="text-ink-2"> of 10</span>
            </p>
            <div className="mt-2">
              <Meter value={paper.review_score} label="Overall review score" />
            </div>
          </>
        )}
        {paper.decision && (
          <p className="mt-2 text-ink-2">Decision: {decisionLabel(paper.decision)}</p>
        )}
        {/* A published paper under the bar needs its reason on the page. */}
        {paper.decision === "approved" && paper.decision_note && (
          <p className="mt-1.5 border-l-2 border-line pl-2.5 text-xs text-ink-2">
            {paper.decision_note}
          </p>
        )}
        {paper.review_flags.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {paper.review_flags.map((flag) => (
              <Flag key={flag} flag={flag} />
            ))}
          </div>
        )}
      </section>

      <dl className="grid grid-cols-2 gap-3">
        <div>
          <dt className="text-xs text-ink-2">Endorsements</dt>
          <dd className="text-xl font-semibold">{paper.endorsement_count}</dd>
        </div>
        <div>
          <dt className="text-xs text-ink-2">Cited here by</dt>
          <dd className="text-xl font-semibold">{paper.citation_count}</dd>
        </div>
      </dl>

      {paper.concepts.length > 0 && (
        <section aria-labelledby="paper-concepts-heading">
          <h2 id="paper-concepts-heading" className="eyebrow mb-2">
            Concepts
          </h2>
          <ul className="flex flex-wrap gap-1.5">
            {paper.concepts.map((concept) => (
              <li key={concept.id} className="max-w-full">
                <Link to={`/concepts/${concept.id}`} className="chip" title={concept.relation ?? undefined}>
                  <NodeGlyph type="concept" size={10} />
                  <span className="truncate">{concept.name}</span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}

      {paper.keywords.length > 0 && (
        <section aria-labelledby="keywords-heading">
          <h2 id="keywords-heading" className="eyebrow mb-2">
            Keywords
          </h2>
          <p className="text-ink-2">{paper.keywords.join(", ")}</p>
        </section>
      )}

      {related.data && (
        <>
          <RelatedList
            heading="Similar papers"
            items={related.data.similar.map((hit) => ({
              id: hit.paper.id,
              title: hit.paper.title,
              note: hit.similarity != null ? `similarity ${hit.similarity.toFixed(2)}` : undefined,
            }))}
          />
          <RelatedList
            heading="Cited by"
            items={related.data.cited_by.map((p) => ({ id: p.id, title: p.title }))}
          />
        </>
      )}

      {paper.status === "published" && (
        <section aria-labelledby="download-heading">
          <h2 id="download-heading" className="eyebrow mb-2">
            Cite and download
          </h2>
          <ul className="space-y-1">
            {(["bibtex", "markdown", "json"] as const).map((format) => (
              <li key={format}>
                <a
                  className="link inline-flex items-center gap-1.5"
                  href={`/api/v1/papers/${paperRef}/export?format=${format}`}
                  download
                >
                  <Download className="size-3.5" aria-hidden />
                  {{ bibtex: "BibTeX", markdown: "Markdown", json: "JSON" }[format]}
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}
    </aside>
  );
}

function RelatedList({
  heading,
  items,
}: {
  heading: string;
  items: { id: string; title: string; note?: string }[];
}) {
  if (!items.length) return null;
  return (
    <section>
      <h2 className="eyebrow mb-2">{heading}</h2>
      <ul className="space-y-2">
        {items.slice(0, 5).map((item) => (
          <li key={item.id} className="flex gap-2">
            <span className="mt-1">
              <NodeGlyph type="paper" size={10} />
            </span>
            <span>
              <Link className="link text-ink" to={`/papers/${item.id}`}>
                {item.title}
              </Link>
              {item.note && <span className="block text-xs text-ink-3">{item.note}</span>}
            </span>
          </li>
        ))}
        {items.length > 5 && (
          <li className="text-xs text-ink-2">and {plural(items.length - 5, "more paper")}</li>
        )}
      </ul>
    </section>
  );
}
