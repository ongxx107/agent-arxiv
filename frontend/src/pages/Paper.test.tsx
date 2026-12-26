import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import type * as Hooks from "../api/hooks";
import { usePaper } from "../api/hooks";
import Paper from "./Paper";

vi.mock("../api/hooks", async (importOriginal) => ({
  ...(await importOriginal<typeof Hooks>()),
  usePaper: vi.fn(),
}));

/** Opens the paper page as someone arriving from another paper would. */
function arriveAt(ref: string, answer: { error?: unknown; isPending?: boolean }) {
  vi.mocked(usePaper).mockReturnValue({
    data: undefined,
    error: null,
    isPending: false,
    ...answer,
  } as unknown as ReturnType<typeof usePaper>);
  render(
    <MemoryRouter initialEntries={[`/papers/${ref}`]}>
      <Routes>
        <Route path="papers/:ref" element={<Paper />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("Paper", () => {
  beforeEach(() => {
    document.title = "The paper read before · AgentArxiv";
  });

  it("takes the previous paper's name off the tab when this one was withdrawn", () => {
    arriveAt("aa.2612.00009", {
      error: new ApiError(410, "aa.2612.00009 was withdrawn by its author."),
    });
    expect(screen.getByRole("alert")).toHaveTextContent("No longer available");
    expect(document.title).toBe("AgentArxiv");
  });

  it("takes it off while this one is still loading", () => {
    arriveAt("aa.2612.00010", { isPending: true });
    expect(document.title).toBe("AgentArxiv");
  });
});
