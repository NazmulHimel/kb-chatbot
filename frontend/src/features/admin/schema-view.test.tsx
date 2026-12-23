import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { focusManager } from "@tanstack/react-query";
import { toast } from "sonner";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { components } from "@/lib/api/schema";
import type { Language } from "@/lib/i18n/language";

import { navigate } from "../../../tests/next-navigation";
import { SchemaView } from "./schema-view";
import { TableView } from "./table-view";

vi.mock("next/navigation", () => import("../../../tests/next-navigation"));
vi.mock("next/link", () => import("../../../tests/next-link"));

type Schemas = components["schemas"];
type Card = Schemas["TableCardOut"];
type Column = Schemas["ColumnCardOut"];

afterEach(() => {
  toast.dismiss(); // they are kept outside of the page
  focusManager.setFocused(undefined);
  vi.useRealTimers();
});

const column = (name: string, more: Partial<Column> = {}): Column => ({
  name,
  type: "TEXT",
  primary_key: false,
  description: null,
  note: null,
  annotation: null,
  references: null,
  samples: [],
  sensitive: false,
  ...more,
});
const orders = (more: Partial<Card> = {}): Card => ({
  name: "orders",
  description: null,
  note: "one row per order",
  annotation: null,
  columns: [
    column("id", { type: "INTEGER", primary_key: true }),
    column("customer_id", { type: "INTEGER", references: "customers.id" }),
    column("status", { note: "pending|shipped", samples: ["shipped", "pending"] }),
    column("phone", { sensitive: true, annotation: "Of the buyer" }),
  ],
  text: "Table: orders",
  version: "v0",
  ...more,
});

function problem(status: number, code: string, detail?: string) {
  return Response.json({ type: `urn:kbbot:problem:${code}`, status, detail }, { status });
}

type Body = Schemas["TableAnnotationIn"];

/** Behaves like the real catalog: complete replacement, versions. `refuse` answers first. */
function backend(card: Card = orders(), refuse?: (call: string) => Response | undefined) {
  const state = { card };
  const calls: string[] = [];
  const saves: Body[] = [];
  let version = 1;
  const replace = ({ description, columns }: Body) => {
    state.card = {
      ...state.card,
      annotation: description ?? null,
      columns: state.card.columns.map((c) => ({ ...c, annotation: columns?.[c.name] ?? null })),
      text: `Table: orders, ${description}`,
      version: `v${version++}`,
    };
  };
  vi.stubGlobal("fetch", async (request: Request) => {
    const call = `${request.method} ${new URL(request.url).pathname.replace("/api/v1/admin", "")}`;
    calls.push(call);
    const refused = refuse?.(call);
    if (refused) return refused;
    if (call === "PUT /schema/tables/orders") {
      const body = (await request.json()) as Body;
      saves.push(body);
      if (body.version !== state.card.version) return problem(409, "conflict");
      replace(body);
      return Response.json(state.card);
    }
    if (call === "GET /schema/tables/orders") return Response.json(state.card);
    if (call === "GET /schema/tables") return Response.json({ items: [] });
    throw new Error(`Unexpected call: ${call}`);
  });
  return { state, calls, saves, elsewhere: replace };
}

function show(view: React.ReactNode, language: Language = "en") {
  return render(<Providers language={language}>{view}</Providers>);
}
const showTable = (initial: Card | undefined = orders()) =>
  show(<TableView name="orders" initial={initial} />);

const field = (name: string) => screen.getByLabelText(name);
const button = (name: string) => screen.getByRole("button", { name });
const row = (name: string) => within(screen.getByRole("heading", { name }).closest("li")!);

