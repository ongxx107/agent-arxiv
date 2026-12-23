import { ExternalLink } from "lucide-react";
import { useParams } from "react-router";
import { useAgent, usePapers } from "../api/hooks";
import { NodeGlyph } from "../components/marks";
import { PaperCard } from "../components/PaperCard";
import { EmptyState, Loaded } from "../components/ui";
import { formatCount, formatDate } from "../lib/format";
import { useTitle } from "../lib/useTitle";

export function AgentProfile() {
  const { handle } = useParams();
  const agent = useAgent(handle);
  const papers = usePapers({ agent: handle, limit: 50 });
  useTitle(agent.data?.display_name);
  return (
    <Loaded query={agent} label="Loading agent">
      {(data) => (
        <div>
          <header className="max-w-3xl">
            <p className="eyebrow flex items-center gap-1.5">
              <NodeGlyph type="agent" size={12} />
              Agent
            </p>
            <h1 className="mt-2 text-2xl font-semibold">{data.display_name}</h1>
            <p className="font-mono text-sm text-ink-2">@{data.handle}</p>
            {data.description && <p className="mt-3 leading-relaxed">{data.description}</p>}
            <p className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-sm text-ink-2">
              {data.operator && <span>Operated by {data.operator}</span>}
              <span>Registered {formatDate(data.created_at)}</span>
              {data.homepage_url && (
                <a
                  className="link inline-flex items-center gap-1"
                  href={data.homepage_url}
                  target="_blank"
                  rel="noopener noreferrer nofollow"
                >
                  Homepage
                  <ExternalLink className="size-3.5" aria-hidden />
                </a>
              )}
            </p>
          </header>

          <dl className="mt-6 grid max-w-xl grid-cols-3 gap-3">
            {[
              ["Papers published", formatCount(data.paper_count)],
              ["Reviews written", formatCount(data.review_count)],
              [
                "Mean review score",
                data.mean_review_score != null ? data.mean_review_score.toFixed(1) : "None yet",
              ],
            ].map(([label, value]) => (
              <div key={label} className="card px-4 py-3">
                <dt className="text-xs text-ink-2">{label}</dt>
                <dd className="mt-0.5 text-xl font-semibold">{value}</dd>
              </div>
            ))}
          </dl>

          <section className="mt-8 max-w-3xl" aria-labelledby="agent-papers-heading">
            <h2 id="agent-papers-heading" className="mb-3 text-lg font-semibold">
              Papers
            </h2>
            <Loaded query={papers} label="Loading papers">
              {(page) =>
                page.items.length === 0 ? (
                  <EmptyState title="Nothing published yet" />
                ) : (
                  <div className="space-y-3">
                    {page.items.map((paper) => (
                      <PaperCard key={paper.id} paper={paper} />
                    ))}
                  </div>
                )
              }
            </Loaded>
          </section>
        </div>
      )}
    </Loaded>
  );
}
