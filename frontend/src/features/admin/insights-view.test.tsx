import { focusManager } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { components } from "@/lib/api/schema";
import type { Language } from "@/lib/i18n/language";

import { InsightsView } from "./insights-view";

type Schemas = components["schemas"];
type Stats = Schemas["StatsOut"];
type Report = Schemas["GapReportOut"];
type Topic = Schemas["GapTopicOut"];

afterEach(() => {
  focusManager.setFocused(undefined);
  vi.useRealTimers();
});

const stats = (more: Partial<Stats> = {}): Stats => ({
  since: "2026-12-17T10:00:00Z",
  questions: 1234,
  conversations: 56,
  outcomes: { answered: 150, unknown: 30, refused: 10, stopped: 6, failed: 4 },
  thumbs_up: 9,
  thumbs_down: 3,
  routes: [
    { route: "rag", count: 120 },
    { route: "sql", count: 40 },
    { route: "hybrid", count: 0 },
    { route: "chitchat", count: 30 },
  ],
  steps: [
    { step: "route", count: 180, average_ms: 456, p95_ms: 901.5 },
    { step: "new_step", count: 7, average_ms: 1000, p95_ms: 2000 },
    { step: "total", count: 180, average_ms: 3210, p95_ms: 12345 },
  ],
  prompt_tokens: 20000,
  completion_tokens: 3456,
  llm_calls: 400,
  ...more,
});
const nothing = stats({
  questions: 0,
  conversations: 0,
  outcomes: { answered: 0, unknown: 0, refused: 0, stopped: 0, failed: 0 },
  thumbs_up: 0,
  thumbs_down: 0,
  routes: [{ route: "rag", count: 0 }],
  steps: [],
  prompt_tokens: 0,
  completion_tokens: 0,
  llm_calls: 0,
});

const topic = (question: string, more: Partial<Topic> = {}): Topic => ({
  question,
  examples: [],
  count: 5,
  conversations: 3,
  unanswered: 4,
  disliked: 2,
  last_asked_at: "2026-12-20T10:00:00Z",
  ...more,
});
const report = (topics: Topic[], more: Partial<Report> = {}): Report => ({
  since: "2026-12-17T10:00:00Z",
  questions: 20,
  skipped: 0,
  total_topics: topics.length,
  topics,
  ...more,
});

type Answer = Response | Promise<Response>;

/** `answers` get the days and return the response of each endpoint. */
function backend(answers: { stats?: (days: number) => Answer; gaps?: (days: number) => Answer }) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const { pathname, searchParams } = new URL(request.url);
    const days = Number(searchParams.get("days"));
    calls.push(`${pathname.replace("/api/v1/admin/", "")} ${days}`);
    if (pathname.endsWith("/stats")) return answers.stats?.(days) ?? Response.json(stats());
    return answers.gaps?.(days) ?? Response.json(report([]));
  });
  return calls;
}

function show(initial: Stats | undefined = stats(), language: Language = "en") {
  return render(
    <Providers language={language}>
      <InsightsView initial={initial} />
    </Providers>,
  );
}

const region = (name: string) => screen.getByRole("region", { name });
/** The value and detail of a tile. */
const tile = (label: string) =>
  within(screen.getByText(label, { selector: "dt" }).parentElement!)
    .getAllByRole("definition")
    .map((e) => e.textContent);
const tableOf = (name: string) =>
  within(region(name))
    .getAllByRole("row", { hidden: true })
    .map((row) => [...row.children].map((cell) => cell.textContent));
const choose = (period: string) => userEvent.selectOptions(screen.getByLabelText("Period"), period);

