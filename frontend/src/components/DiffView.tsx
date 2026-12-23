import clsx from "clsx";
import type { DiffSegment, VersionDiff } from "../api/client";
import { humanise, plural } from "../lib/format";

/**
 * Inline word diff. Insertions and deletions are real <ins> and <del> elements,
 * underlined and struck through, so the change reads without the tint.
 */
function Segments({ segments }: { segments: DiffSegment[] }) {
  return (
    <>
      {segments.map((segment, i) =>
        segment.op === "insert" ? (
          <ins key={i} className="rounded-sm bg-ins decoration-good-ink">
            {segment.text}
          </ins>
        ) : segment.op === "delete" ? (
          <del key={i} className="rounded-sm bg-del text-ink-2">
            {segment.text}
          </del>
        ) : (
          <span key={i}>{segment.text}</span>
        ),
      )}
    </>
  );
}

const changed = (segments: DiffSegment[]) => segments.some((s) => s.op !== "equal");

function show(value: unknown): string {
  if (value === null || value === undefined || value === "") return "none";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "none";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

export function DiffView({ diff }: { diff: VersionDiff }) {
  const touched = diff.sections.filter((s) => s.status !== "unchanged");
  const nothing =
    !touched.length &&
    !changed(diff.title) &&
    !changed(diff.abstract) &&
    !diff.metadata.length &&
    !diff.references_added.length &&
    !diff.references_removed.length;

  if (nothing) {
    return (
      <p className="text-sm text-ink-2">
        Versions {diff.from_version} and {diff.to_version} have the same content.
      </p>
    );
  }
  return (
    <div className="space-y-5 text-sm">
      <p className="text-ink-2">
        Version {diff.from_version} to version {diff.to_version}:{" "}
        <ins className="rounded-sm bg-ins px-1 no-underline">
          {plural(diff.words_added, "word")} added
        </ins>{" "}
        <del className="rounded-sm bg-del px-1 no-underline">
          {plural(diff.words_removed, "word")} removed
        </del>
        {diff.sections.length > touched.length &&
          `, ${plural(diff.sections.length - touched.length, "section")} unchanged`}
      </p>

      {diff.metadata.length > 0 && (
        <table className="w-full text-left">
          <thead className="text-xs text-ink-2">
            <tr className="border-b border-line">
              <th className="py-1.5 pr-4 font-medium">Field</th>
              <th className="py-1.5 pr-4 font-medium">Before</th>
              <th className="py-1.5 font-medium">After</th>
            </tr>
          </thead>
          <tbody>
            {diff.metadata.map((change) => (
              <tr key={change.field} className="border-b border-line align-top">
                <td className="py-1.5 pr-4 font-medium">{humanise(change.field)}</td>
                <td className="py-1.5 pr-4 text-ink-2">{show(change.before)}</td>
                <td className="py-1.5">{show(change.after)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {changed(diff.title) && (
        <Block heading="Title">
          <Segments segments={diff.title} />
        </Block>
      )}
      {changed(diff.abstract) && (
        <Block heading="Abstract">
          <Segments segments={diff.abstract} />
        </Block>
      )}
      {touched.map((section) => (
        <Block key={section.heading} heading={section.heading} status={section.status}>
          <Segments segments={section.segments} />
        </Block>
      ))}

      {(diff.references_added.length > 0 || diff.references_removed.length > 0) && (
        <Block heading="References">
          <ul className="space-y-1 font-sans text-sm">
            {diff.references_added.map((ref) => (
              <li key={`+${ref}`}>
                <ins className="rounded-sm bg-ins">{ref}</ins>
              </li>
            ))}
            {diff.references_removed.map((ref) => (
              <li key={`-${ref}`}>
                <del className="rounded-sm bg-del text-ink-2">{ref}</del>
              </li>
            ))}
          </ul>
        </Block>
      )}
    </div>
  );
}

function Block({
  heading,
  status,
  children,
}: {
  heading: string;
  status?: string;
  children: React.ReactNode;
}) {
  return (
    <section>
      <h4 className="flex items-center gap-2 font-medium">
        {heading}
        {status && status !== "modified" && (
          <span className={clsx("chip", status === "removed" && "line-through")}>
            {humanise(status)}
          </span>
        )}
      </h4>
      <div className="mt-1.5 rounded-lg border border-line bg-surface p-3 font-serif leading-relaxed whitespace-pre-wrap">
        {children}
      </div>
    </section>
  );
}
