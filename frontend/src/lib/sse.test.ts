import { describe, expect, it, vi } from "vitest";

import { readServerSentEvents, type ServerSentEvent } from "./sse";

const encoder = new TextEncoder();

function streamOf(...pieces: (string | Uint8Array)[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const piece of pieces) {
        controller.enqueue(typeof piece === "string" ? encoder.encode(piece) : piece);
      }
      controller.close();
    },
  });
}

async function collect(stream: ReadableStream<Uint8Array>): Promise<ServerSentEvent[]> {
  const events: ServerSentEvent[] = [];
  for await (const event of readServerSentEvents(stream)) events.push(event);
  return events;
}

const FRAMES =
  'event: meta\ndata: {"type":"meta"}\n\n' +
  'event: token\ndata: {"type":"token","text":"ফেরত ৭ দিনের মধ্যে।"}\n\n';
const EXPECTED: ServerSentEvent[] = [
  { event: "meta", data: '{"type":"meta"}' },
  { event: "token", data: '{"type":"token","text":"ফেরত ৭ দিনের মধ্যে।"}' },
];

describe("readServerSentEvents", () => {
  it("reads events split at any byte, also inside a Bangla letter", async () => {
    const bytes = encoder.encode(FRAMES);
    for (let split = 1; split < bytes.length; split++) {
      const events = await collect(streamOf(bytes.slice(0, split), bytes.slice(split)));
      expect(events, `split at byte ${split}`).toEqual(EXPECTED);
    }
    const oneByteEach = Array.from(bytes, (byte) => Uint8Array.of(byte));
    expect(await collect(streamOf(...oneByteEach))).toEqual(EXPECTED);
  });

  it("reads several events from one piece", async () => {
    expect(await collect(streamOf(FRAMES + FRAMES))).toEqual([...EXPECTED, ...EXPECTED]);
  });

  it("accepts \\r\\n and \\r as line ends, also when \\r\\n is split", async () => {
    expect(await collect(streamOf("event: a\r\ndata: 1\r\n\r\nevent: b\rdata: 2\r\r"))).toEqual([
      { event: "a", data: "1" },
      { event: "b", data: "2" },
    ]);
    expect(await collect(streamOf("event: a\r", "\ndata: 1\r", "\n\r", "\n"))).toEqual([
      { event: "a", data: "1" },
    ]);
  });

  it("follows the parsing rules of the HTML standard", async () => {
    const text = [
      ": a comment, e.g. to keep the connection open",
      "id: 7",
      "retry: 1000",
      "data:no space",
      "data:  two spaces",
      "data",
      "",
      "event: lonely", // no data: nothing to dispatch, and the name is forgotten
      "",
      "data: x",
      "",
      "event: cut\ndata: off without a blank line",
    ].join("\n");
    expect(await collect(streamOf(text))).toEqual([
      { event: "message", data: "no space\n two spaces\n" },
      { event: "message", data: "x" },
    ]);
  });

  it("drops a byte order mark at the start", async () => {
    expect(await collect(streamOf(Uint8Array.of(0xef, 0xbb, 0xbf), "data: x\n\n"))).toEqual([
      { event: "message", data: "x" },
    ]);
  });

  it("cancels the body when the reader stops early", async () => {
    const cancel = vi.fn();
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(FRAMES));
      },
      cancel,
    });
    for await (const event of readServerSentEvents(body)) {
      expect(event.event).toBe("meta");
      break;
    }
    expect(cancel).toHaveBeenCalledOnce();
  });
});
