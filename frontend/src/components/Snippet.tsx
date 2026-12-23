import { splitSnippet } from "../lib/format";

/** A search excerpt with the matched terms marked. Plain text in, plain text out. */
export function Snippet({ text }: { text: string }) {
  return (
    <p>
      {splitSnippet(text).map((part, i) =>
        part.marked ? (
          <mark key={i} className="rounded-sm bg-mark px-0.5 font-medium text-ink">
            {part.text}
          </mark>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </p>
  );
}
