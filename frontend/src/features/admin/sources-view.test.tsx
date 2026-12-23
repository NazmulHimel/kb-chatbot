import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { Language } from "@/lib/i18n/language";

import { SourcesView } from "./sources-view";
import { type Job, JOBS_EVERY_MS, type Source, SOURCES_EVERY_MS } from "./use-sources";

// Vitest cannot put a file from the simulated browser into a request ("a Vitest bug", says its
// own error). The form is handed over beside the request; the browser tests send a real one.
const forms = vi.hoisted(() => {
  const forms = new WeakMap<Request, FormData>();
  const Original = globalThis.Request;
  globalThis.Request = class extends Original {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      const form = init?.body instanceof FormData ? init.body : undefined;
      super(input, form ? { ...init, body: null } : init);
      if (form) forms.set(this, form);
    }
  };
  return forms;
});

vi.mock("next/navigation", () => import("../../../tests/next-navigation"));
vi.mock("next/link", () => import("../../../tests/next-link"));
afterEach(() => vi.useRealTimers());

const AT = "2026-12-23T10:00:00Z";

function source(id: string, more: Partial<Source> = {}): Source {
  return {
    id,
    type: "upload",
    name: `${id}.md`,
    uri: null,
    status: "ready",
    created_at: AT,
    updated_at: AT,
    ...more,
  };
}

function job(id: string, more: Partial<Job> = {}): Job {
  const status = more.status ?? "succeeded";
  return {
    id,
    kind: "ingest_upload",
    status,
    finished: status === "succeeded" || status === "failed",
    source_id: null,
    counts: {
      documents_seen: 0,
      documents_ingested: 0,
      documents_skipped: 0,
      documents_failed: 0,
      chunks_written: 0,
    },
    error: null,
    created_at: AT,
    updated_at: AT,
    ...more,
  };
}

type Answer = (request: Request) => Response | Promise<Response>;

/** A backend with these sources and jobs; `routes` answer first (`"POST /sources/url"`). */
function backend({
  sources = [],
  jobs = [],
  routes = {},
}: { sources?: Source[]; jobs?: Job[]; routes?: Record<string, Answer> } = {}) {
  const state = { sources, jobs };
  const calls: string[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const url = new URL(request.url);
    const call = `${request.method} ${url.pathname.replace("/api/v1", "")}`;
    calls.push(
      call + (request.method === "GET" && url.pathname.endsWith("documents") ? url.search : ""),
    );
    if (routes[call]) return routes[call](request);
    if (call === "GET /sources") return Response.json({ items: state.sources });
    if (call === "GET /jobs") return Response.json({ items: state.jobs });
    throw new Error(`Unexpected call: ${call}`);
  });
  const count = (call: string) => calls.filter((c) => c === call).length;
  return { state, calls, count };
}

function problem(status: number, detail?: string, headers: Record<string, string> = {}) {
  return Response.json({ type: "urn:kbbot:problem:x", status, detail }, { status, headers });
}

function show(
  initial: { sources?: Source[]; jobs?: Job[] } | null = {},
  language: Language = "en",
) {
  return render(
    <Providers language={language}>
      <SourcesView
        initialSources={initial ? { items: initial.sources ?? [] } : undefined}
        initialJobs={initial ? { items: initial.jobs ?? [] } : undefined}
      />
    </Providers>,
  );
}

const list = (heading: string) =>
  within(screen.getByRole("heading", { name: heading }).closest("section")!);

describe("the list of sources", () => {
  it("shows what the server has loaded, without asking again", () => {
    const { calls } = backend();
    show({
      sources: [
        source("s1"),
        source("s2", {
          type: "url",
          name: "Returns",
          uri: "https://shop.test/r",
          status: "failed",
        }),
      ],
      jobs: [
        job("j1", { source_id: "s2", kind: "ingest_url", status: "failed", error: "404 there" }),
        job("j0", {
          source_id: "s1",
          counts: { ...job("x").counts, documents_ingested: 1, documents_failed: 2 },
        }),
        job("j2", { kind: "index_schema" }),
        job("j3", { kind: "brand_new_kind" }),
      ],
    });
    const [first, second] = list("All sources").getAllByRole("listitem");
    expect(first).toHaveTextContent("s1.mdFile · ");
    expect(first).toHaveTextContent("Ready");
    expect(second).toHaveTextContent("https://shop.test/r");
    expect(second).toHaveTextContent("404 there");
    expect(second).toHaveTextContent("Failed");

    const [web, file, shop, unknown] = list("Recent jobs").getAllByRole("listitem");
    expect(web).toHaveTextContent("Read a web page: Returns");
    expect(web).not.toHaveTextContent("updated");
    expect(file).toHaveTextContent("Read a file: s1.md");
    expect(file).toHaveTextContent("1 updated, 0 unchanged · 2 failed");
    expect(shop).not.toHaveTextContent("updated");
    expect(unknown).toHaveTextContent("brand_new_kind");
    expect(calls).toEqual([]);
  });

  it("asks itself when the server could not, and offers another try", async () => {
    let down = true;
    const answer = (items: unknown[]) => () => (down ? problem(503) : Response.json({ items }));
    backend({ routes: { "GET /sources": answer([source("s1")]), "GET /jobs": answer([]) } });
    show(null);
    const sources = list("All sources");
    expect(sources.getByRole("status")).toHaveTextContent("Loading…");
    const alert = await sources.findByRole("alert", {}, { timeout: 4000 });
    expect(alert).toHaveTextContent("The server is not answering right now.");
    down = false;
    await userEvent.click(sources.getByRole("button", { name: "Try again" }));
    expect(await sources.findByText("s1.md")).toBeVisible();
  });

  it("speaks Bangla", () => {
    backend();
    show({}, "bn");
    expect(screen.getByRole("heading", { name: "সব উৎস" })).toBeVisible();
    expect(screen.getByText("এখনো কোনো কাজ নেই।")).toBeVisible();
  });
});

