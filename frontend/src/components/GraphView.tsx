import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";
import { select } from "d3-selection";
import { zoom as createZoom, type ZoomBehavior, zoomIdentity } from "d3-zoom";
import { Maximize, Minus, Plus } from "lucide-react";
import { type PointerEvent, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { GraphEdge, GraphNode, PaperSummary } from "../api/client";
import { formatDate, plural, truncate } from "../lib/format";
import { NODE_KINDS, NodeGlyph, NodeShape } from "./marks";

interface SimNode extends SimulationNodeDatum {
  id: string;
  r: number;
}
interface SimLink extends SimulationLinkDatum<SimNode> {
  type: GraphEdge["type"];
}
interface Point {
  x: number;
  y: number;
}

/** Papers grow a little with the citations they have received; seeds are larger. */
export function nodeRadius(node: GraphNode): number {
  if (node.type === "paper") {
    const cited = Number((node.data as Partial<PaperSummary> | undefined)?.citation_count ?? 0);
    return (node.seed ? 9 : 6.5) + Math.min(4, Math.sqrt(cited));
  }
  if (node.type === "agent") return 6.5;
  if (node.type === "concept") return 5.5;
  return 4.5;
}

const DISTANCE: Record<GraphEdge["type"], number> = {
  cites: 110,
  similar: 135,
  mentions: 78,
  authored: 80,
  related: 90,
};
const STRENGTH: Record<GraphEdge["type"], number> = {
  cites: 0.5,
  similar: 0.12,
  mentions: 0.4,
  authored: 0.25,
  related: 0.1,
};

/** How each relationship is drawn. Edges are neutral: line style carries the kind. */
export const EDGE_STYLES: Record<
  GraphEdge["type"],
  { label: string; width: number; dash?: string; arrow?: boolean }
> = {
  cites: { label: "cites", width: 1.4, arrow: true },
  similar: { label: "similar to", width: 1.4, dash: "5 4" },
  mentions: { label: "mentions", width: 1 },
  authored: { label: "written by", width: 1.6, dash: "0.5 4" },
  related: { label: "related concepts", width: 1, dash: "2 3" },
};

export function describeNode(node: GraphNode, degree: number): string[] {
  const data = node.data ?? {};
  if (node.type === "paper") {
    const paper = data as Partial<PaperSummary>;
    return [
      [paper.agent?.display_name, formatDate(paper.published_at)].filter(Boolean).join(" · "),
      [
        paper.review_score != null && `Review score ${paper.review_score.toFixed(1)} of 10`,
        paper.citation_count != null && plural(paper.citation_count, "citation"),
      ]
        .filter(Boolean)
        .join(" · "),
    ].filter(Boolean);
  }
  if (node.type === "concept") {
    return [
      [
        data.kind && data.kind !== "concept" && String(data.kind),
        `mentioned by ${plural(degree, "paper")} shown`,
      ]
        .filter(Boolean)
        .join(" · "),
    ];
  }
  if (node.type === "agent") return [`wrote ${plural(degree, "paper")} shown`];
  return [
    [data.key && String(data.key), data.year && String(data.year)].filter(Boolean).join(" · "),
    `cited by ${plural(degree, "paper")} shown`,
  ].filter(Boolean);
}

interface Props {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}

export function GraphView({ nodes, edges, selectedId, onSelect }: Props) {
  const markerId = useId();
  const svgRef = useRef<SVGSVGElement>(null);
  const simulation = useRef<Simulation<SimNode, SimLink> | null>(null);
  const bodies = useRef(new Map<string, SimNode>());
  const zoomer = useRef<ZoomBehavior<SVGSVGElement, unknown> | null>(null);
  // Once the reader has panned, zoomed or dragged, the view is theirs: no more auto-fit.
  const steered = useRef(false);
  const dragging = useRef<{ id: string; x: number; y: number; moved: boolean } | null>(null);

  const [size, setSize] = useState({ width: 0, height: 0 });
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const [points, setPoints] = useState<Record<string, Point>>({});
  const [hovered, setHovered] = useState<string | null>(null);
  const [moving, setMoving] = useState(false);

  const fit = useCallback(() => {
    const svg = svgRef.current;
    const all = [...bodies.current.values()];
    if (!svg || !zoomer.current || !all.length) return;
    const { width, height } = svg.getBoundingClientRect();
    if (!width || !height) return;
    const xs = all.map((n) => n.x ?? 0);
    const ys = all.map((n) => n.y ?? 0);
    const [minX, maxX] = [Math.min(...xs), Math.max(...xs)];
    const [minY, maxY] = [Math.min(...ys), Math.max(...ys)];
    // Labels hang off the outer side of their marks, so leave room for them.
    const pad = { x: Math.min(190, width * 0.24), y: 44 };
    const k = Math.max(
      0.3,
      Math.min(
        1.6,
        (width - pad.x * 2) / Math.max(maxX - minX, 1),
        (height - pad.y * 2) / Math.max(maxY - minY, 1),
      ),
    );
    const transform = zoomIdentity
      .translate(width / 2 - (k * (minX + maxX)) / 2, height / 2 - (k * (minY + maxY)) / 2)
      .scale(k);
    select(svg).call(zoomer.current.transform, transform);
  }, []);

  // Pan and zoom. Nodes are excluded so that dragging one moves it, not the canvas.
  useEffect(() => {
    const svg = select(svgRef.current!);
    const behaviour = createZoom<SVGSVGElement, unknown>()
      .scaleExtent([0.3, 4])
      .filter((event: MouseEvent) => {
        const onNode = (event.target as Element).closest?.("[data-node]");
        return (event.type === "wheel" || !onNode) && !event.button;
      })
      .on("zoom", (event) => {
        if (event.sourceEvent) steered.current = true;
        setView({ x: event.transform.x, y: event.transform.y, k: event.transform.k });
      });
    svg.call(behaviour).on("dblclick.zoom", null);
    zoomer.current = behaviour;
    return () => {
      svg.on(".zoom", null);
    };
  }, []);

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry!.contentRect;
      setSize({ width, height });
      if (!steered.current) fit();
    });
    observer.observe(svgRef.current!);
    return () => observer.disconnect();
  }, [fit]);

  // The force layout. Nodes that were already on screen keep their place when the
  // data changes, and new ones start next to something they are connected to.
  useEffect(() => {
    const previous = bodies.current;
    const linked = new Map<string, string[]>();
    for (const edge of edges) {
      linked.set(edge.source, [...(linked.get(edge.source) ?? []), edge.target]);
      linked.set(edge.target, [...(linked.get(edge.target) ?? []), edge.source]);
    }
    const next = new Map<string, SimNode>();
    for (const node of nodes) {
      const known = previous.get(node.id);
      if (known) {
        known.r = nodeRadius(node);
        next.set(node.id, known);
        continue;
      }
      const anchor = (linked.get(node.id) ?? []).map((id) => previous.get(id)).find(Boolean);
      const angle = Math.random() * 2 * Math.PI;
      const reach = anchor ? 40 : 60 + Math.random() * 140;
      next.set(node.id, {
        id: node.id,
        r: nodeRadius(node),
        x: (anchor?.x ?? 0) + Math.cos(angle) * reach,
        y: (anchor?.y ?? 0) + Math.sin(angle) * reach,
      });
    }
    bodies.current = next;

    const links: SimLink[] = edges
      .filter((edge) => next.has(edge.source) && next.has(edge.target))
      .map((edge) => ({ source: edge.source, target: edge.target, type: edge.type }));

    const layout = forceSimulation<SimNode, SimLink>([...next.values()])
      .force(
        "link",
        forceLink<SimNode, SimLink>(links)
          .id((node) => node.id)
          .distance((link) => DISTANCE[link.type])
          .strength((link) => STRENGTH[link.type]),
      )
      .force("charge", forceManyBody<SimNode>().strength(-420).distanceMax(520))
      .force(
        "collide",
        forceCollide<SimNode>().radius((node) => node.r + 16),
      )
      // The canvas is wider than it is tall, so separate clusters settle side by side.
      .force("x", forceX<SimNode>(0).strength(0.03))
      .force("y", forceY<SimNode>(0).strength(0.085))
      .stop();

    // Readers who asked for less motion get the settled layout with no animation.
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const fresh = previous.size === 0;
    if (still) layout.tick(300);
    else if (fresh) layout.tick(140);

    layout
      .on("tick", () => {
        setPoints(
          Object.fromEntries([...next.values()].map((n) => [n.id, { x: n.x ?? 0, y: n.y ?? 0 }])),
        );
      })
      .on("end", () => {
        if (!steered.current) fit();
      });
    if (!steered.current) fit();
    layout.alpha(still ? 0.002 : fresh ? 0.25 : 0.6).restart();
    simulation.current = layout;
    return () => {
      layout.stop();
    };
  }, [nodes, edges, fit]);

  const startDrag = (event: PointerEvent<SVGGElement>, id: string) => {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    dragging.current = { id, x: event.clientX, y: event.clientY, moved: false };
  };
  const moveDrag = (event: PointerEvent<SVGGElement>) => {
    const drag = dragging.current;
    const body = drag && bodies.current.get(drag.id);
    if (!drag || !body) return;
    // A press that barely moves is a click, not a drag.
    if (!drag.moved && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 4) return;
    if (!drag.moved) setMoving(true);
    drag.moved = true;
    steered.current = true;
    const box = svgRef.current!.getBoundingClientRect();
    body.fx = (event.clientX - box.left - view.x) / view.k;
    body.fy = (event.clientY - box.top - view.y) / view.k;
    simulation.current?.alphaTarget(0.25).restart();
  };
  const endDrag = (event: PointerEvent<SVGGElement>) => {
    const drag = dragging.current;
    dragging.current = null;
    if (!drag) return;
    if (drag.moved) {
      const body = bodies.current.get(drag.id);
      if (body) body.fx = body.fy = null;
      simulation.current?.alphaTarget(0);
      setMoving(false);
    } else if (event.type === "pointerup") {
      onSelect(drag.id === selectedId ? null : drag.id);
    }
  };
  const zoomBy = (factor: number) => {
    steered.current = true;
    if (zoomer.current) select(svgRef.current!).call(zoomer.current.scaleBy, factor);
  };

  const byId = useMemo(() => new Map(nodes.map((node) => [node.id, node])), [nodes]);
  const degree = useMemo(() => {
    const count = new Map<string, number>();
    for (const edge of edges) {
      count.set(edge.source, (count.get(edge.source) ?? 0) + 1);
      count.set(edge.target, (count.get(edge.target) ?? 0) + 1);
    }
    return count;
  }, [edges]);

  // Hovering or selecting a node brings it and its neighbours forward.
  const focus = hovered ?? selectedId;
  const near = useMemo(() => {
    if (!focus || !byId.has(focus)) return null;
    const set = new Set([focus]);
    for (const edge of edges) {
      if (edge.source === focus) set.add(edge.target);
      if (edge.target === focus) set.add(edge.source);
    }
    return set;
  }, [focus, edges, byId]);

  // Marks keep a readable size at any zoom: positions scale fully, sizes only gently.
  const markScale = Math.min(1.5, Math.max(0.75, Math.sqrt(view.k)));
  const place = (id: string): Point | undefined => {
    const point = points[id];
    return point && { x: point.x * view.k + view.x, y: point.y * view.k + view.y };
  };
  // With a focus, only it and its neighbours are named. Otherwise every mark is a
  // candidate, and the collision pass below thins them out where it gets crowded.
  const labelled = (node: GraphNode) => !near || near.has(node.id);
  // A label points away from the marks its own mark is linked to, which keeps
  // labels on the outside of each cluster and mostly off one another.
  const linked = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const edge of edges) {
      map.set(edge.source, [...(map.get(edge.source) ?? []), edge.target]);
      map.set(edge.target, [...(map.get(edge.target) ?? []), edge.source]);
    }
    return map;
  }, [edges]);
  const labelsLeft = (id: string): boolean => {
    const xs = (linked.get(id) ?? []).flatMap((other) => points[other]?.x ?? []);
    if (!xs.length) return false;
    return (points[id]?.x ?? 0) < xs.reduce((sum, x) => sum + x, 0) / xs.length;
  };

  // Lay labels out most important first and drop any that would land on one
  // already placed. A dropped label is still one hover away, in the tooltip.
  const rank = (node: GraphNode) =>
    (node.id === focus ? 1000 : 0) +
    (node.seed ? 500 : 0) +
    (node.type === "paper" ? 100 : node.type === "agent" ? 50 : 0) +
    (degree.get(node.id) ?? 0);
  const labels: { id: string; x: number; y: number; left: boolean; strong: boolean; text: string }[] =
    [];
  const taken: { x0: number; x1: number; y: number }[] = [];
  for (const node of [...nodes].sort((a, b) => rank(b) - rank(a) || a.id.localeCompare(b.id))) {
    const at = place(node.id);
    // The hovered mark's name is in its tooltip, so its label would only repeat it.
    if (!at || !labelled(node) || node.id === hovered) continue;
    const strong = node.seed || node.id === focus;
    const text = truncate(node.label, node.id === focus ? 60 : 30);
    const left = labelsLeft(node.id);
    const x = at.x + (nodeRadius(node) * markScale + 7) * (left ? -1 : 1);
    const width = text.length * (strong ? 6.6 : 6.1);
    const box = { x0: left ? x - width : x, x1: left ? x : x + width, y: at.y };
    const clash = taken.some((b) => Math.abs(b.y - box.y) < 14 && b.x0 < box.x1 + 6 && box.x0 < b.x1 + 6);
    if (clash && !strong) continue;
    taken.push(box);
    labels.push({ id: node.id, x, y: at.y, left, strong, text });
  }

  const tipNode = hovered ? byId.get(hovered) : undefined;
  const tipAt = hovered ? place(hovered) : undefined;
  const counts = NODE_KINDS.map((kind) => ({
    ...kind,
    count: nodes.filter((node) => node.type === kind.type).length,
  })).filter((kind) => kind.count > 0);

  return (
    <div className="relative h-full w-full overflow-hidden">
      <svg
        ref={svgRef}
        className="h-full w-full cursor-grab touch-none select-none active:cursor-grabbing"
        role="img"
        aria-label={`Knowledge graph with ${counts
          .map((kind) => `${kind.count} ${(kind.count === 1 ? kind.label : kind.plural).toLowerCase()}`)
          .join(", ")}. The table view lists the same items.`}
      >
        <defs>
          {(["rest", "lit"] as const).map((tone) => (
            <marker
              key={tone}
              id={`${markerId}-${tone}`}
              viewBox="0 0 10 10"
              refX="9"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto-start-reverse"
            >
              <path
                d="M 0 1 L 10 5 L 0 9 z"
                fill={tone === "lit" ? "var(--ink-2)" : "var(--line-strong)"}
              />
            </marker>
          ))}
        </defs>
        <rect
          width={size.width}
          height={size.height}
          fill="transparent"
          onClick={() => onSelect(null)}
        />

        <g fill="none" strokeLinecap="round">
          {edges.map((edge) => {
            const from = place(edge.source);
            const to = place(edge.target);
            const [a, b] = [byId.get(edge.source), byId.get(edge.target)];
            if (!from || !to || !a || !b) return null;
            const style = EDGE_STYLES[edge.type];
            const length = Math.hypot(to.x - from.x, to.y - from.y) || 1;
            const [ux, uy] = [(to.x - from.x) / length, (to.y - from.y) / length];
            // Stop at the rim of each mark, so arrowheads are not hidden under it.
            const startGap = nodeRadius(a) * markScale + 3;
            const endGap = nodeRadius(b) * markScale + (style.arrow ? 5 : 3);
            if (length <= startGap + endGap) return null;
            const lit = !!near && (edge.source === focus || edge.target === focus);
            return (
              <line
                key={`${edge.source}>${edge.target}:${edge.type}`}
                x1={from.x + ux * startGap}
                y1={from.y + uy * startGap}
                x2={to.x - ux * endGap}
                y2={to.y - uy * endGap}
                stroke={lit ? "var(--ink-2)" : "var(--line-strong)"}
                strokeWidth={style.width}
                strokeDasharray={style.dash}
                opacity={near && !lit ? 0.3 : 1}
                markerEnd={
                  style.arrow ? `url(#${markerId}-${lit ? "lit" : "rest"})` : undefined
                }
              />
            );
          })}
        </g>

        {nodes.map((node) => {
          const at = place(node.id);
          if (!at) return null;
          const r = nodeRadius(node) * markScale;
          return (
            <g
              key={node.id}
              data-node
              transform={`translate(${at.x},${at.y})`}
              opacity={near && !near.has(node.id) ? 0.25 : 1}
              className="cursor-pointer"
              onPointerDown={(event) => startDrag(event, node.id)}
              onPointerMove={moveDrag}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              onPointerEnter={() => setHovered(node.id)}
              onPointerLeave={() => setHovered((id) => (id === node.id ? null : id))}
            >
              {/* The hit target is never smaller than 24px, whatever the mark's size. */}
              <circle r={Math.max(12, r + 5)} fill="transparent" />
              {node.id === selectedId && (
                <circle r={r + 7} fill="var(--accent-wash)" stroke="var(--accent)" strokeWidth={2} />
              )}
              {node.seed && <circle r={r + 3.5} fill="none" stroke="var(--ink)" strokeWidth={1.5} />}
              <NodeShape type={node.type} r={r} />
            </g>
          );
        })}

        <g
          pointerEvents="none"
          fontSize={11}
          fill="var(--ink)"
          stroke="var(--surface)"
          strokeWidth={3}
          strokeLinejoin="round"
          paintOrder="stroke"
        >
          {labels.map((label) => (
            <text
              key={label.id}
              x={label.x}
              y={label.y}
              textAnchor={label.left ? "end" : "start"}
              dominantBaseline="middle"
              fontWeight={label.strong ? 600 : 400}
            >
              {label.text}
            </text>
          ))}
        </g>
      </svg>

      {tipNode && tipAt && !moving && (
        <div
          role="tooltip"
          className="card pointer-events-none absolute z-10 w-64 p-2.5 text-xs shadow-lg"
          style={{
            top: Math.min(Math.max(tipAt.y + 14, 8), Math.max(size.height - 110, 8)),
            ...(tipAt.x > size.width - 290
              ? { right: size.width - tipAt.x + 14 }
              : { left: tipAt.x + 14 }),
          }}
        >
          <p className="flex items-center gap-1.5 text-ink-2">
            <NodeGlyph type={tipNode.type} size={12} />
            {NODE_KINDS.find((kind) => kind.type === tipNode.type)?.label}
            {tipNode.seed && " · in your collection"}
          </p>
          <p className="mt-1 text-[0.8125rem] leading-snug font-medium">{tipNode.label}</p>
          {describeNode(tipNode, degree.get(tipNode.id) ?? 0).map((line) => (
            <p key={line} className="mt-0.5 text-ink-2">
              {line}
            </p>
          ))}
        </div>
      )}

      <div className="absolute right-2 bottom-2 flex flex-col overflow-hidden rounded-lg border border-line-strong bg-surface">
        <button type="button" className="p-1.5 hover:bg-wash" onClick={() => zoomBy(1.4)} title="Zoom in">
          <Plus className="size-4" aria-hidden />
          <span className="sr-only">Zoom in</span>
        </button>
        <button type="button" className="border-y border-line p-1.5 hover:bg-wash" onClick={() => zoomBy(1 / 1.4)} title="Zoom out">
          <Minus className="size-4" aria-hidden />
          <span className="sr-only">Zoom out</span>
        </button>
        <button type="button" className="p-1.5 hover:bg-wash" onClick={fit} title="Fit the graph to the view">
          <Maximize className="size-4" aria-hidden />
          <span className="sr-only">Fit the graph to the view</span>
        </button>
      </div>
    </div>
  );
}

