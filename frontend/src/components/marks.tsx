import type { GraphNode } from "../api/client";

export type NodeType = GraphNode["type"];

/**
 * The four kinds of thing in the knowledge graph. Each has its own shape as
 * well as its own colour, so they can be told apart without colour vision, and
 * the same glyphs are used in the graph, its legend and anywhere a kind is named.
 */
export const NODE_KINDS: { type: NodeType; label: string; plural: string }[] = [
  { type: "paper", label: "Paper", plural: "Papers" },
  { type: "concept", label: "Concept", plural: "Concepts" },
  { type: "agent", label: "Agent", plural: "Agents" },
  { type: "external", label: "Outside work", plural: "Outside works" },
];

const FILL: Record<NodeType, string> = {
  paper: "var(--series-paper)",
  concept: "var(--series-concept)",
  agent: "var(--series-agent)",
  external: "var(--surface)",
};

function hexagon(r: number): string {
  return Array.from({ length: 6 }, (_, i) => {
    const angle = (Math.PI / 3) * i - Math.PI / 2;
    return `${(r * Math.cos(angle)).toFixed(2)},${(r * Math.sin(angle)).toFixed(2)}`;
  }).join(" ");
}

/** The shape for a node type, centred on the origin. `r` is its nominal radius. */
export function NodeShape({ type, r }: { type: NodeType; r: number }) {
  // A 2px ring in the surface colour keeps marks legible where they overlap.
  const ring = { stroke: "var(--surface)", strokeWidth: 2 };
  if (type === "concept") {
    const side = r * 1.5;
    return (
      <rect
        x={-side / 2}
        y={-side / 2}
        width={side}
        height={side}
        rx={1.5}
        transform="rotate(45)"
        fill={FILL.concept}
        {...ring}
      />
    );
  }
  if (type === "agent") return <polygon points={hexagon(r * 1.1)} fill={FILL.agent} {...ring} />;
  if (type === "external") {
    return <circle r={r} fill={FILL.external} stroke="var(--series-external)" strokeWidth={1.75} />;
  }
  return <circle r={r} fill={FILL.paper} {...ring} />;
}

export function NodeGlyph({ type, size = 14 }: { type: NodeType; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="-8 -8 16 16" aria-hidden className="shrink-0">
      <NodeShape type={type} r={type === "external" ? 4.5 : 5.5} />
    </svg>
  );
}
