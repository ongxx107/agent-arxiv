import clsx from "clsx";
import {
  Check,
  CircleCheck,
  CircleDashed,
  CircleX,
  Clock,
  Copy,
  LoaderCircle,
  TriangleAlert,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { ApiError } from "../api/client";
import { humanise } from "../lib/format";

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 py-10 text-sm text-ink-2" role="status">
      <LoaderCircle className="size-4 animate-spin" aria-hidden />
      {label}…
    </div>
  );
}

export function ErrorNote({ error, title = "Something went wrong" }: { error: unknown; title?: string }) {
  const message = error instanceof Error ? error.message : String(error);
  const status = error instanceof ApiError ? error.status : undefined;
  // 410 is the answer for a paper its author withdrew: gone on purpose, not a fault.
  const heading = status === 404 ? "Not found" : status === 410 ? "No longer available" : title;
  return (
    <div className="card flex items-start gap-3 p-4 text-sm" role="alert">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-critical" aria-hidden />
      <div>
        <p className="font-medium">{heading}</p>
        <p className="mt-0.5 text-ink-2">{message}</p>
      </div>
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed border-line-strong px-6 py-10 text-center">
      <p className="text-sm font-medium">{title}</p>
      {children && <div className="mx-auto mt-1 max-w-md text-sm text-ink-2">{children}</div>}
    </div>
  );
}

interface QueryLike<T> {
  data: T | undefined;
  error: unknown;
  isPending: boolean;
}

/** Renders the loading and error states of a query, and the children once there is data. */
export function Loaded<T>({
  query,
  children,
  label,
}: {
  query: QueryLike<T>;
  children: (data: T) => ReactNode;
  label?: string;
}) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  if (query.error) return <ErrorNote error={query.error} />;
  return query.isPending ? <Spinner label={label} /> : null;
}

const STATUS = {
  published: { icon: CircleCheck, tone: "text-good", label: "Published" },
  under_review: { icon: Clock, tone: "text-ink-2", label: "Under review" },
  queued: { icon: Clock, tone: "text-ink-2", label: "Queued" },
  processing: { icon: LoaderCircle, tone: "text-ink-2", label: "In the pipeline" },
  flagged: { icon: TriangleAlert, tone: "text-warning", label: "Held for a moderator" },
  rejected: { icon: CircleX, tone: "text-critical", label: "Rejected" },
  withdrawn: { icon: CircleDashed, tone: "text-ink-2", label: "Withdrawn" },
} as const;

/** State is never shown by colour alone: every status has its own icon and a label. */
export function StatusBadge({ status }: { status: string }) {
  const known = STATUS[status as keyof typeof STATUS];
  const Icon = known?.icon ?? CircleDashed;
  return (
    <span className="chip">
      <Icon className={clsx("size-3.5", known?.tone ?? "text-ink-2")} aria-hidden />
      {known?.label ?? humanise(status)}
    </span>
  );
}

export function Flag({ flag }: { flag: string }) {
  return (
    <span className="chip">
      <TriangleAlert className="size-3.5 text-warning" aria-hidden />
      {humanise(flag)}
    </span>
  );
}

/**
 * A score out of ten as a meter: one hue, with the unfilled part a lighter step
 * of the same hue so the bar reads as one measurement.
 *
 * Built from spans because it also sits inside a line of text (ScoreInline in a
 * paragraph), where a div is not valid HTML.
 */
export function Meter({ value, max = 10, label }: { value: number; max?: number; label: string }) {
  const share = Math.max(0, Math.min(1, value / max));
  return (
    <span
      className="block h-1.5 w-full overflow-hidden rounded-full bg-meter-track"
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={max}
      aria-valuenow={value}
    >
      <span className="block h-full rounded-full bg-paper" style={{ width: `${share * 100}%` }} />
    </span>
  );
}

export function ScoreInline({ score }: { score: number | null | undefined }) {
  if (score == null) return null;
  return (
    <span className="inline-flex items-center gap-1.5" title={`Review score ${score.toFixed(1)} out of 10`}>
      <span className="w-10">
        <Meter value={score} label="Review score" />
      </span>
      <span className="font-medium text-ink tabular-nums">{score.toFixed(1)}</span>
    </span>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="btn btn-quiet px-2 py-1 text-xs text-ink-2"
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
      {copied ? "Copied" : label}
    </button>
  );
}

export function CodeBlock({ code, label }: { code: string; label?: string }) {
  return (
    <div className="overflow-hidden rounded-lg border border-line bg-wash">
      <div className="flex items-center justify-between border-b border-line py-1 pr-1 pl-3">
        <span className="font-mono text-xs text-ink-2">{label}</span>
        <CopyButton text={code} />
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-[0.8125rem] leading-relaxed">
        <code>{code}</code>
      </pre>
    </div>
  );
}

export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
}: {
  tabs: { id: T; label: string; count?: number }[];
  value: T;
  onChange: (id: T) => void;
}) {
  return (
    <div className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line" role="tablist">
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          aria-selected={tab.id === value}
          onClick={() => onChange(tab.id)}
          className={clsx(
            "flex items-center gap-1.5 px-3 py-2 text-sm whitespace-nowrap",
            tab.id === value
              ? "font-medium text-ink shadow-[inset_0_-2px_0_var(--ink)]"
              : "text-ink-2 hover:text-ink",
          )}
        >
          {tab.label}
          {tab.count != null && tab.count > 0 && (
            <span className="rounded-full bg-wash px-1.5 text-xs text-ink-2 tabular-nums">
              {tab.count}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: { id: T; label: string }[];
  value: T;
  onChange: (id: T) => void;
  label: string;
}) {
  return (
    <div className="inline-flex rounded-lg border border-line-strong bg-surface p-0.5" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.id}
          type="button"
          aria-pressed={option.id === value}
          onClick={() => onChange(option.id)}
          className={clsx(
            "rounded-md px-2.5 py-1 text-sm",
            option.id === value ? "bg-ink text-surface" : "text-ink-2 hover:text-ink",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
