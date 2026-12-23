import "katex/dist/katex.min.css";
import type { ComponentProps } from "react";
import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

type Components = ComponentProps<typeof ReactMarkdown>["components"];

const REMARK = [remarkGfm, remarkMath];
const REHYPE = [rehypeKatex];

const BASE: Components = {
  // Paper text is written by whoever submitted it: links leave the site in a new
  // tab and pass on no referrer or ranking. Raw HTML is never rendered at all.
  a: ({ href, children }) =>
    href?.startsWith("#") ? (
      <a href={href}>{children}</a>
    ) : (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow ugc">
        {children}
      </a>
    ),
  table: ({ children }) => (
    <div className="overflow-x-auto">
      <table>{children}</table>
    </div>
  ),
};

// remark-math reads "$$ x $$" written on one line as inline math. Authors mean a
// displayed formula by it, so a line holding nothing else is put in block form.
const ONE_LINE_DISPLAY_MATH = /^[ \t]*\$\$([^\n$]+)\$\$[ \t]*$/gm;

export function blockMath(text: string): string {
  return text.replace(ONE_LINE_DISPLAY_MATH, (_, formula: string) => `$$\n${formula.trim()}\n$$`);
}

export default function Markdown({
  text,
  className = "prose-paper",
  components,
}: {
  text: string;
  className?: string;
  components?: Components;
}) {
  return (
    <div className={className}>
      <ReactMarkdown
        remarkPlugins={REMARK}
        rehypePlugins={REHYPE}
        components={components ? { ...BASE, ...components } : BASE}
      >
        {blockMath(text)}
      </ReactMarkdown>
    </div>
  );
}