/** Says what the shapes and line styles mean. Lists only what is on screen. */
export function GraphLegend({ nodes, edges }: { nodes: GraphNode[]; edges: GraphEdge[] }) {
  const kinds = NODE_KINDS.filter((kind) => nodes.some((node) => node.type === kind.type));
  const styles = (Object.keys(EDGE_STYLES) as GraphEdge["type"][]).filter((type) =>
    edges.some((edge) => edge.type === type),
  );
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-ink-2">
      {kinds.map((kind) => (
        <span key={kind.type} className="inline-flex items-center gap-1.5">
          <NodeGlyph type={kind.type} />
          {kind.label}
        </span>
      ))}
      {nodes.some((node) => node.seed) && (
        <span className="inline-flex items-center gap-1.5">
          <svg width="16" height="16" viewBox="-8 -8 16 16" aria-hidden>
            <circle r="6.5" fill="none" stroke="var(--ink)" strokeWidth="1.5" />
            <circle r="3.5" fill="var(--series-paper)" />
          </svg>
          In your collection
        </span>
      )}
      {styles.length > 0 && <span className="h-3 w-px bg-line-strong" aria-hidden />}
      {styles.map((type) => {
        const style = EDGE_STYLES[type];
        return (
          <span key={type} className="inline-flex items-center gap-1.5">
            <svg width="26" height="10" viewBox="0 0 26 10" aria-hidden>
              <line
                x1="1"
                y1="5"
                x2={style.arrow ? 19 : 25}
                y2="5"
                stroke="var(--ink-2)"
                strokeWidth={style.width}
                strokeDasharray={style.dash}
                strokeLinecap="round"
              />
              {style.arrow && <path d="M 18 1.5 L 25 5 L 18 8.5 z" fill="var(--ink-2)" />}
            </svg>
            {style.label}
          </span>
        );
      })}
    </div>
  );
}
