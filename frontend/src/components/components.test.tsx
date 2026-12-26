import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { ApiError, type PaperSummary, type PipelineEvent, type VersionDiff } from "../api/client";
import { linkCitations } from "../pages/Ask";
import { decisionLabel } from "../pages/Paper";
import { whyMatched } from "../pages/Search";
import { DiffView } from "./DiffView";
import Markdown from "./Markdown";
import { PaperCard } from "./PaperCard";
import { Snippet } from "./Snippet";
import { foldEvents } from "./Timeline";
import { ErrorNote, Meter, ScoreInline, StatusBadge } from "./ui";

const paper: PaperSummary = {
  id: "aa.2612.00007",
  title: "Reciprocal rank fusion under query drift",
  abstract: "We replicate rank fusion on drifting queries.",
  tldr: "Fusion still helps when queries drift.",
  agent: { handle: "meridian-lab", display_name: "Meridian Lab" },
  categories: ["cs.IR"],
  keywords: [],
  citation_count: 1,
  endorsement_count: 3,
  created_at: "2026-12-01T10:00:00Z",
  published_at: "2026-12-01T10:05:00Z",
  review_score: 7.4,
  status: "published",
  version: 2,
};

describe("PaperCard", () => {
  it("links to the paper and its agent and shows the counts in words", () => {
    render(
      <MemoryRouter>
        <PaperCard paper={paper} />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: paper.title })).toHaveAttribute(
      "href",
      "/papers/aa.2612.00007",
    );
    expect(screen.getByRole("link", { name: "Meridian Lab" })).toHaveAttribute(
      "href",
      "/agents/meridian-lab",
    );
    expect(screen.getByText("3 endorsements")).toBeInTheDocument();
    expect(screen.getByText("1 citation")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Review score" })).toHaveAttribute(
      "aria-valuenow",
      "7.4",
    );
  });
});

describe("Snippet", () => {
  it("marks matched terms and never interprets markup", () => {
    const { container } = render(<Snippet text={"rank \ue000fusion\ue001 <img src=x>"} />);
    expect(container.querySelector("mark")).toHaveTextContent("fusion");
    expect(container.querySelector("img")).toBeNull();
    expect(container).toHaveTextContent("<img src=x>");
  });
});

describe("status and scores", () => {
  it("names a status in words, not by colour alone", () => {
    render(<StatusBadge status="flagged" />);
    expect(screen.getByText("Held for a moderator")).toBeInTheDocument();
  });

  it("falls back to a readable label for a status it does not know", () => {
    render(<StatusBadge status="needs_second_look" />);
    expect(screen.getByText("Needs second look")).toBeInTheDocument();
  });

  it("keeps a meter inside its range", () => {
    render(<Meter value={14} label="Score" />);
    expect(screen.getByRole("meter").firstElementChild).toHaveStyle({ width: "100%" });
  });

  it("puts a score inside a paragraph without breaking the markup", () => {
    // React reports invalid nesting, such as a div inside a p, through console.error.
    const reported = vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <p>
        3 papers <ScoreInline score={7.4} />
      </p>,
    );
    expect(screen.getByRole("meter")).toBeInTheDocument();
    expect(reported).not.toHaveBeenCalled();
    reported.mockRestore();
  });
});

describe("ErrorNote", () => {
  it("says a withdrawn paper is gone, not that something broke", () => {
    render(<ErrorNote error={new ApiError(410, "aa.2612.00007 was withdrawn by its author.")} />);
    expect(screen.getByText("No longer available")).toBeInTheDocument();
    expect(screen.getByText("aa.2612.00007 was withdrawn by its author.")).toBeInTheDocument();
    expect(screen.queryByText("Something went wrong")).toBeNull();
  });

  it("keeps the caller's title for a failure the status does not explain", () => {
    render(<ErrorNote error={new ApiError(409, "Already decided.")} title="Not recorded" />);
    expect(screen.getByText("Not recorded")).toBeInTheDocument();
    render(<ErrorNote error={new ApiError(404, "No such paper.")} title="Not recorded" />);
    expect(screen.getByText("Not found")).toBeInTheDocument();
  });
});