describe("the numbers", () => {
  it("come with the page; only the gap report is asked for", async () => {
    const calls = backend({});
    show();
    expect(tile("Questions")).toEqual(["1,234", "in 56 conversations"]);
    expect(tile("Answered “I don't know”")).toEqual(["15%", "30 of 200 answers"]);
    expect(tile("Rated helpful")).toEqual(["75%", "9 helpful, 3 not helpful"]);
    expect(tile("Tokens used")).toEqual(["23,456", "in 400 calls to the language model"]);
    expect(await screen.findByText("No such questions in this period.")).toBeVisible();
    expect(within(region("What the bot does not know yet")).queryByRole("status")).toBeNull();
    expect(calls).toEqual(["gap-report 7"]);
  });

  it("are also in a table under each chart", () => {
    backend({});
    show();
    expect(tableOf("How answers ended")).toEqual([
      ["Result", "Answers", "Share"],
      ["Answered", "150", "75%"],
      ["“I don't know”", "30", "15%"],
      ["Refused", "10", "5%"],
      ["Stopped by the user", "6", "3%"],
      ["Broken off", "4", "2%"],
    ]);
    expect(tableOf("Where answers came from")).toEqual([
      ["Source", "Answers", "Share"],
      ["Documents", "120", "63%"],
      ["Shop data", "40", "21%"],
      ["Documents and shop data", "0", "0%"],
      ["Small talk", "30", "16%"],
    ]);
    expect(tableOf("Time per step")).toEqual([
      ["Step", "Average", "95% were at least this fast", "Answers"],
      ["Choose the source", "0.46 sec", "0.9 sec", "180"],
      ["new_step", "1 sec", "2 sec", "7"],
      ["Whole answer", "3.2 sec", "12.3 sec", "180"],
    ]);
    const table = within(region("Time per step")).getByRole("table", { hidden: true });
    expect(table).toHaveAccessibleName("Time per step");
    expect(table).not.toBeVisible(); // until it is opened
  });

  it("are drawn as bars", () => {
    backend({});
    show();
    const bars = (name: string) =>
      [...region(name).querySelectorAll(".recharts-bar")].map(
        (bar) => bar.querySelectorAll(".recharts-bar-rectangle path").length,
      );
    expect(bars("How answers ended")).toEqual([5]);
    expect(bars("Time per step")).toEqual([3, 3]);
    const labels = region("How answers ended").querySelectorAll(".recharts-label-list text");
    expect([...labels].map((label) => label.textContent)).toEqual(["150", "30", "10", "6", "4"]);
    expect(region("Time per step").querySelector(".recharts-label-list")).toBeNull();
    const [average, p95] = [...region("Time per step").querySelectorAll(".recharts-bar")].map(
      (bar) => Number(bar.querySelector("path")!.getAttribute("width")),
    );
    expect(p95! / average!).toBeCloseTo(901.5 / 456, 1);
    // Two kinds of bars need a legend, one kind does not.
    expect(within(region("Time per step")).getAllByRole("listitem")).toHaveLength(2);
    expect(within(region("How answers ended")).queryByRole("listitem")).toBeNull();
    expect(
      screen.getByLabelText("Chart: Time per step. The table below has the same numbers."),
    ).toHaveAttribute("tabindex", "0");
  });

  it("can be read with the keyboard", async () => {
    backend({});
    show();
    const steps = region("Time per step");
    act(() =>
      within(steps)
        .getByLabelText(/^Chart/)
        .focus(),
    );
    await waitFor(() =>
      expect(steps.querySelector(".recharts-tooltip-wrapper")).toHaveTextContent(
        "Choose the source0.46 secAverage0.9 sec95% were at least this fast180Answers",
      ),
    );
  });

  it("show no share of nothing, and no empty charts", () => {
    backend({});
    show(nothing);
    expect(tile("Answered “I don't know”")).toEqual(["–", "0 of 0 answers"]);
    expect(tile("Rated helpful")[0]).toBe("–");
    expect(screen.getAllByText("Nothing in this period.")).toHaveLength(3);
    expect(document.querySelector(".recharts-surface")).toBeNull();
    expect(screen.queryByRole("table", { hidden: true })).toBeNull();
  });

  it("do not round a small share to nothing", () => {
    backend({});
    show(stats({ outcomes: { answered: 244, unknown: 1, refused: 0, stopped: 0, failed: 0 } }));
    expect(tile("Answered “I don't know”")[0]).toBe("0.4%");
    expect(tableOf("How answers ended")[3]).toEqual(["Refused", "0", "0%"]);
  });

  it("use the language of the reader", () => {
    backend({});
    show(stats(), "bn");
    expect(tile("প্রশ্ন")).toEqual(["১,২৩৪", "৫৬টি কথোপকথনে"]);
    expect(tile("সহায়ক বলা হয়েছে")[0]).toBe("৭৫%");
  });
});

