import { describe, expect, it } from "vitest";

import { chatPath, conversationIdOf } from "./conversation-list";

describe("chat addresses", () => {
  it("names a conversation in the address, escaped", () => {
    expect(chatPath(null)).toBe("/chat");
    expect(chatPath("c1")).toBe("/chat/c1");
    expect(chatPath("a b/c")).toBe("/chat/a%20b%2Fc");
    expect(conversationIdOf(chatPath("a b/c"))).toBe("a b/c");
  });

  it.each([
    ["/chat/c1", "c1"],
    ["/chat/c1/", "c1"],
    ["/chat", null],
    ["/chat/", null],
    ["/chat/c1/more", null],
    ["/chats/c1", null],
    ["/", null],
    ["/chat/%E0%A6", null], // half a Bangla letter: not a valid escape
  ])("reads %s as %s", (pathname, id) => {
    expect(conversationIdOf(pathname)).toBe(id);
  });
});
