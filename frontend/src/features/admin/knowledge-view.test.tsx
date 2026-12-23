import { focusManager } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { components } from "@/lib/api/schema";
import type { Language } from "@/lib/i18n/language";

import { KnowledgeView } from "./knowledge-view";
import { KNOWLEDGE_LIMIT } from "./limits";
import type { Item, Status } from "./use-knowledge";

type Answer = components["schemas"]["VerifiedAnswerOut"];
type Example = components["schemas"]["SQLExampleOut"];

afterEach(() => {
  toast.dismiss(); // they are kept outside of the page
  focusManager.setFocused(undefined);
  vi.useRealTimers();
});

const version = (n: number) => `2026-12-23T10:00:${String(n).padStart(2, "0")}.123456Z`;
const base = (id: string) => ({
  id,
  question: `Question ${id}?`,
  status: "pending" as Status,
  approvals: 2,
  edited: false,
  source_message_id: null,
  created_at: version(0),
  updated_at: version(0),
});
const answer = (id: string, more: Partial<Answer> = {}): Answer => ({
  ...base(id),
  answer: `Answer ${id}`,
  outdated: false,
  ...more,
});
const example = (id: string, more: Partial<Example> = {}): Example => ({
  ...base(id),
  sql: `SELECT ${id}`,
  ...more,
});

function problem(status: number, detail?: string) {
  return Response.json({ type: "urn:kbbot:problem:x", status, detail }, { status });
}

/** Behaves like the real review API: statuses, versions, pages. `refuse` answers first. */
function backend({
  answers = [],
  examples = [],
  refuse,
}: {
  answers?: Answer[];
  examples?: Example[];
  refuse?: (call: string) => Response | undefined;
} = {}) {
  const state: Record<string, Item[]> = { "verified-answers": answers, "sql-examples": examples };
  const calls: string[] = [];
  let clock = 1;
  vi.stubGlobal("fetch", async (request: Request) => {
    const url = new URL(request.url);
    const [name = "", id, action] = url.pathname.replace("/api/v1/admin/", "").split("/");
    const text = request.method === "GET" ? "" : await request.text();
    const call = `${request.method} ${[name, id, action].filter(Boolean).join("/")}`;
    calls.push(call + (request.method === "GET" ? url.search : ` ${text}`));
    const refused = refuse?.(call);
    if (refused) return refused;
    const items = state[name]!;
    if (request.method === "GET") {
      const { status, limit, offset } = Object.fromEntries(url.searchParams);
      const found = items.filter((item) => item.status === status);
      const from = Number(offset ?? 0);
      return Response.json({
        items: found.slice(from, from + Number(limit)),
        total: found.length,
      });
    }
    const index = items.findIndex((item) => item.id === id);
    if (index < 0) return problem(404);
    const { updated_at, ...edit } = JSON.parse(text) as Record<string, string>;
    if (updated_at !== items[index]!.updated_at) return problem(409);
    const change =
      action === "approve"
        ? { status: "approved", outdated: false }
        : action === "reject"
          ? { status: "rejected" }
          : { ...edit, edited: true };
    items[index] = { ...items[index]!, ...change, updated_at: version(clock++) } as Item;
    return Response.json(items[index]);
  });
  /** Someone else changes an item. */
  const elsewhere = (id: string, change: Partial<Answer & Example>) => {
    for (const items of Object.values(state)) {
      const index = items.findIndex((item) => item.id === id);
      if (index >= 0)
        items[index] = { ...items[index]!, ...change, updated_at: version(clock++) } as Item;
    }
  };
  const changes = () => calls.filter((call) => !call.startsWith("GET"));
  return { state, calls, changes, elsewhere };
}

function show(
  initial: { answers?: Answer[]; examples?: Example[] } | null = {},
  language: Language = "en",
) {
  const page = <T,>(items: T[] = []) => ({
    items: items.slice(0, KNOWLEDGE_LIMIT),
    total: items.length,
  });
  return render(
    <Providers language={language}>
      <KnowledgeView
        initial={{
          answers: initial ? page(initial.answers) : undefined,
          examples: initial ? page(initial.examples) : undefined,
        }}
      />
    </Providers>,
  );
}

const row = (id: string) =>
  within(screen.getByText(`Question ${id}?`, { selector: "p" }).closest("li")!);
const click = (name: string, scope: Pick<typeof screen, "getByRole"> = screen) =>
  userEvent.click(scope.getByRole("button", { name }));
const showStatus = (name: string) => userEvent.selectOptions(screen.getByLabelText("Show"), name);

