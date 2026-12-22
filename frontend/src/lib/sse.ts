/** One server-sent event: its name and its data (several `data:` lines joined by `\n`). */
export interface ServerSentEvent {
  event: string;
  data: string;
}

const LINE_END = /\r\n|\r|\n/;

/**
 * The events of a `text/event-stream` body, as they arrive.
 *
 * Works for a POST request, which `EventSource` cannot send. Follows the parsing rules of the
 * HTML standard: comments, `id` and `retry` are skipped (nothing here reconnects), and an event
 * without a blank line after it is dropped. Pieces may end anywhere, also inside a letter.
 *
 * Stopping early (`break`, `return`) cancels the body, which ends the request.
 */
export async function* readServerSentEvents(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<ServerSentEvent, void, undefined> {
  const reader = body.getReader();
  // Keeps a letter split between pieces until its last byte arrives; drops a byte order mark.
  const decoder = new TextDecoder();
  let buffer = "";
  let event = "";
  let data: string[] = [];
  try {
    for (;;) {
      const { value, done } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      for (;;) {
        const end = LINE_END.exec(buffer);
        if (!end) break;
        // A `\r` at the end may be the first half of `\r\n`: wait for the next piece, if any.
        if (!done && end[0] === "\r" && end.index === buffer.length - 1) break;
        const line = buffer.slice(0, end.index);
        buffer = buffer.slice(end.index + end[0].length);
        if (line === "") {
          if (data.length > 0) yield { event: event || "message", data: data.join("\n") };
          event = "";
          data = [];
          continue;
        }
        // A comment (`: text`) is a field without a name, which is ignored like unknown ones.
        const colon = line.indexOf(":");
        const field = colon === -1 ? line : line.slice(0, colon);
        const raw = colon === -1 ? "" : line.slice(colon + 1);
        const fieldValue = raw.startsWith(" ") ? raw.slice(1) : raw;
        if (field === "event") event = fieldValue;
        else if (field === "data") data.push(fieldValue);
      }
      if (done) return;
    }
  } finally {
    // Ends the request when the caller stops early; harmless when the body is already done.
    await reader.cancel().catch(() => undefined);
  }
}
