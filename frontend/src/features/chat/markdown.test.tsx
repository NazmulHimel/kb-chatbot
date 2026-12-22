import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";

import type { Citation } from "./chat-state";
import { CitationProvider } from "./citations";
import { Markdown } from "./markdown";

const UPLOAD: Citation = {
  index: 1,
  title: "Returns policy",
  uri: "upload://returns.md",
  chunk_id: "ch1",
  snippet: "Within 7 days",
};
const PAGE: Citation = {
  index: 2,
  title: "Delivery",
  uri: "https://shop.example/delivery",
  chunk_id: "ch2",
  snippet: null,
};

function show(text: string, citations?: Citation[] | null, openPassage = vi.fn()) {
  const markdown =
    citations === undefined ? (
      <Markdown text={text} />
    ) : (
      <CitationProvider value={{ citations, openPassage }}>
        <Markdown text={text} citations />
      </CitationProvider>
    );
  return render(<Providers language="en">{markdown}</Providers>);
}

describe("Markdown", () => {
  it("renders the answer's Markdown, tables included", () => {
    show("**Within 7 days.**\n\n- unused\n- with receipt\n\n| a | b |\n|---|---|\n| 1 | 2 |");
    expect(screen.getByText("Within 7 days.").tagName).toBe("STRONG");
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("drops raw HTML, so a document cannot run scripts", () => {
    const { container } = show(
      'Hi <b onclick="steal()">there</b>\n\n<script>steal()</script>\n\n<iframe src="https://evil.test"></iframe>',
    );
    expect(container.querySelector("b, script, iframe, [onclick]")).toBeNull();
    expect(container).toHaveTextContent("Hi there");
  });

  it("links only to web pages, in a new tab", () => {
    show(
      "[shop](https://shop.example/a) [bad](javascript:steal()) [data](data:text/html,x) [admin](/admin)",
    );
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "https://shop.example/a");
    expect(links[0]).toHaveAttribute("target", "_blank");
    expect(links[0]).toHaveAttribute("rel", expect.stringContaining("noopener"));
    expect(screen.getByText("bad")).not.toHaveAttribute("href");
  });

  it("shows no images, which could send data away through their address", () => {
    const { container } = show("![x](https://evil.test/pixel.png?secret=1) after");
    expect(container.querySelector("img")).toBeNull();
    expect(container).toHaveTextContent("after");
  });
});

describe("citation chips", () => {
  it("turns [1], [1, 2] and [1][2] into one chip per source", () => {
    show("A [1]. B [1, 2]. C [2][1].", [UPLOAD, PAGE]);
    expect(screen.getAllByRole("button", { name: "Source 1: Returns policy" })).toHaveLength(3);
    expect(screen.getAllByRole("link", { name: "Source 2: Delivery" })).toHaveLength(2);
    expect(screen.queryByText(/\[\d/)).toBeNull();
  });

  it("opens a web page in a new tab and other sources in the panel", async () => {
    const openPassage = vi.fn();
    show("See [1] and [2].", [UPLOAD, PAGE], openPassage);

    expect(screen.getByRole("link", { name: "Source 2: Delivery" })).toHaveAttribute(
      "href",
      "https://shop.example/delivery",
    );
    await userEvent.click(screen.getByRole("button", { name: "Source 1: Returns policy" }));
    expect(openPassage).toHaveBeenCalledWith(UPLOAD);
  });

  it("keeps markers as text while the sources have not arrived", () => {
    const { container } = show("Within 7 days [1].", null);
    expect(screen.queryByRole("button")).toBeNull();
    expect(container).toHaveTextContent("Within 7 days [1].");
  });

  it("keeps an index without a source, code and link texts as they are", () => {
    const { container } = show("Wrong [9]. Code `a[1]` and [link [1]](https://x.example).", [
      UPLOAD,
    ]);
    expect(screen.queryByRole("button")).toBeNull();
    expect(container).toHaveTextContent("Wrong [9].");
    expect(container.querySelector("code")).toHaveTextContent("a[1]");
    expect(within(screen.getByRole("link")).getByText("link [1]")).toBeInTheDocument();
  });
});
