import clsx from "clsx";
import { CircleCheck, CirclePause, CircleX, LoaderCircle } from "lucide-react";
import type { PipelineEvent, PipelineStatus } from "../api/client";
import { formatDateTime, formatDuration, humanise } from "../lib/format";

interface Row {
  step: string;
  status: PipelineEvent["status"];
  at: string;
  ms?: number | null;
  detail?: PipelineEvent["detail"];
}

/**
 * The event log has a "started" and then an outcome for every step. Fold each
 * pair into one row; a step that ran twice (a retry) gets two rows.
 */
export function foldEvents(events: PipelineEvent[]): Row[] {
  const rows: Row[] = [];
  const open = new Map<string, number>();
  for (const event of events) {
    const index = open.get(event.step);
    if (event.status === "started" || index === undefined) {
      if (event.status === "started") open.set(event.step, rows.length);
      rows.push({ ...event });
    } else {
      rows[index] = { ...rows[index]!, status: event.status, ms: event.ms, detail: event.detail };
      open.delete(event.step);
    }
  }
  return rows;
}

const ICON = {
  completed: { icon: CircleCheck, tone: "text-good", label: "Completed" },
  failed: { icon: CircleX, tone: "text-critical", label: "Failed" },
  interrupted: { icon: CirclePause, tone: "text-warning", label: "Waiting for a moderator" },
  started: { icon: LoaderCircle, tone: "text-ink-2 animate-spin", label: "Running" },
} as const;

function stepLabel(step: string): string {
  const [name, aspect] = step.split(":");
  return aspect ? `${humanise(name!)} · ${aspect}` : humanise(name!);
}

function describe(value: unknown): string {
  if (value === null || value === undefined) return "none";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (Array.isArray(value)) return value.length ? value.map(describe).join(", ") : "none";
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([k, v]) => `${k} ${describe(v)}`)
      .join(", ");
  }
  return String(value);
}

export function Timeline({ status }: { status: PipelineStatus }) {
  const rows = foldEvents(status.events);
  if (!rows.length) {
    return <p className="text-sm text-ink-2">The pipeline has not started on this version yet.</p>;
  }
  return (
    <ol className="relative space-y-3 before:absolute before:top-2 before:bottom-2 before:left-[7px] before:w-px before:bg-line">
      {rows.map((row, i) => {
        const { icon: Icon, tone, label } = ICON[row.status];
        // Token counts are only worth a line when a model was actually called.
        const detail = Object.entries(row.detail ?? {}).filter(
          ([key, v]) => v !== null && v !== "" && !(key.endsWith("_tokens") && v === 0),
        );
        return (
          <li key={i} className="relative flex gap-3 text-sm">
            <span className="relative z-10 mt-0.5 rounded-full bg-page">
              <Icon className={clsx("size-4", tone)} aria-label={label} />
            </span>
            <div className="min-w-0 flex-1">
              <p className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-medium">{stepLabel(row.step)}</span>
                {row.ms != null && (
                  <span className="text-xs text-ink-2 tabular-nums">{formatDuration(row.ms)}</span>
                )}
                <span className="text-xs text-ink-3">{formatDateTime(row.at)}</span>
              </p>
              {detail.length > 0 && (
                <p className="mt-0.5 text-xs break-words text-ink-2">
                  {detail.map(([key, value]) => `${humanise(key)}: ${describe(value)}`).join(" · ")}
                </p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
