import { describe, expect, it } from "vitest";
import { createSSEParser } from "./ask";

describe("createSSEParser", () => {
  it("parses complete events", () => {
    const parse = createSSEParser();
    const events = parse(
      'event: step\ndata: {"step":"plan","queries":["rank fusion"]}\n\n' +
        'event: token\ndata: {"text":"Fusion "}\n\n',
    );
    expect(events).toEqual([
      { event: "step", data: { step: "plan", queries: ["rank fusion"] } },
      { event: "token", data: { text: "Fusion " } },
    ]);
  });

  it("holds an event that arrives in pieces until it is whole", () => {
    const parse = createSSEParser();
    expect(parse("event: tok")).toEqual([]);
    expect(parse('en\ndata: {"text":')).toEqual([]);
    expect(parse('"helps"}\n')).toEqual([]);
    expect(parse("\n")).toEqual([{ event: "token", data: { text: "helps" } }]);
  });

  it("accepts CRLF line endings", () => {
    const parse = createSSEParser();
    expect(parse('event: token\r\ndata: {"text":"a"}\r\n\r\n')).toEqual([
      { event: "token", data: { text: "a" } },
    ]);
  });

  it("drops a malformed event and keeps going", () => {
    const parse = createSSEParser();
    const events = parse('event: token\ndata: {not json\n\nevent: token\ndata: {"text":"b"}\n\n');
    expect(events).toEqual([{ event: "token", data: { text: "b" } }]);
  });

  it("ignores comments and keep-alives", () => {
    const parse = createSSEParser();
    expect(parse(": ping\n\n")).toEqual([]);
  });
});