describe("the review lists", () => {
  it("shows what the server has loaded, without asking again", async () => {
    const { calls } = backend();
    show({
      answers: [
        answer("a1", { answer: "See <!-- hidden --> ![x](https://evil.test)", approvals: 1 }),
        answer("a2", { outdated: true, edited: true }),
      ],
      examples: [example("e1")],
    });
    // The stored text, with everything that Markdown would leave out.
    expect(row("a1").getByText("See <!-- hidden --> ![x](https://evil.test)")).toBeVisible();
    expect(row("a1").getByText(/Liked by 1 user ·/)).toBeVisible();
    expect(row("a1").queryByText("Outdated")).toBeNull();
    expect(row("a1").queryByText("Edited")).toBeNull();
    expect(row("a2").getByText("Outdated")).toBeVisible();
    expect(row("a2").getByText(/has changed or was deleted/)).toBeVisible();
    expect(row("a2").getByText("Edited")).toBeVisible();
    expect(row("a2").getByText(/Liked by 2 users/)).toBeVisible();

    expect(screen.getByRole("tab", { name: /^Answers 2 waiting for review/ })).toBeVisible();
    await userEvent.click(screen.getByRole("tab", { name: /^SQL examples 1 waiting/ }));
    expect(row("e1").getByText("SELECT e1")).toBeVisible();
    expect(calls).toEqual([]);
  });

  it("filters by status, with the actions that make sense there", async () => {
    const answers = [
      answer("p"),
      answer("ok", { status: "approved" }),
      answer("no", { status: "rejected" }),
    ];
    backend({ answers });
    show({ answers: [answers[0]!] });
    const actions = (id: string) =>
      row(id)
        .getAllByRole("button")
        .map((button) => button.textContent);
    expect(actions("p")).toEqual(["Approve", "Reject", "Edit"]);
    await showStatus("Approved");
    await screen.findByText("Question ok?");
    expect(screen.queryByText("Question p?")).toBeNull();
    expect(actions("ok")).toEqual(["Reject", "Edit"]);
    await showStatus("Rejected");
    await screen.findByText("Question no?");
    expect(actions("no")).toEqual(["Approve", "Edit"]);
  });

  it("asks itself when the server could not, and offers another try", async () => {
    let down = true;
    backend({ answers: [answer("a1")], refuse: () => (down ? problem(503) : undefined) });
    show(null);
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    const alert = await screen.findByRole("alert", {}, { timeout: 4000 });
    expect(alert).toHaveTextContent("The server is not answering right now.");
    down = false;
    await click("Try again");
    expect(await screen.findByText("Question a1?")).toBeVisible();
  });

  it("has pages, and leaves one that has become empty", async () => {
    const answers = Array.from({ length: KNOWLEDGE_LIMIT + 1 }, (_, i) => answer(`n${i}`));
    backend({ answers });
    show({ answers: [...answers] });
    expect(screen.getByText("1–20 of 21")).toBeVisible();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    await click("Next");
    expect(await screen.findByText("Question n20?")).toBeVisible();
    expect(screen.getByText("21–21 of 21")).toBeVisible();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    await click("Reject", row("n20"));
    expect(await screen.findByText("Question n0?")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Next" })).toBeNull();
  });

  it("starts another status on its first page", async () => {
    const many = (status: Status) =>
      Array.from({ length: KNOWLEDGE_LIMIT + 1 }, (_, i) => answer(`${status}${i}`, { status }));
    const waiting = many("pending");
    backend({ answers: [...waiting, ...many("approved")] });
    show({ answers: waiting });
    await click("Next");
    expect(await screen.findByText("21–21 of 21")).toBeVisible();
    await showStatus("Approved");
    expect(await screen.findByText("Question approved0?")).toBeVisible();
    expect(screen.getByText("1–20 of 21")).toBeVisible();
  });

  it("speaks Bangla", () => {
    backend();
    show({}, "bn");
    expect(screen.getByRole("heading", { name: "জ্ঞান পর্যালোচনা" })).toBeVisible();
    expect(screen.getByText("পর্যালোচনার অপেক্ষায় কিছু নেই।")).toBeVisible();
  });
});

describe("a decision", () => {
  it.each([
    ["Approve", "approve", "Approved. The bot uses it from now on."],
    ["Reject", "reject", "Rejected. The bot will not use it."],
  ])("%s sends the version on the screen", async (button, action, message) => {
    const answers = [answer("a1"), answer("a2")];
    const { changes } = backend({ answers });
    show({ answers: [...answers] });
    await click(button, row("a1"));
    expect(await screen.findByText(message)).toBeVisible();
    await waitFor(() => expect(screen.queryByText("Question a1?")).toBeNull());
    expect(changes()).toEqual([
      `POST verified-answers/a1/${action} ${JSON.stringify({ updated_at: version(0) })}`,
    ]);
    expect(screen.getByRole("heading", { name: "Answers: Waiting for review" })).toHaveFocus();
    expect(screen.getByRole("tab", { name: /^Answers 1 waiting/ })).toBeVisible();
  });

  it.each(["Approve", "Reject"])("%s shows a newer text instead", async (button) => {
    const answers = [answer("a1")];
    const { state, elsewhere, changes } = backend({ answers });
    show({ answers: [...answers] });
    elsewhere("a1", { answer: "Newer answer" });
    await click(button, row("a1"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The text has changed");
    expect(row("a1").getByText("Newer answer")).toBeVisible();
    expect(state["verified-answers"]![0]!.status).toBe("pending");

    await click(button, row("a1"));
    await waitFor(() => expect(screen.queryByText("Question a1?")).toBeNull());
    expect(changes()).toHaveLength(2);
  });

  it.each(["decided", "deleted"])("says so when the item was %s elsewhere", async (what) => {
    const answers = [answer("a1"), answer("a2")];
    const { state, elsewhere } = backend({ answers });
    show({ answers: [...answers] });
    if (what === "decided") elsewhere("a1", { status: "rejected" });
    else state["verified-answers"]!.shift();
    await click("Approve", row("a1"));
    expect(await screen.findByText(/^This has been decided or changed elsewhere/)).toBeVisible();
    expect(screen.queryByText("Question a1?")).toBeNull();
    expect(screen.getByText("Question a2?")).toBeVisible();
    expect(screen.getByRole("heading", { name: "Answers: Waiting for review" })).toHaveFocus();
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: /^Answers 1 waiting/ })).toBeVisible(),
    );
  });

  it.each([
    [422, "The query does not run: no such column: nope"],
    [400, "Only SELECT queries are allowed"],
  ])("shows why a query is refused (%i)", async (status, detail) => {
    const examples = [example("e1")];
    backend({
      examples,
      refuse: (call) => (call.startsWith("POST") ? problem(status, detail) : undefined),
    });
    show({ examples: [...examples] });
    await userEvent.click(screen.getByRole("tab", { name: /^SQL examples/ }));
    await click("Approve", row("e1"));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(`This cannot be approved. ${detail}`);
    expect(row("e1").getByRole("button", { name: "Approve" })).toBeEnabled();
  });

  it("does not claim a change when the newest text cannot be loaded", async () => {
    const answers = [answer("a1")];
    let down = false;
    const { elsewhere } = backend({
      answers,
      refuse: (call) => (down && call.startsWith("GET") ? problem(503) : undefined),
    });
    show({ answers: [...answers] });
    elsewhere("a1", { answer: "Newer answer" });
    down = true;
    await click("Approve", row("a1"));
    const alert = await screen.findByRole("alert", {}, { timeout: 4000 });
    expect(alert).toHaveTextContent("The server is not answering right now.");
  });
});

