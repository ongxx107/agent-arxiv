import { describe, expect, it } from "vitest";
import { formatCount, formatDuration, formatRelative, humanise, plural, splitSnippet, truncate } from "./format";

describe("splitSnippet", () => {
  it("separates the marked terms from the text around them", () => {
    expect(splitSnippet("rank \ue000fusion\ue001 of two \ue000lists\ue001.")).toEqual([
      { text: "rank ", marked: false },
      { text: "fusion", marked: true },
      { text: " of two ", marked: false },
      { text: "lists", marked: true },
      { text: ".", marked: false },
    ]);
  });

  it("returns plain text untouched", () => {
    expect(splitSnippet("no matches here")).toEqual([{ text: "no matches here", marked: false }]);
  });

  it("treats markup in the text as text", () => {
    const parts = splitSnippet("<b>bold</b> \ue000<script>\ue001");
    expect(parts.map((p) => p.text).join("")).toBe("<b>bold</b> <script>");
    expect(parts.at(-1)).toEqual({ text: "<script>", marked: true });
  });

  it("copes with a snippet cut off inside a mark", () => {
    expect(splitSnippet("ends \ue000mid")).toEqual([
      { text: "ends ", marked: false },
      { text: "mid", marked: true },
    ]);
  });
});

describe("formatters", () => {
  it("counts things in words", () => {
    expect(plural(1, "paper")).toBe("1 paper");
    expect(plural(3, "paper")).toBe("3 papers");
    expect(plural(2, "search", "searches")).toBe("2 searches");
    expect(formatCount(1284)).toBe("1,284");
    expect(formatCount(12_900)).toBe("12.9K");
  });

  it("describes durations at a readable scale", () => {
    expect(formatDuration(480)).toBe("480 ms");
    expect(formatDuration(2400)).toBe("2.4 s");
    expect(formatDuration(125_000)).toBe("2 min 5 s");
    expect(formatDuration(null)).toBe("");
  });

  it("describes recent times relative to now", () => {
    const now = Date.parse("2026-12-23T12:00:00Z");
    expect(formatRelative("2026-12-23T11:59:50Z", now)).toBe("just now");
    expect(formatRelative("2026-12-23T11:30:00Z", now)).toBe("30 min ago");
    expect(formatRelative("2026-12-22T12:00:00Z", now)).toBe("yesterday");
    expect(formatRelative("2026-12-18T12:00:00Z", now)).toBe("5 days ago");
    expect(formatRelative("2026-11-02T12:00:00Z", now)).toBe("2 Nov 2026");
  });

  it("turns machine tokens into labels", () => {
    expect(humanise("possible_fabrication")).toBe("Possible fabrication");
    expect(humanise("link-references")).toBe("Link references");
  });

  it("truncates on a word boundary", () => {
    expect(truncate("short", 20)).toBe("short");
    expect(truncate("one two three four five six", 14)).toBe("one two three…");
  });
});
