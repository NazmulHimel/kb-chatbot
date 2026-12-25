import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { components } from "@/lib/api/schema";
import type { Language } from "@/lib/i18n/language";

import { navigate } from "../../../tests/next-navigation";
import { ConversationView } from "./conversation-view";
import { ConversationsView } from "./conversations-view";

vi.mock("next/navigation", () => import("../../../tests/next-navigation"));
vi.mock("next/link", () => import("../../../tests/next-link"));

type Schemas = components["schemas"];
type Summary = Schemas["AdminConversationSummary"];
type Page = Schemas["AdminConversationList"];
type Conversation = Schemas["AdminConversationOut"];
type Message = Schemas["AdminMessageOut"];

const TIMES = { created_at: "2026-12-20T10:00:00Z", updated_at: "2026-12-20T10:05:00Z" };
const summary = (id: string, more: Partial<Summary> = {}): Summary => ({
  id,
  title: `About ${id}`,
  ...TIMES,
  user_id: "01a2abf7-f5ac-76db-a4e3-923cefa3040b",
  questions: 1,
  unknown: 0,
  thumbs_up: 0,
  thumbs_down: 0,
  ...more,
});
const page = (items: Summary[], next: string | null = null): Page => ({ items, next });

const problem = (status: number, code: string) =>
  Response.json({ type: `urn:kbbot:problem:${code}`, status }, { status });

function backend(answer: (params: URLSearchParams, path: string) => Response | Promise<Response>) {
  const calls: URLSearchParams[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const { pathname, searchParams } = new URL(request.url);
    calls.push(searchParams);
    return answer(searchParams, pathname);
  });
  return calls;
}

beforeEach(() => navigate("/admin/conversations"));

const show = (view: React.ReactNode, language: Language = "en") =>
  render(<Providers language={language}>{view}</Providers>);
const showList = (first: Page | undefined, language?: Language) =>
  show(<ConversationsView initial={{ filter: {}, page: first }} />, language);
const rows = () => screen.getAllByRole("listitem").map((row) => row.textContent);