describe("editing", () => {
  const type = async (label: string, value: string) => {
    await userEvent.clear(screen.getByLabelText(label));
    await userEvent.type(screen.getByLabelText(label), value);
  };

  it("saves only what was changed, and stays in the list", async () => {
    const examples = [example("e1"), example("e2")];
    const { changes } = backend({ examples });
    show({ examples: [...examples] });
    await userEvent.click(screen.getByRole("tab", { name: /^SQL examples/ }));
    await click("Edit", row("e1"));
    expect(screen.getByLabelText("SQL query")).toHaveFocus();
    expect(row("e2").getByRole("button", { name: "Edit" })).toBeDisabled();
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await userEvent.clear(screen.getByLabelText("SQL query"));
    expect(save).toBeDisabled();
    await type("SQL query", "SELECT 5");
    await userEvent.click(save);
    expect(await screen.findByText("Saved.")).toBeVisible();
    await waitFor(() => expect(row("e1").getByText("SELECT 5")).toBeVisible());
    expect(row("e1").getByText("Edited")).toBeVisible();
    expect(row("e1").getByRole("button", { name: "Edit" })).toHaveFocus();
    expect(changes()).toEqual([
      `PATCH sql-examples/e1 ${JSON.stringify({ updated_at: version(0), sql: "SELECT 5" })}`,
    ]);
  });

  it("leaves out a query that was not changed", async () => {
    const examples = [example("e1")];
    const { changes } = backend({ examples });
    show({ examples: [...examples] });
    await userEvent.click(screen.getByRole("tab", { name: /^SQL examples/ }));
    await click("Edit", row("e1"));
    await type("Question", "Orders?");
    await click("Save");
    expect(await screen.findByText("Saved.")).toBeVisible();
    expect(changes()).toEqual([
      `PATCH sql-examples/e1 ${JSON.stringify({ updated_at: version(0), question: "Orders?" })}`,
    ]);
  });

  it("can be cancelled", async () => {
    const { calls } = backend();
    show({ answers: [answer("a1")] });
    await click("Edit", row("a1"));
    await type("Answer", "Something else");
    await click("Cancel");
    expect(row("a1").getByText("Answer a1")).toBeVisible();
    expect(row("a1").getByRole("button", { name: "Edit" })).toHaveFocus();
    expect(calls).toEqual([]);
  });

  it("warns that an approved text is used at once", async () => {
    backend({ answers: [answer("ok", { status: "approved" }), answer("p")] });
    show({ answers: [answer("p")] });
    await click("Edit", row("p"));
    expect(screen.queryByText(/as soon as you save it/)).toBeNull();
    await click("Cancel");
    await showStatus("Approved");
    await screen.findByText("Question ok?");
    await click("Edit", row("ok"));
    expect(screen.getByText(/as soon as you save it/)).toBeVisible();
  });

  it("keeps the draft and shows why it was refused", async () => {
    const examples = [example("e1")];
    backend({
      examples,
      refuse: (call) =>
        call.startsWith("PATCH")
          ? problem(422, "The query does not run: no such column: nope")
          : undefined,
    });
    show({ examples: [...examples] });
    await userEvent.click(screen.getByRole("tab", { name: /^SQL examples/ }));
    await click("Edit", row("e1"));
    await type("SQL query", "SELECT nope");
    await click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This cannot be saved. The query does not run: no such column: nope",
    );
    expect(screen.getByLabelText("SQL query")).toHaveValue("SELECT nope");
  });

  it("does not overwrite a newer text unseen", async () => {
    const answers = [answer("a1")];
    const { changes, elsewhere } = backend({ answers });
    show({ answers: [...answers] });
    await click("Edit", row("a1"));
    await type("Question", "My question?");
    elsewhere("a1", { answer: "Newer answer" });
    await click("Save");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("nothing was saved");
    expect(within(alert.parentElement!).getByText("Newer answer")).toBeVisible();
    // The draft stays; the field that was not touched has the new text.
    expect(screen.getByLabelText("Question")).toHaveValue("My question?");
    expect(screen.getByLabelText("Answer")).toHaveValue("Newer answer");

    await click("Save");
    expect(await screen.findByText("Saved.")).toBeVisible();
    expect(changes().at(-1)).toBe(
      `PATCH verified-answers/a1 ${JSON.stringify({ updated_at: version(1), question: "My question?" })}`,
    );
  });

  it("notices a newer text that the list has loaded meanwhile", async () => {
    const answers = [answer("a1")];
    const { calls, elsewhere } = backend({ answers });
    vi.useFakeTimers({ toFake: ["Date"] });
    show({ answers: [...answers] });
    await click("Edit", row("a1"));
    await type("Answer", "My draft");
    elsewhere("a1", { question: "Newer question?", answer: "Newer answer" });
    vi.setSystemTime(Date.now() + 60_000);
    act(() => focusManager.setFocused(true));
    await screen.findByText("Newer question?");
    expect(calls).toHaveLength(2); // both kinds: the counts in the tabs
    await click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("nothing was saved");
    expect(screen.getByText("Newer answer")).toBeVisible();
    expect(screen.getByLabelText("Answer")).toHaveValue("My draft");
  });

  it("keeps the draft when the item leaves the list", async () => {
    const answers = [answer("a1")];
    const { calls, elsewhere } = backend({ answers });
    vi.useFakeTimers({ toFake: ["Date"] });
    show({ answers: [...answers] });
    await click("Edit", row("a1"));
    await type("Answer", "My draft");
    elsewhere("a1", { status: "approved" });
    // Coming back to the window after a while loads the list again.
    vi.setSystemTime(Date.now() + 60_000);
    act(() => focusManager.setFocused(true));
    await waitFor(() => expect(calls.length).toBeGreaterThan(0));
    await waitFor(() => expect(screen.getByRole("tab", { name: "Answers" })).toBeVisible());
    expect(screen.getByLabelText("Answer")).toHaveValue("My draft");
    await click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("Copy your text");
    expect(screen.getByLabelText("Answer")).toHaveValue("My draft");
    await click("Cancel");
    expect(screen.getByText("Nothing is waiting for review.")).toBeVisible();
  });
});
