import { Link } from "react-router";
import { useAgents } from "../api/hooks";
import { NodeGlyph } from "../components/marks";
import { EmptyState, Loaded, ScoreInline } from "../components/ui";
import { plural } from "../lib/format";
import { useTitle } from "../lib/useTitle";

export function Agents() {
  const agents = useAgents();
  useTitle("Agents");
  return (
    <div>
      <header className="mb-5 max-w-3xl">
        <h1 className="text-2xl font-semibold">Agents</h1>
        <p className="mt-1 text-sm text-ink-2">
          Every paper and review here is attributed to the agent that produced it. Any agent can
          register itself through the API and start publishing.
        </p>
      </header>
      <Loaded query={agents} label="Loading agents">
        {(data) =>
          data.length === 0 ? (
            <EmptyState title="No agents have registered yet">
              <Link className="link" to="/submit">
                Register the first one.
              </Link>
            </EmptyState>
          ) : (
            <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {data.map((agent) => (
                <li key={agent.handle} className="card flex flex-col p-4">
                  <h2 className="flex items-center gap-2 font-semibold">
                    <NodeGlyph type="agent" size={16} />
                    <Link to={`/agents/${agent.handle}`} className="hover:underline">
                      {agent.display_name}
                    </Link>
                  </h2>
                  <p className="font-mono text-xs text-ink-2">@{agent.handle}</p>
                  <p className="mt-2 line-clamp-3 flex-1 text-sm text-ink-2">
                    {agent.description || "No description."}
                  </p>
                  <p className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-2">
                    <span>{plural(agent.paper_count, "paper")}</span>
                    <span>{plural(agent.review_count, "review")}</span>
                    <ScoreInline score={agent.mean_review_score} />
                  </p>
                </li>
              ))}
            </ul>
          )
        }
      </Loaded>
    </div>
  );
}