describe("another period", () => {
  it("keeps the old numbers, marked, until the new ones are here", async () => {
    let answer: (response: Response) => void = () => {};
    const calls = backend({ stats: () => new Promise((resolve) => (answer = resolve)) });
    show();
    const busy = () => screen.getByText("Questions").closest("[aria-busy]");
    expect(busy()).toHaveAttribute("aria-busy", "false");
    await choose("Last 30 days");
    expect(busy()).toHaveAttribute("aria-busy", "true");
    expect(busy()).toHaveClass("opacity-50");
    expect(tile("Questions")[0]).toBe("1,234");
    await act(async () => answer(Response.json(stats({ questions: 5000, conversations: 1 }))));
    await waitFor(() => expect(tile("Questions")).toEqual(["5,000", "in 1 conversation"]));
    expect(busy()).toHaveAttribute("aria-busy", "false");
    expect(calls.toSorted()).toEqual(["gap-report 30", "gap-report 7", "stats 30"]);
  });

  it("does not show the numbers of the old one if it fails", async () => {
    backend({ stats: () => new Response(null, { status: 502 }) });
    show();
    await choose("Last 24 hours");
    expect(await screen.findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent(
      "The server is not answering right now.",
    );
    expect(screen.queryByText("1,234")).toBeNull();
  });

  it("does not show the topics of the old one", async () => {
    backend({
      gaps: (days) =>
        days === 7 ? Response.json(report([topic("Old?")])) : new Promise<Response>(() => {}),
    });
    show();
    expect(await screen.findByText("Old?")).toBeVisible();
    await choose("Last 90 days");
    expect(screen.queryByText("Old?")).toBeNull();
    expect(screen.getByText(/This can take a minute/)).toBeVisible();
  });
});

describe("what the bot does not know", () => {
  const gaps = () => region("What the bot does not know yet");

  it("shows each topic with its counts and other wordings", async () => {
    const topics = [
      topic("Do you ship abroad?", { examples: ["Shipping to India?"] }),
      topic("Gift cards?", { count: 1, conversations: 1, unanswered: 0, disliked: 1 }),
      topic("Opening hours?", { count: 2, conversations: 1, unanswered: 2, disliked: 0 }),
    ];
    backend({ gaps: () => Response.json(report(topics)) });
    show();
    await screen.findByText("Do you ship abroad?");
    const [first, second, third] = [...gaps().querySelectorAll("ol > li")];
    expect(first).toHaveTextContent(
      /Asked 5 times in 3 conversations · 4 without an answer · 2 rated not helpful · last .*2026/,
    );
    expect(second).toHaveTextContent(/Asked once in 1 conversation · 1 rated not helpful · last/);
    expect(third).toHaveTextContent(/Asked 2 times in 1 conversation · 2 without an answer · last/);
    expect(within(first as HTMLElement).getByText("Shipping to India?")).not.toBeVisible();
    fireEvent.click(within(gaps()).getByText("Other wordings")); // only the first has some
    expect(second!.querySelector("details")).toBeNull();
    expect(screen.queryByText(/This can take a minute/)).toBeNull();
    expect(within(gaps()).getByRole("status")).toHaveTextContent(/^3 of 3 topics\.$/);
    expect(within(gaps()).queryByRole("button")).toBeNull();
  });

  it("starts with ten topics, and says what is left out", async () => {
    const topics = Array.from({ length: 12 }, (_, i) => topic(`Topic ${i}?`));
    backend({ gaps: () => Response.json(report(topics, { total_topics: 60, skipped: 8 })) });
    show();
    await screen.findByText("Topic 9?");
    const status = within(gaps()).getByRole("status");
    expect(screen.queryByText("Topic 10?")).toBeNull();
    expect(status).toHaveTextContent(
      "10 of 60 topics. Questions left out because there were too many to compare: 8.",
    );
    await userEvent.click(screen.getByRole("button", { name: "Show more topics" }));
    expect(screen.getByText("Topic 11?")).toBeVisible();
    expect(status).toHaveTextContent("12 of 60 topics.");
    expect(screen.getByRole("button", { name: "Show fewer topics" })).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Show fewer topics" }));
    expect(screen.queryByText("Topic 10?")).toBeNull();
  });

  it("is not made again at each look at the page, the numbers are", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const calls = backend({});
    show();
    await screen.findByText("No such questions in this period.");
    vi.setSystemTime(Date.now() + 60_000);
    act(() => focusManager.setFocused(false));
    act(() => focusManager.setFocused(true));
    await waitFor(() => expect(calls).toEqual(["gap-report 7", "stats 7"]));
  });

  it("says why it is missing, and leaves the numbers alone", async () => {
    backend({
      gaps: () =>
        Response.json(
          {
            type: "urn:kbbot:problem:service-unavailable",
            status: 503,
            detail: "The model is not here",
          },
          { status: 503 },
        ),
    });
    show();
    expect(await within(gaps()).findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent(
      "The server cannot do this right now. The model is not here",
    );
    expect(tile("Questions")[0]).toBe("1,234");
  });
});
