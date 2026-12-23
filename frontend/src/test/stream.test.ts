import { afterEach, describe, expect, it, vi } from "vitest";
import { chatStream } from "../api/client";

const enc = new TextEncoder();

/** A response whose body sends the given SSE events and then never closes (what Vercel did live). */
function hangingResponse(events: object[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(c) { for (const e of events) c.enqueue(enc.encode(`data: ${JSON.stringify(e)}\n\n`)); /* no close() */ },
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

afterEach(() => vi.restoreAllMocks());

describe("chatStream", () => {
  it("ends the turn at the done event even if the connection stays open", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(hangingResponse([
      { type: "conversation", conversation_id: "c1" },
      { type: "token", text: "Hi" },
      { type: "done", conversation_id: "c1", awaiting: null, reply: "Hi", pending_confirmation: null, cards: [], cart: null },
    ]));
    const types: string[] = [];
    for await (const ev of chatStream("hi", null)) types.push(ev.type);
    expect(types).toEqual(["conversation", "token", "done"]);
  });

  it("gives up with a message when the server goes silent", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((_u, init) => {
      const signal = (init as RequestInit).signal!;
      const body = new ReadableStream<Uint8Array>({
        start(c) { signal.addEventListener("abort", () => c.error(new DOMException("aborted", "AbortError"))); },
      });
      return Promise.resolve(new Response(body, { status: 200 }));
    });
    const evs = [];
    for await (const ev of chatStream("hi", null, undefined, 50)) evs.push(ev);
    expect(evs).toEqual([{ type: "error", message: "Genie took too long to answer. Please try again." }]);
  });
});