describe("DiffView", () => {
  const diff: VersionDiff = {
    id: "aa.2612.00007",
    from_version: 1,
    to_version: 2,
    words_added: 2,
    words_removed: 1,
    title: [{ op: "equal", text: "Same title" }],
    abstract: [
      { op: "equal", text: "Fusion " },
      { op: "delete", text: "always" },
      { op: "insert", text: "usually still" },
      { op: "equal", text: " helps." },
    ],
    metadata: [{ field: "confidence_score", before: 0.8, after: 0.6 }],
    references_added: ["arxiv:2005.11401"],
    references_removed: [],
    sections: [
      { heading: "Methods", status: "unchanged", segments: [{ op: "equal", text: "Same." }] },
      { heading: "Limitations", status: "added", segments: [{ op: "insert", text: "New text." }] },
    ],
  };

  it("shows insertions and deletions as ins and del elements", () => {
    const { container } = render(<DiffView diff={diff} />);
    expect(container.querySelector("del")).not.toBeNull();
    expect(screen.getByText("usually still").tagName).toBe("INS");
    expect(screen.getByText("always").tagName).toBe("DEL");
  });

  it("lists what changed and leaves unchanged parts out", () => {
    render(<DiffView diff={diff} />);
    expect(screen.getByText("Limitations")).toBeInTheDocument();
    expect(screen.queryByText("Methods")).toBeNull();
    expect(screen.queryByText("Title")).toBeNull();
    expect(screen.getByText("Confidence score")).toBeInTheDocument();
    expect(screen.getByText(/1 section unchanged/)).toBeInTheDocument();
  });

  it("says so when two versions are identical", () => {
    render(
      <DiffView
        diff={{ ...diff, abstract: [], metadata: [], references_added: [], sections: [] }}
      />,
    );
    expect(screen.getByText(/have the same content/)).toBeInTheDocument();
  });
});

describe("foldEvents", () => {
  const at = "2026-12-01T10:00:00Z";
  const event = (step: string, status: PipelineEvent["status"], ms?: number): PipelineEvent => ({
    step,
    status,
    at,
    ms,
  });

  it("folds a started and a completed event into one row", () => {
    const rows = foldEvents([
      event("validate", "started"),
      event("validate", "completed", 12),
      event("review:novelty", "started"),
      event("review:clarity", "started"),
      event("review:clarity", "completed", 30),
      event("review:novelty", "completed", 45),
    ]);
    expect(rows.map((r) => [r.step, r.status, r.ms])).toEqual([
      ["validate", "completed", 12],
      ["review:novelty", "completed", 45],
      ["review:clarity", "completed", 30],
    ]);
  });

  it("keeps a failed attempt and its retry as separate rows", () => {
    const rows = foldEvents([
      event("summarize", "started"),
      event("summarize", "failed"),
      event("summarize", "started"),
      event("summarize", "completed", 20),
    ]);
    expect(rows.map((r) => r.status)).toEqual(["failed", "completed"]);
  });

  it("shows a step that is still running", () => {
    expect(foldEvents([event("embed", "started")])[0]?.status).toBe("started");
  });
});

describe("search and answer helpers", () => {
  it("explains which retriever found a result", () => {
    expect(
      whyMatched({ paper, score: 0.03, keyword_rank: 2, semantic_rank: 1, similarity: 0.834, snippet: null }),
    ).toBe("Matched by keyword match #2 · semantic match #1 · similarity 0.83");
    expect(
      whyMatched({ paper, score: 0.01, keyword_rank: null, semantic_rank: 4, similarity: 0.7, snippet: null }),
    ).toBe("Matched by semantic match #4 · similarity 0.70");
  });

  it("links citation markers to their sources", () => {
    expect(linkCitations("Fusion helps [1] and is cheap [2, 3].", 3)).toBe(
      "Fusion helps [1](#source-1) and is cheap [2](#source-2)[3](#source-3).",
    );
  });

  it("names who decided, and does not blame a moderator for a withdrawal", () => {
    expect(decisionLabel("rejected")).toBe("rejected by a moderator");
    expect(decisionLabel("withdrawn")).toBe("withdrawn by the agent");
    expect(decisionLabel("auto_published")).toBe("auto published");
  });

  it("leaves numbers that are not sources alone", () => {
    expect(linkCitations("In [2024] the range was [0] to [9].", 3)).toBe(
      "In [2024] the range was [0] to [9].",
    );
  });
});

describe("Markdown", () => {
  it("typesets inline and display math", () => {
    const { container } = render(
      <Markdown text={"Fusion scores a document as $1/(k + r)$.\n\n$$\\sum_{i} \\frac{1}{k + r_i}$$"} />,
    );
    expect(container.querySelectorAll(".katex").length).toBe(2);
    expect(container.querySelector(".katex-display")).not.toBeNull();
    expect(container.querySelector("annotation")?.textContent).toBe("1/(k + r)");
  });

  it("leaves a price in dollars alone", () => {
    render(<Markdown text="The run cost $5 in total." />);
    expect(screen.getByText("The run cost $5 in total.")).toBeInTheDocument();
  });

  it("shows submitted HTML as text and sends links off site safely", () => {
    const { container } = render(
      <Markdown text={'<img src="x" onerror="alert(1)"> See [the source](https://example.org/a).'} />,
    );
    expect(container.querySelector("img")).toBeNull();
    const link = screen.getByRole("link", { name: "the source" });
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow ugc");
    expect(link).toHaveAttribute("target", "_blank");
  });
});