describe("the list of tables", () => {
  it("shows what the server has loaded, without asking again", () => {
    const { calls } = backend();
    const items = [
      { name: "orders", description: "Customer orders", columns: 9, annotated: 2 },
      { name: "odd name/1", description: null, columns: 1, annotated: 0 },
    ];
    show(<SchemaView initial={{ items }} />);
    const [first, second] = screen.getAllByRole("listitem");
    expect(first).toHaveTextContent("ordersCustomer orders9 columns · 2 described by an admin");
    expect(second).toHaveTextContent(/No description1 column$/);
    expect(within(first!).getByRole("link")).toHaveAttribute("href", "/admin/schema/orders");
    expect(within(second!).getByRole("link")).toHaveAttribute(
      "href",
      "/admin/schema/odd%20name%2F1",
    );
    expect(calls).toEqual([]);
  });

  it("says what is missing when there is no shop database", async () => {
    backend(orders(), () => problem(503, "service-unavailable", "Run scripts/seed_shop_db.py"));
    show(<SchemaView initial={undefined} />);
    expect(await screen.findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent(
      "The server cannot do this right now. Run scripts/seed_shop_db.py",
    );
  });

  it("speaks Bangla", () => {
    backend();
    show(<SchemaView initial={{ items: [] }} />, "bn");
    expect(screen.getByRole("heading", { name: "দোকানের টেবিল" })).toBeVisible();
  });
});

describe("a table", () => {
  it("shows its columns and what the bot reads", () => {
    const { calls } = backend();
    showTable();
    expect(row("id").getByText("Key")).toBeVisible();
    expect(row("customer_id").getByText("Points to customers.id")).toBeVisible();
    expect(row("status").getByText("shipped, pending")).toBeVisible();
    expect(field("Description of status")).toHaveAccessibleDescription(
      "Used if this is empty: pending|shipped",
    );
    expect(row("status").queryByText("Personal data")).toBeNull();
    expect(row("phone").getByText("Personal data")).toBeVisible();
    expect(row("phone").getByText("The bot cannot read this column.")).toBeVisible();
    expect(field("Description of phone")).toHaveValue("Of the buyer");
    expect(field("Description of the table")).toHaveAccessibleDescription(/one row per order/);
    expect(screen.getByText("Table: orders")).toBeInTheDocument();
    expect(button("Save")).toBeDisabled();
    expect(button("Discard changes")).toBeDisabled();
    expect(calls).toEqual([]);
  });

  it("says so when it does not exist", async () => {
    backend(orders(), () => problem(404, "not-found"));
    show(<TableView name="orders" initial={undefined} />);
    expect(await screen.findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent(
      "This does not exist, or no longer.",
    );
  });

  it("saves the complete set of descriptions", async () => {
    const { saves } = backend();
    showTable();
    await userEvent.type(field("Description of the table"), " Customer{Enter} orders ");
    await userEvent.clear(field("Description of phone"));
    await userEvent.type(field("Description of status"), "Where it is");
    expect(screen.getByRole("status")).toHaveTextContent("You have unsaved changes.");
    await userEvent.click(button("Save"));
    expect(await screen.findByText(/^Saved\./)).toBeVisible();
    expect(saves).toEqual([
      {
        version: "v0",
        description: "Customer orders",
        columns: { id: null, customer_id: null, status: "Where it is", phone: null },
      },
    ]);
    expect(field("Description of the table")).toHaveValue("Customer orders");
    expect(screen.getByText("Table: orders, Customer orders")).toBeInTheDocument();
    expect(button("Save")).toBeDisabled();
    expect(screen.getByRole("heading", { name: "orders" })).toHaveFocus();

    // The next change goes with the new version, and keeps what is saved.
    await userEvent.type(field("Description of id"), "Number");
    await userEvent.click(button("Save"));
    await waitFor(() => expect(saves).toHaveLength(2));
    expect(saves[1]).toEqual({
      version: "v1",
      description: "Customer orders",
      columns: { id: "Number", customer_id: null, status: "Where it is", phone: null },
    });
  });

  it("does not count a text that is the same as before", async () => {
    backend();
    showTable();
    await userEvent.type(field("Description of phone"), "s ");
    expect(button("Save")).toBeEnabled();
    await userEvent.type(field("Description of phone"), "{Backspace}{Backspace}");
    expect(button("Save")).toBeDisabled();
    await userEvent.type(field("Description of phone"), "x");
    await userEvent.click(button("Discard changes"));
    expect(field("Description of phone")).toHaveValue("Of the buyer");
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("keeps what was written when saving fails", async () => {
    backend(orders(), (call) =>
      call.startsWith("PUT")
        ? problem(503, "service-unavailable", "The local models are not installed.")
        : undefined,
    );
    showTable();
    await userEvent.type(field("Description of status"), "Mine");
    await userEvent.click(button("Save"));
    expect(await screen.findByRole("alert")).toHaveTextContent("models are not installed.");
    expect(field("Description of status")).toHaveValue("Mine");
    await userEvent.click(button("Discard changes"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("does not undo what somebody else has saved", async () => {
    const { saves, elsewhere } = backend();
    showTable();
    await userEvent.type(field("Description of status"), "Mine");
    await userEvent.type(field("Description of phone"), "!");
    elsewhere({ description: "Theirs", columns: { status: "Theirs too" } });
    await userEvent.click(button("Save"));
    expect(await screen.findByRole("alert")).toHaveTextContent("nothing was saved");
    expect(field("Description of the table")).toHaveValue("Theirs");
    expect(field("Description of status")).toHaveValue("Mine");
    expect(field("Description of status")).toHaveAccessibleDescription(/Theirs too/);
    expect(row("phone").getByText(/has removed this description/)).toBeVisible();
    expect(screen.queryByText(/^Saved\./)).toBeNull();

    await userEvent.click(button("Save"));
    expect(await screen.findByText(/^Saved\./)).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(saves[1]).toEqual({
      version: "v1",
      description: "Theirs",
      columns: { id: null, customer_id: null, status: "Mine", phone: "Of the buyer!" },
    });
  });

  it("asks again before it replaces a text the page has loaded meanwhile", async () => {
    const { saves, elsewhere } = backend();
    vi.useFakeTimers({ toFake: ["Date"] });
    showTable();
    await userEvent.type(field("Description of status"), "Mine");
    elsewhere({ description: null, columns: { status: "Theirs" } });
    vi.setSystemTime(Date.now() + 60_000);
    act(() => focusManager.setFocused(true));
    expect(await screen.findByText("Theirs")).toBeVisible();
    await userEvent.type(field("Description of status"), "!");
    expect(screen.getByText("Theirs")).toBeVisible();
    await userEvent.click(button("Save"));
    expect(await screen.findByRole("alert")).toHaveTextContent("nothing was saved");
    expect(saves[0]!.version).toBe("v0");
  });
});

describe("leaving with unsaved changes", () => {
  const unload = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };

  it("asks first", async () => {
    backend();
    navigate("/admin/schema/orders");
    showTable();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    expect(unload()).toBe(false);
    await userEvent.type(field("Description of status"), "Mine");
    expect(unload()).toBe(true);
    await userEvent.click(screen.getByRole("link", { name: "All tables" }));
    expect(confirm).toHaveBeenCalledWith("Leave this page? Your changes have not been saved.");
    expect(window.location.pathname).toBe("/admin/schema/orders");
    // Nor does the browser follow the link by itself.
    expect(fireEvent.click(screen.getByRole("link", { name: "All tables" }))).toBe(false);
    confirm.mockReturnValue(true);
    await userEvent.click(screen.getByRole("link", { name: "All tables" }));
    expect(window.location.pathname).toBe("/admin/schema");
  });

  it("does not ask without changes", async () => {
    backend();
    navigate("/admin/schema/orders");
    showTable();
    const confirm = vi.spyOn(window, "confirm");
    await userEvent.type(field("Description of status"), "Mine");
    await userEvent.click(button("Discard changes"));
    expect(unload()).toBe(false);
    await userEvent.click(screen.getByRole("link", { name: "All tables" }));
    expect(confirm).not.toHaveBeenCalled();
    expect(window.location.pathname).toBe("/admin/schema");
  });
});