describe("following jobs", () => {
  it("looks again while one runs, slower than the call limit, and stops afterwards", async () => {
    vi.useFakeTimers();
    const busy = { jobs: [job("j1", { status: "running", source_id: "s1" })] };
    const { state, count } = backend({ sources: [source("s1", { status: "syncing" })], ...busy });
    show({ sources: [source("s1", { status: "pending" })], ...busy });
    expect(list("All sources").getByText("Waiting")).toBeVisible();
    expect(screen.getByText("Jobs are running.")).toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(list("All sources").getByText("Reading")).toBeVisible();
    const calls = count("GET /jobs") + count("GET /sources");
    expect(calls).toBeGreaterThan(20);
    expect(calls).toBeLessThanOrEqual(30);

    state.jobs = [job("j1", { source_id: "s1" })];
    state.sources = [source("s1")];
    await act(() => vi.advanceTimersByTimeAsync(JOBS_EVERY_MS));
    // At once with the job, not at the next look at the sources.
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(list("All sources").getByText("Ready")).toBeVisible();
    expect(list("Recent jobs").getByText("Done")).toBeVisible();
    expect(screen.queryByText("Jobs are running.")).toBeNull();

    const settled = count("GET /jobs") + count("GET /sources");
    await act(() => vi.advanceTimersByTimeAsync(SOURCES_EVERY_MS * 5));
    expect(count("GET /jobs") + count("GET /sources")).toBe(settled);
  });
});

describe("adding", () => {
  const files = () => screen.getByLabelText("Choose files, or drop them here");

  it("uploads files one after the other and then shows their jobs", async () => {
    const sent: string[] = [];
    let release = () => {};
    const { state } = backend({
      routes: {
        "POST /sources/upload": async (request) => {
          const file = forms.get(request)!.get("file") as File;
          expect(request.headers.has("content-type")).toBe(false); // the browser adds it
          expect(file.size).toBe("text of a.md".length);
          sent.push(file.name);
          await new Promise<void>((resolve) => (release = resolve));
          state.jobs = [job(`j${sent.length}`), ...state.jobs];
          return Response.json({}, { status: 202 });
        },
      },
    });
    show();
    await userEvent.upload(
      files(),
      ["a.md", "b.md"].map((name) => new File([`text of ${name}`], name)),
    );
    const uploads = screen.getByRole("list", { name: "Uploads" });
    await waitFor(() => expect(sent).toEqual(["a.md"]));
    expect(uploads).toHaveTextContent("a.md Uploading…b.md Waiting…");
    release();
    await waitFor(() => expect(sent).toEqual(["a.md", "b.md"]));
    expect(uploads).toHaveTextContent("b.md Uploading…");
    expect(uploads).not.toHaveTextContent("a.md");
    release();
    await waitFor(() => expect(uploads).not.toBeInTheDocument());
    await waitFor(() => expect(list("Recent jobs").getAllByRole("listitem")).toHaveLength(2));
  });

  it("says why a file is refused, and goes on with the next one", async () => {
    let calls = 0;
    backend({
      routes: {
        "POST /sources/upload": () =>
          ++calls === 1
            ? problem(422, "Files of type .exe are not accepted")
            : Response.json({}, { status: 202 }),
      },
    });
    show();
    const area = files().parentElement!;
    expect(fireEvent.dragOver(area)).toBe(false); // prevented: the browser would open the file
    expect(area).toHaveAttribute("data-over");
    const dropped = [new File(["x"], "a.exe"), new File(["x"], "b.md")];
    expect(fireEvent.drop(area, { dataTransfer: { files: dropped } })).toBe(false); // prevented
    expect(area).not.toHaveAttribute("data-over");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "This file cannot be used. Files of type .exe are not accepted",
    );
    await waitFor(() => expect(calls).toBe(2));
    await userEvent.click(screen.getByRole("button", { name: "Remove a.exe from the list" }));
    await waitFor(() => expect(screen.queryByRole("list", { name: "Uploads" })).toBeNull());
  });

  it("waits as long as the backend says when there were too many calls", async () => {
    vi.useFakeTimers();
    let calls = 0;
    backend({
      routes: {
        "POST /sources/upload": () =>
          ++calls === 1
            ? problem(429, "", { "retry-after": "7" })
            : Response.json({}, { status: 202 }),
      },
    });
    show();
    fireEvent.change(files(), { target: { files: [new File(["x"], "a.md")] } });
    await act(() => vi.advanceTimersByTimeAsync(6_900));
    expect(calls).toBe(1);
    expect(screen.getByText("Uploading…")).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(200));
    expect(calls).toBe(2);
    expect(screen.queryByText("Uploading…")).toBeNull();
  });

  it("gives up after a while", async () => {
    vi.useFakeTimers();
    const { count } = backend({ routes: { "POST /sources/upload": () => problem(429) } });
    show();
    fireEvent.change(files(), { target: { files: [new File(["x"], "a.md")] } });
    await act(() => vi.advanceTimersByTimeAsync(120_000));
    expect(count("POST /sources/upload")).toBe(6);
    expect(screen.getByRole("alert")).toHaveTextContent("Too many requests at once.");
  });

  it("adds a web page, and keeps the text if the address is refused", async () => {
    const bodies: unknown[] = [];
    backend({
      routes: {
        "POST /sources/url": async (request) => {
          bodies.push(await request.json());
          return bodies.length === 1
            ? problem(422, "Private address")
            : Response.json({}, { status: 202 });
        },
      },
    });
    show();
    const url = screen.getByLabelText("Web page");
    const add = screen.getByRole("button", { name: "Add page" });
    expect(add).toBeDisabled();
    await userEvent.type(url, " http://10.0.0.1/ {Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This address cannot be used. Private address",
    );
    expect(url).toHaveValue(" http://10.0.0.1/ ");
    expect(url).toHaveAccessibleDescription(/Private address/);
    await userEvent.type(screen.getByLabelText("Name (optional)"), "Returns");
    await userEvent.click(add);
    await waitFor(() => expect(url).toHaveValue(""));
    expect(bodies).toEqual([
      { url: "http://10.0.0.1/", name: null, force: false },
      { url: "http://10.0.0.1/", name: "Returns", force: false },
    ]);
  });
});

