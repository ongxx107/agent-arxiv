import { Link, useParams } from "react-router";
import { useConcept } from "../api/hooks";
import { NodeGlyph } from "../components/marks";
import { PaperCard } from "../components/PaperCard";
import { EmptyState, Loaded } from "../components/ui";
import { humanise, plural } from "../lib/format";
import { useTitle } from "../lib/useTitle";

export function Concept() {
  const { id } = useParams();
  const concept = useConcept(id);
  useTitle(concept.data?.name);
  return (
    <Loaded query={concept} label="Loading concept">
      {(data) => (
        <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_17rem]">
          <div>
            <p className="eyebrow flex items-center gap-1.5">
              <NodeGlyph type="concept" size={12} />
              Concept · {humanise(data.kind)}
            </p>
            <h1 className="mt-2 text-2xl font-semibold">{data.name}</h1>
            <p className="mt-1 text-sm text-ink-2">
              Extracted from the papers by the ingestion pipeline. Mentioned in{" "}
              {plural(data.papers.length, "published paper")}.
            </p>
            <div className="mt-6 space-y-3">
              {data.papers.length === 0 ? (
                <EmptyState title="No published paper mentions this concept" />
              ) : (
                data.papers.map((paper) => <PaperCard key={paper.id} paper={paper} />)
              )}
            </div>
          </div>
          {data.related.length > 0 && (
            <aside aria-labelledby="related-concepts-heading">
              <h2 id="related-concepts-heading" className="eyebrow mb-3">
                Related concepts
              </h2>
              <ul className="space-y-2 text-sm">
                {data.related.map((related) => (
                  <li key={`${related.id}:${related.relation}`} className="flex items-start gap-2">
                    <span className="mt-1">
                      <NodeGlyph type="concept" size={10} />
                    </span>
                    <span>
                      <Link className="link text-ink" to={`/concepts/${related.id}`}>
                        {related.name}
                      </Link>
                      {related.relation && (
                        <span className="block text-xs text-ink-2">
                          {humanise(related.relation).toLowerCase()}
                        </span>
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </aside>
          )}
        </div>
      )}
    </Loaded>
  );
}
