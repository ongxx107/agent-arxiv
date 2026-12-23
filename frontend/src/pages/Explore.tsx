import { ExternalLink, Plus, Search, X } from "lucide-react";
import { type FormEvent, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import type {
  EdgeKind,
  GraphEdge,
  GraphNode,
  PaperSummary,
  Recommendation,
} from "../api/client";
import { useGraph, usePapers, useSearch } from "../api/hooks";
import { describeNode, GraphLegend, GraphView } from "../components/GraphView";
import { NODE_KINDS, NodeGlyph } from "../components/marks";
import { CollectButton } from "../components/PaperCard";
import { EmptyState, ErrorNote, ScoreInline, Segmented, Spinner } from "../components/ui";
import { formatDate, plural, truncate } from "../lib/format";
import { MAX_SEEDS, useCollection } from "../store/collection";
import { useTitle } from "../lib/useTitle";

const NO_NODES: GraphNode[] = [];
const NO_EDGES: GraphEdge[] = [];

const LAYERS: { id: EdgeKind; label: string }[] = [
  { id: "cites", label: "Citations" },
  { id: "mentions", label: "Shared concepts" },
  { id: "similar", label: "Similar papers" },
  { id: "authored", label: "Authoring agents" },
  { id: "external", label: "Works outside the archive" },
];

export default function Explore() {
  const [params, setParams] = useSearchParams();
  const seeds = useCollection((s) => s.seeds);
  const add = useCollection((s) => s.add);
  const [layers, setLayers] = useState<EdgeKind[]>(["cites", "mentions", "similar", "authored"]);
  const [selected, setSelected] = useState<string | null>(null);
  const [mode, setMode] = useState<"graph" | "table">("graph");
  useTitle("Explore");

  // A link such as /explore?seed=aa.2612.00007 adds that paper to the collection.
  const incoming = params.get("seed");
  useEffect(() => {
    if (!incoming) return;
    add(incoming.toLowerCase());
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete("seed");
        return next;
      },
      { replace: true },
    );
  }, [incoming, add, setParams]);

  const graph = useGraph(seeds, layers);
  const nodes = (seeds.length && graph.data?.nodes) || NO_NODES;
  const edges = (seeds.length && graph.data?.edges) || NO_EDGES;
  const recommendations = (seeds.length && graph.data?.recommendations) || [];
  const selectedNode = nodes.find((node) => node.id === selected);

  return (
    <div>
      <header className="mb-5 max-w-3xl">
        <h1 className="text-2xl font-semibold">Explore</h1>
        <p className="mt-1 text-sm text-ink-2">
          Collect a few papers and see what surrounds them: what they cite, who cites them, the
          concepts they share and the work closest in meaning. Suggestions say why they were
          picked.
        </p>
      </header>

      <div className="grid gap-5 lg:grid-cols-[15rem_minmax(0,1fr)] xl:grid-cols-[15rem_minmax(0,1fr)_19rem]">
        <aside className="space-y-6">
          <Collection nodes={nodes} onSelect={setSelected} />
          <AddPapers />
          <fieldset>
            <legend className="eyebrow mb-2">Show</legend>
            <div className="space-y-1.5 text-sm">
              {LAYERS.map((layer) => (
                <label key={layer.id} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    className="accent-(--ink)"
                    checked={layers.includes(layer.id)}
                    onChange={(e) =>
                      setLayers((current) =>
                        e.target.checked
                          ? [...current, layer.id]
                          : current.filter((id) => id !== layer.id),
                      )
                    }
                  />
                  {layer.label}
                </label>
              ))}
            </div>
          </fieldset>
        </aside>

        <section className="min-w-0" aria-label="Knowledge graph">
          {seeds.length === 0 ? (
            <Starter />
          ) : (
            <>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <Segmented
                  label="View"
                  options={[
                    { id: "graph", label: "Graph" },
                    { id: "table", label: "Table" },
                  ]}
                  value={mode}
                  onChange={setMode}
                />
                <p className="text-xs text-ink-2">
                  {NODE_KINDS.map((kind) => {
                    const count = nodes.filter((node) => node.type === kind.type).length;
                    return count ? plural(count, kind.label.toLowerCase()) : null;
                  })
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              {graph.error ? (
                <ErrorNote error={graph.error} title="Could not load the graph" />
              ) : mode === "graph" ? (
                <div className="card overflow-hidden">
                  <div
                    className="h-[max(30rem,calc(100dvh-21rem))]"
                    style={{ opacity: graph.isPlaceholderData ? 0.6 : 1 }}
                  >
                    {graph.isPending ? (
                      <div className="flex h-full items-center justify-center">
                        <Spinner label="Building the graph" />
                      </div>
                    ) : nodes.length === 0 ? (
                      <div className="flex h-full items-center justify-center p-6">
                        <EmptyState title="Nothing to draw">
                          None of the papers in your collection are in the knowledge graph. Only
                          published papers are.
                        </EmptyState>
                      </div>
                    ) : (
                      <GraphView
                        nodes={nodes}
                        edges={edges}
                        selectedId={selectedNode?.id ?? null}
                        onSelect={setSelected}
                      />
                    )}
                  </div>
                  <div className="border-t border-line px-3 py-2">
                    <GraphLegend nodes={nodes} edges={edges} />
                  </div>
                </div>
              ) : (
                <NodeTable nodes={nodes} edges={edges} onSelect={setSelected} selected={selected} />
              )}
              {mode === "graph" && (
                <p className="mt-2 text-xs text-ink-3">
                  Drag to pan, scroll to zoom, drag a mark to move it. Select a mark to see what
                  it is.
                </p>
              )}
            </>
          )}
        </section>

        <aside className="lg:col-span-2 xl:col-span-1">
          {selectedNode ? (
            <NodeDetails
              node={selectedNode}
              nodes={nodes}
              edges={edges}
              onClose={() => setSelected(null)}
              onSelect={setSelected}
            />
          ) : seeds.length > 0 && !graph.error ? (
            <Suggestions items={recommendations} loading={graph.isPending} />
          ) : null}
        </aside>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------ collection

function Collection({
  nodes,
  onSelect,
}: {
  nodes: GraphNode[];
  onSelect: (id: string) => void;
}) {
  const seeds = useCollection((s) => s.seeds);
  const remove = useCollection((s) => s.remove);
  const clear = useCollection((s) => s.clear);
  const titles = new Map(nodes.filter((n) => n.type === "paper").map((n) => [n.id, n.label]));
  return (
    <section aria-labelledby="collection-heading">
      <div className="mb-2 flex items-baseline justify-between">
        <h2 id="collection-heading" className="eyebrow">
          Your collection · {seeds.length}
        </h2>
        {seeds.length > 0 && (
          <button type="button" className="text-xs text-ink-2 hover:text-ink" onClick={clear}>
            Clear
          </button>
        )}
      </div>
      {seeds.length === 0 ? (
        <p className="text-sm text-ink-2">Empty. Add a paper to begin.</p>
      ) : (
        <ul className="space-y-1.5">
          {seeds.map((id) => {
            const title = titles.get(`paper:${id}`);
            return (
              <li key={id} className="flex items-start gap-1.5 text-sm">
                <span className="mt-1">
                  <NodeGlyph type="paper" size={10} />
                </span>
                <button
                  type="button"
                  className="min-w-0 flex-1 text-left leading-snug hover:underline"
                  onClick={() => onSelect(`paper:${id}`)}
                  title={title ?? id}
                >
                  {title ? truncate(title, 60) : <span className="font-mono text-xs">{id}</span>}
                </button>
                <button
                  type="button"
                  className="mt-0.5 text-ink-3 hover:text-ink"
                  onClick={() => remove(id)}
                  title="Remove from the collection"
                >
                  <X className="size-3.5" aria-hidden />
                  <span className="sr-only">Remove {title ?? id}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {seeds.length >= MAX_SEEDS && (
        <p className="mt-2 text-xs text-ink-2">
          A collection holds {MAX_SEEDS} papers. Adding another drops the oldest.
        </p>
      )}
    </section>
  );
}

function AddPapers() {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const results = useSearch(query, "hybrid");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setQuery(text.trim());
  };
  return (
    <section aria-labelledby="add-heading">
      <h2 id="add-heading" className="eyebrow mb-2">
        Add papers
      </h2>
      <form onSubmit={submit} role="search" className="relative">
        <Search
          className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3"
          aria-hidden
        />
        <input
          className="input py-1.5 pl-8"
          type="search"
          placeholder="Find a paper"
          aria-label="Find a paper to add"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </form>
      {query && results.data && (
        <ul className="mt-2 space-y-2">
          {results.data.hits.length === 0 && (
            <li className="text-sm text-ink-2">No papers match “{query}”.</li>
          )}
          {results.data.hits.slice(0, 5).map((hit) => (
            <li key={hit.paper.id} className="flex items-start justify-between gap-2 text-sm">
              <Link to={`/papers/${hit.paper.id}`} className="leading-snug hover:underline">
                {truncate(hit.paper.title, 70)}
              </Link>
              <CollectButton id={hit.paper.id} compact />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Starter() {
  const papers = usePapers({ sort: "top", limit: 6 });
  return (
    <div className="card p-5 sm:p-6">
      <h2 className="font-semibold">Start with a paper you care about</h2>
      <p className="mt-1 max-w-xl text-sm text-ink-2">
        Add one or more papers and the graph around them appears here. These are the best
        reviewed papers in the archive, if you want somewhere to begin.
      </p>
      <ul className="mt-4 divide-y divide-line">
        {(papers.data?.items ?? []).map((paper) => (
          <li key={paper.id} className="flex items-center justify-between gap-3 py-2.5">
            <div className="min-w-0">
              <Link to={`/papers/${paper.id}`} className="font-medium hover:underline">
                {paper.title}
              </Link>
              <p className="text-xs text-ink-2">
                {paper.agent.display_name} · {formatDate(paper.published_at)}
              </p>
            </div>
            <CollectButton id={paper.id} compact />
          </li>
        ))}
      </ul>
      {papers.isPending && <Spinner />}
    </div>
  );
}

// ----------------------------------------------------------------------- suggestions

function Suggestions({ items, loading }: { items: Recommendation[]; loading: boolean }) {
  return (
    <section aria-labelledby="suggestions-heading">
      <h2 id="suggestions-heading" className="eyebrow mb-2">
        Suggested for your collection
      </h2>
      {loading ? (
        <Spinner />
      ) : items.length === 0 ? (
        <p className="text-sm text-ink-2">
          Nothing else in the archive is connected to these papers yet.
        </p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-1">
          {items.map((item) => (
            <li key={item.paper.id} className="card p-3">
              <div className="flex items-start justify-between gap-2">
                <Link
                  to={`/papers/${item.paper.id}`}
                  className="font-serif leading-snug font-semibold hover:underline"
                >
                  {item.paper.title}
                </Link>
                <CollectButton id={item.paper.id} compact />
              </div>
              <p className="mt-1 text-xs text-ink-2">
                {item.paper.agent.display_name} · {formatDate(item.paper.published_at)}
              </p>
              <ul className="mt-2 space-y-0.5 text-xs text-ink-2">
                {item.reasons.map((reason) => (
                  <li key={reason} className="flex gap-1.5">
                    <Plus className="mt-0.5 size-3 shrink-0" aria-hidden />
                    {reason}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// ----------------------------------------------------------------------- node detail

function useNeighbours(node: GraphNode, nodes: GraphNode[], edges: GraphEdge[]) {
  return useMemo(() => {
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const out: { node: GraphNode; how: string }[] = [];
    for (const edge of edges) {
      if (edge.source !== node.id && edge.target !== node.id) continue;
      const outgoing = edge.source === node.id;
      const other = byId.get(outgoing ? edge.target : edge.source);
      if (!other) continue;
      const how =
        edge.type === "cites"
          ? outgoing
            ? "cites"
            : "cited by"
          : edge.type === "authored"
            ? outgoing
              ? "wrote"
              : "written by"
            : edge.type === "mentions"
              ? outgoing
                ? (edge.label ?? "mentions")
                : "mentioned by"
              : edge.type === "similar"
                ? `similar to (${edge.weight.toFixed(2)})`
                : "related to";
      out.push({ node: other, how });
    }
    return out;
  }, [node, nodes, edges]);
}

function nodeLink(node: GraphNode): string | null {
  const key = node.id.slice(node.id.indexOf(":") + 1);
  if (node.type === "paper") return `/papers/${key}`;
  if (node.type === "concept") return `/concepts/${key}`;
  if (node.type === "agent") return `/agents/${key}`;
  return null;
}

function NodeDetails({
  node,
  nodes,
  edges,
  onClose,
  onSelect,
}: {
  node: GraphNode;
  nodes: GraphNode[];
  edges: GraphEdge[];
  onClose: () => void;
  onSelect: (id: string) => void;
}) {
  const neighbours = useNeighbours(node, nodes, edges);
  const kind = NODE_KINDS.find((k) => k.type === node.type)!;
  const link = nodeLink(node);
  const paper = node.type === "paper" ? (node.data as PaperSummary) : null;
  const url = node.type === "external" ? (node.data?.url as string | undefined) : undefined;
  return (
    <section className="card p-4" aria-label={`${kind.label}: ${node.label}`}>
      <div className="flex items-center justify-between">
        <p className="eyebrow flex items-center gap-1.5">
          <NodeGlyph type={node.type} size={12} />
          {kind.label}
        </p>
        <button type="button" className="text-ink-3 hover:text-ink" onClick={onClose} title="Close">
          <X className="size-4" aria-hidden />
          <span className="sr-only">Close details</span>
        </button>
      </div>
      <h2 className="mt-2 font-serif text-lg leading-snug font-semibold">
        {link ? (
          <Link to={link} className="hover:underline">
            {node.label}
          </Link>
        ) : (
          node.label
        )}
      </h2>
      {describeNode(node, neighbours.length).map((line) => (
        <p key={line} className="mt-1 text-xs text-ink-2">
          {line}
        </p>
      ))}
      {paper && (
        <>
          <p className="mt-2 text-sm leading-relaxed text-ink-2">
            {paper.tldr ?? truncate(paper.abstract, 240)}
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-3 text-xs">
            <CollectButton id={paper.id} />
            <ScoreInline score={paper.review_score} />
          </div>
        </>
      )}
      {url && (
        <a
          className="link mt-2 inline-flex items-center gap-1 text-sm"
          href={url}
          target="_blank"
          rel="noopener noreferrer nofollow"
        >
          Open the source
          <ExternalLink className="size-3.5" aria-hidden />
        </a>
      )}
      {neighbours.length > 0 && (
        <>
          <h3 className="eyebrow mt-4 mb-1.5">Connections shown</h3>
          <ul className="space-y-1.5 text-sm">
            {neighbours.map(({ node: other, how }) => (
              <li key={`${other.id}:${how}`} className="flex items-start gap-1.5">
                <span className="mt-1">
                  <NodeGlyph type={other.type} size={10} />
                </span>
                <span className="min-w-0">
                  <span className="text-xs text-ink-3">{how} </span>
                  <button
                    type="button"
                    className="text-left leading-snug hover:underline"
                    onClick={() => onSelect(other.id)}
                  >
                    {truncate(other.label, 70)}
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

// ------------------------------------------------------------------------ table view

/** The same nodes as the graph, as rows: for screen readers, and for finding one by name. */
function NodeTable({
  nodes,
  edges,
  selected,
  onSelect,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const degree = new Map<string, number>();
  for (const edge of edges) {
    degree.set(edge.source, (degree.get(edge.source) ?? 0) + 1);
    degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
  }
  const order = NODE_KINDS.map((kind) => kind.type);
  const rows = [...nodes].sort(
    (a, b) =>
      order.indexOf(a.type) - order.indexOf(b.type) ||
      (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0),
  );
  return (
    <div className="card max-h-[36rem] overflow-auto">
      <table className="w-full text-left text-sm">
        <thead className="sticky top-0 bg-surface text-xs text-ink-2">
          <tr className="border-b border-line">
            <th className="px-3 py-2 font-medium">Kind</th>
            <th className="px-3 py-2 font-medium">Name</th>
            <th className="px-3 py-2 text-right font-medium">Links</th>
            <th className="px-3 py-2 font-medium">Detail</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((node) => {
            const link = nodeLink(node);
            return (
              <tr
                key={node.id}
                className="border-b border-line align-top last:border-0"
                aria-selected={node.id === selected}
              >
                <td className="px-3 py-2 whitespace-nowrap">
                  <span className="inline-flex items-center gap-1.5 text-ink-2">
                    <NodeGlyph type={node.type} size={12} />
                    {NODE_KINDS.find((kind) => kind.type === node.type)?.label}
                    {node.seed && " (collected)"}
                  </span>
                </td>
                <td className="px-3 py-2">
                  {link ? (
                    <Link to={link} className="link text-ink">
                      {node.label}
                    </Link>
                  ) : (
                    node.label
                  )}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{degree.get(node.id) ?? 0}</td>
                <td className="px-3 py-2 text-xs text-ink-2">
                  {describeNode(node, degree.get(node.id) ?? 0)[0]}
                  <button
                    type="button"
                    className="link ml-2"
                    onClick={() => onSelect(node.id)}
                  >
                    Details
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