describe("the list of conversations", () => {
  it("shows what the server has loaded, without asking again", () => {
    const calls = backend(() => problem(500, "internal"));
    showList(
      page([
        summary("a", { questions: 3, unknown: 2, thumbs_up: 1, thumbs_down: 4 }),
        summary("b/1", { title: null, user_id: "visitor:0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b" }),
        summary("c", { user_id: null }),
      ]),
    );
    const [a, b, c] = rows();
    expect(a).toMatch(/^About a.*I don't know”: 2.*Helpful: 1.*Not helpful: 4/);
    expect(a).toMatch(/3 questions · User efa3040b$/);
    expect(b).toMatch(/^Untitled conversation.*1 question · Widget visitor 2e3f4a5b$/);
    expect(b).not.toContain("elpful");
    expect(c).toMatch(/Unknown user$/);
    expect(screen.getByRole("link", { name: "Untitled conversation" })).toHaveAttribute(
      "href",
      "/admin/conversations/b%2F1",
    );
    expect(screen.getByRole("status")).toHaveTextContent(/^3 conversations$/);
    expect(calls).toEqual([]);
  });

  it("searches when asked to, and keeps the search in the address", async () => {
    const calls = backend((params) =>
      Response.json(page(params.get("route") ? [] : [summary("found")])),
    );
    showList(page([summary("a")]));
    const field = screen.getByLabelText("Text in a question or an answer");
    await userEvent.type(field, " refund ");
    expect(calls).toEqual([]);
    await userEvent.keyboard("{Enter}");
    const link = await screen.findByRole("link", { name: "About found" });
    expect(calls[0]!.get("q")).toBe("refund");
    expect(calls[0]!.has("since")).toBe(false);
    expect(window.location.search).toBe("?q=refund");
    expect(link).toHaveAttribute("href", "/admin/conversations/found?q=refund");

    // Another choice also takes what is typed by now.
    await userEvent.type(field, "s");
    await userEvent.selectOptions(screen.getByLabelText("Source"), "Shop data");
    expect(await screen.findByText("No conversation fits this search.")).toBeVisible();
    expect(window.location.search).toBe("?q=refunds&route=sql");
    await userEvent.selectOptions(screen.getByLabelText("Source"), "All");
    expect(window.location.search).toBe("?q=refunds");

    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(window.location.search).toBe("");
    expect(field).toHaveValue("");
    expect(await screen.findByRole("link", { name: "About a" })).toBeVisible();

    // Also a text that was never searched for.
    await userEvent.type(field, "typed");
    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(field).toHaveValue("");
  });

  it("sends every filter", async () => {
    const calls = backend(() => Response.json(page([])));
    showList(page([summary("a")]));
    await userEvent.selectOptions(screen.getByLabelText("Result"), "“I don't know”");
    await userEvent.selectOptions(screen.getByLabelText("Rating"), "Not helpful");
    await userEvent.selectOptions(screen.getByLabelText("Period"), "Last 7 days");
    await waitFor(() => expect(calls.at(-1)!.has("since")).toBe(true));
    const last = calls.at(-1)!;
    expect([last.get("outcome"), last.get("rating")]).toEqual(["unknown", "down"]);
    const days = (Date.now() - Date.parse(last.get("since")!)) / 86_400_000;
    expect(days).toBeCloseTo(7, 2);
  });

  it("does not show the server's list for another search", async () => {
    backend(() => Response.json(page([summary("right")])));
    navigate("/admin/conversations?rating=up");
    showList(page([summary("wrong")]));
    expect(await screen.findByText("About right")).toBeVisible();
    expect(screen.queryByText("About wrong")).toBeNull();
    expect(screen.getByLabelText("Rating")).toHaveValue("up");

    // The link in the navigation: the form follows the address.
    act(() => navigate("/admin/conversations?q=other"));
    expect(screen.getByLabelText("Text in a question or an answer")).toHaveValue("other");
    expect(screen.getByLabelText("Rating")).toHaveValue("");
    await screen.findByText("About right");
  });

  it("loads older ones, and keeps the list when that fails", async () => {
    let fail = true;
    const calls = backend(() =>
      fail ? problem(400, "bad") : Response.json(page([summary("old")])),
    );
    showList(page([summary("new")], "cursor"));
    expect(screen.getByRole("status")).toHaveTextContent("1 conversation, and there are more");
    await userEvent.click(screen.getByRole("button", { name: "Show older" }));
    expect(await screen.findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent(
      "Older conversations could not be loaded.",
    );
    expect(rows()).toHaveLength(1);
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Show older" }));
    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(calls.at(-1)!.get("before")).toBe("cursor");
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("speaks Bangla", () => {
    backend(() => problem(500, "internal"));
    showList(page([]), "bn");
    expect(screen.getByRole("heading", { name: "কথোপকথন" })).toBeVisible();
    expect(screen.getByText("এখনো কোনো কথোপকথন নেই।")).toBeVisible();
  });
});

const message = (id: string, more: Partial<Message> = {}): Message => ({
  id,
  role: "assistant",
  content: `Text ${id}`,
  created_at: TIMES.created_at,
  citations: [],
  outcome: "answered",
  blocked: null,
  standalone_question: null,
  route_reason: null,
  route_wanted: null,
  sql_error: null,
  model: null,
  timings_ms: {},
  usage: null,
  passages: [],
  votes: [],
  ...more,
});
const question = (id: string, content: string) =>
  message(id, { role: "user", outcome: null, content });
const conversation = (messages: Message[], more: Partial<Conversation> = {}): Conversation => ({
  id: "c1",
  title: "Orders",
  ...TIMES,
  user_id: "visitor:0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b",
  messages,
  has_more: false,
  ...more,
});
const showOne = (data: Conversation | undefined) =>
  show(<ConversationView id="c1" initial={data} />);
const answers = () =>
  screen.getAllByRole("heading", { name: "Answer" }).map((h) => h.closest("li")!);
/** The value next to a name in the facts of an answer. */
const fact = (name: string) => screen.getByText(name, { selector: "dt" }).nextSibling?.textContent;

describe("a conversation", () => {
  it("shows how an answer was made", () => {
    const calls = backend(() => problem(500, "internal"));
    showOne(
      conversation([
        question("q", "And last month?"),
        message("a", {
          content: "**12** <b>orders</b> [1]",
          route: "hybrid",
          from_verified: true,
          standalone_question: "How many orders were there last month?",
          route_reason: "Needs numbers",
          sql: "SELECT COUNT(*) FROM orders",
          row_count: 1,
          model: "some-model",
          timings_ms: { route: 456, new_step: 1500 },
          usage: { prompt_tokens: 1234, completion_tokens: 56, llm_calls: 3 },
          votes: [{ rating: "down", comment: "Wrong", created_at: TIMES.created_at }],
        }),
      ]),
    );
    expect(screen.getByRole("heading", { name: "Orders" })).toBeVisible();
    expect(screen.getByText("Widget visitor 2e3f4a5b")).toHaveAttribute(
      "title",
      "visitor:0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b",
    );
    const [answer] = answers();
    expect(within(answer!).getByText("**12** <b>orders</b> [1]")).toBeVisible(); // as stored
    for (const text of ["Answered", "Documents and shop data", "Reviewed answer", "Not helpful"]) {
      expect(within(answer!).getByText(text)).toBeVisible();
    }
    expect(within(answer!).getByText("“Wrong”")).toBeVisible();
    expect(fact("Understood as")).toBe("How many orders were there last month?");
    expect(fact("Why this source")).toBe("Needs numbers");
    expect(fact("Time")).toBe("Choose the source: 0.46 secnew_step: 1.5 sec");
    expect(fact("Tokens used")).toBe("1,234 read, 56 written, in 3 calls to the language model");
    expect(fact("Language model")).toBe("some-model");
    expect(within(answer!).getByText("SELECT COUNT(*) FROM orders")).toBeVisible();
    expect(screen.getByRole("heading", { name: "SQL query · 1 row" })).toBeVisible();
    expect(screen.queryByText(/Older messages/)).toBeNull();
    expect(calls).toEqual([]);
  });

  it("says why there was no answer", () => {
    backend(() => problem(500, "internal"));
    showOne(
      conversation(
        [
          question("q1", "Hi"),
          message("a1", {
            outcome: "refused",
            blocked: "injection",
            standalone_question: "Hi",
          }),
          message("a2", {
            outcome: "failed",
            content: "",
            error: "llm-unavailable",
            route: "rag",
            route_wanted: "sql",
            sql_error: "sql-failed",
          }),
          message("a3", { outcome: "stopped", error: "stopped" }),
        ],
        { has_more: true },
      ),
    );
    expect(fact("Refused because")).toMatch(/^It looked like an attempt/);
    expect(screen.queryByText("Understood as")).toBeNull(); // the same as the question
    expect(fact("Error")).toBe("llm-unavailable"); // and only once: stopping is no error
    expect(fact("Would have used")).toBe("Shop data (this visitor may not ask about shop data)");
    expect(fact("Shop data failed")).toBe("sql-failed");
    expect(screen.getByText("Stopped by the user")).toBeVisible();
    expect(screen.getByText(/Older messages/)).toBeVisible();
  });

  it("shows the passages, also those that are gone", async () => {
    backend(() => problem(500, "internal"));
    const passage = (index: number, more: Partial<Schemas["UsedPassageOut"]>) => ({
      id: `p${index}`,
      index,
      cited: false,
      kind: null,
      title: null,
      uri: null,
      text: null,
      ...more,
    });
    showOne(
      conversation([
        message("a", {
          citations: [{ index: 2, title: "Old", uri: null, chunk_id: "p2", snippet: "It began" }],
          passages: [
            passage(1, {
              kind: "verified_answer",
              title: "Refunds",
              text: "Full text",
              uri: "https://shop.example/refunds",
            }),
            passage(2, { cited: true, title: "Old", uri: "javascript:alert(1)" }),
            passage(3, {}),
          ],
        }),
      ]),
    );
    const [first, second, third] = [...document.querySelectorAll("details")];
    expect(within(first!).getByText("Full text")).not.toBeVisible();
    await userEvent.click(within(first!).getByText("Refunds"));
    expect(within(first!).getByText("Full text")).toBeVisible();
    expect(within(first!).getByText("Reviewed answer")).toBeVisible();
    expect(within(first!).queryByText("Used in the answer")).toBeNull();
    expect(within(first!).getByRole("link")).toHaveAttribute(
      "href",
      "https://shop.example/refunds",
    );
    expect(second).toHaveTextContent(/^\[2\]OldUsed in the answerChanged or deleted/);
    expect(second).toHaveTextContent(/It began like this:It began$/);
    expect(second!.querySelector("a")).toBeNull();
    expect(third).toHaveTextContent(/Unknown passage.*its text was not kept\.$/);
  });

  it("leads back to the same search", () => {
    backend(() => problem(500, "internal"));
    navigate("/admin/conversations/c1?q=refund&days=7");
    showOne(conversation([]));
    expect(screen.getByRole("link", { name: "All conversations" })).toHaveAttribute(
      "href",
      "/admin/conversations?q=refund&days=7",
    );
  });

  it("says so when it does not exist", async () => {
    backend(() => problem(404, "not-found"));
    showOne(undefined);
    expect(await screen.findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent(
      "This does not exist, or no longer.",
    );
  });
});