describe("resync", () => {
  it.each([
    [[job("j1")], "The resync has started."],
    [[], "There are no web pages and no shop database to resync."],
  ])("says what happens (%#)", async (items, message) => {
    const { count } = backend({
      routes: { "POST /admin/resync": () => Response.json({ items }, { status: 202 }) },
    });
    show();
    await userEvent.click(screen.getByRole("button", { name: "Resync now" }));
    expect(await screen.findByText(message)).toBeVisible();
    expect(count("GET /jobs")).toBe(1);
  });
});

describe("deleting", () => {
  it("asks first, then deletes and leaves the focus on the list", async () => {
    const { state, count } = backend({
      routes: {
        "DELETE /sources/s1": () => {
          state.sources = [];
          return new Response(null, { status: 204 });
        },
      },
    });
    show({ sources: [source("s1")] });
    const button = screen.getByRole("button", { name: "Delete s1.md" });
    await userEvent.click(button);
    const dialog = screen.getByRole("alertdialog", { name: "Delete “s1.md”?" });
    expect(dialog).toHaveAccessibleDescription(/removed from the bot's knowledge/);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(button).toHaveFocus();
    expect(count("DELETE /sources/s1")).toBe(0);

    await userEvent.click(button);
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("No sources yet. Add a file or a web page.")).toBeVisible();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByRole("heading", { name: "All sources" })).toHaveFocus();
  });

  it("stays open if it fails; what is gone already is fine", async () => {
    let status = 503;
    const { state } = backend({
      routes: {
        "DELETE /sources/s1": () => {
          if (status === 404) state.sources = [];
          return problem(status);
        },
      },
    });
    show({ sources: [source("s1")] });
    await userEvent.click(screen.getByRole("button", { name: "Delete s1.md" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The server is not answering");
    status = 404;
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("No sources yet. Add a file or a web page.")).toBeVisible();
  });
});

describe("documents of a source", () => {
  it("are loaded when asked for; only those of a dataset are deleted one by one", async () => {
    const documents = (id: string) => [
      {
        id,
        source_id: "s",
        title: `Title ${id}`,
        uri: "u",
        chunks: 1,
        metadata: {},
        created_at: AT,
        updated_at: AT,
      },
    ];
    const sources = [source("s1"), source("s2", { type: "hf_dataset" })];
    const { calls } = backend({
      sources,
      routes: {
        "GET /documents": (request) =>
          Response.json({
            items: documents(
              new URL(request.url).searchParams.get("source_id") === "s1" ? "d1" : "d2",
            ),
          }),
        "DELETE /documents/d2": () => new Response(null, { status: 204 }),
      },
    });
    show({ sources });
    expect(calls).toEqual([]);

    const toggle = screen.getByRole("button", { name: "Documents of s1.md" });
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText("Title d1")).toBeVisible();
    expect(screen.getByText("1 passage")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Delete Title d1" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Documents of s2.md" }));
    await userEvent.click(await screen.findByRole("button", { name: "Delete Title d2" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(calls).toContain("DELETE /documents/d2"));
    // Also while the list still shows it.
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(calls).toContain("GET /documents?source_id=s1");
  });
});
