import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { components } from "@/lib/api/schema";
import type { Language } from "@/lib/i18n/language";

import { WidgetKeysView } from "./widget-keys-view";

type Schemas = components["schemas"];
type Key = Schemas["WidgetKeyOut"];

afterEach(() => void toast.dismiss()); // they are kept outside of the page

const key = (more: Partial<Key> = {}): Key => ({
  id: "k1",
  name: "Shop",
  public_key: "wk_public",
  allowed_origins: ["https://shop.example", "https://www.shop.example"],
  allow_shop_data: false,
  active: true,
  created_at: "v0",
  updated_at: "v0",
  ...more,
});

const problem = (status: number, code: string, detail?: string) =>
  Response.json({ type: `urn:kbbot:problem:${code}`, status, detail }, { status });

/** Behaves like the real endpoints, versions included. `refuse` answers first. */
function backend(items: Key[], refuse?: (method: string) => Response | undefined) {
  const state = { items };
  const sent: [string, unknown][] = [];
  let version = 1;
  const change = (id: string, body: object) => {
    state.items = state.items.map((k) =>
      k.id === id ? { ...k, ...body, updated_at: `v${version++}` } : k,
    );
    return state.items.find((k) => k.id === id)!;
  };
  vi.stubGlobal("fetch", async (request: Request) => {
    const { method } = request;
    if (method === "GET") return refuse?.(method) ?? Response.json({ items: state.items });
    const body = (await request.json()) as Schemas["WidgetKeyPatch"];
    sent.push([method, body]);
    const refused = refuse?.(method);
    if (refused) return refused;
    if (method === "POST") {
      const made = { ...key({ id: "k2", public_key: "wk_new" }), ...body } as Key;
      state.items = [made, ...state.items];
      return Response.json(made, { status: 201 });
    }
    const id = new URL(request.url).pathname.split("/").at(-1)!;
    const { updated_at: seen, ...fields } = body;
    if (seen && seen !== state.items.find((k) => k.id === id)!.updated_at) {
      return problem(409, "conflict");
    }
    return Response.json(change(id, fields));
  });
  return { sent, change };
}

const show = (items: Key[] | undefined, language: Language = "en") =>
  render(
    <Providers language={language}>
      <WidgetKeysView initial={items && { items }} />
    </Providers>,
  );
const button = (name: string) => screen.getByRole("button", { name });
const click = (name: string) => userEvent.click(button(name));
const row = (name: string) => screen.getByRole("heading", { name }).closest("li")!;

describe("the widget keys", () => {
  it("are shown with their sites and the code for the website", async () => {
    backend([]);
    show([key(), key({ id: "k0", name: "Intranet", active: false, allow_shop_data: true })]);
    expect(row("Shop")).toHaveTextContent(
      "ShopOnWebsites: https://shop.example, https://www.shop.example",
    );
    expect(row("Intranet")).toHaveTextContent(/^IntranetOffShop data/);
    const user = userEvent.setup(); // with a clipboard
    const [summary] = screen.getAllByText("Code for the website");
    await user.click(summary!);
    await user.click(within(row("Shop")).getByRole("button", { name: "Copy" }));
    expect(await screen.findByText("Copied.")).toBeVisible();
    const code = `<script src="${window.location.origin}/embed.js" data-key="wk_public" data-lang="en" defer></script>`;
    expect(await navigator.clipboard.readText()).toBe(code);
    expect(within(row("Shop")).getByText(code)).toBeVisible();

    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("no"));
    await user.click(within(row("Shop")).getByRole("button", { name: "Copy" }));
    expect(await screen.findByText(/Copying did not work/)).toBeVisible();
  });

  it("are created without shop data unless asked for", async () => {
    const { sent } = backend([]);
    show([]);
    expect(screen.getByText(/^No keys yet/)).toBeVisible();
    await click("New key");
    expect(screen.getByLabelText("Name")).toHaveFocus();
    await userEvent.type(screen.getByLabelText("Name"), " Blog ");
    expect(button("Create")).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText("Websites"),
      " https://a.example{Enter}{Enter}https://b.example, https://c.example",
    );
    await click("Create");
    expect(await screen.findByRole("heading", { name: "Blog" })).toBeVisible();
    expect(sent).toEqual([
      [
        "POST",
        {
          name: "Blog",
          allowed_origins: ["https://a.example", "https://b.example", "https://c.example"],
          allow_shop_data: false,
        },
      ],
    ]);
    expect(button("New key")).toHaveFocus();
  });

  it("keep what was written when it is refused", async () => {
    backend([], (method) =>
      method === "POST"
        ? problem(422, "validation-failed", "like https://shop.example")
        : undefined,
    );
    show([]);
    await click("New key");
    await userEvent.type(screen.getByLabelText("Name"), "Blog");
    await userEvent.type(screen.getByLabelText("Websites"), "blog.example");
    await userEvent.click(screen.getByLabelText("Allow questions about shop data"));
    await click("Create");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This cannot be saved. like https://shop.example",
    );
    expect(screen.getByLabelText("Websites")).toHaveValue("blog.example");
    expect(screen.getByLabelText("Allow questions about shop data")).toBeChecked();
    await click("Cancel");
    await click("New key");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("change only in what was changed", async () => {
    const { sent } = backend([key()]);
    show([key()]);
    await click("Edit Shop");
    await userEvent.type(screen.getByLabelText("Name"), " 2");
    await click("Save");
    expect(await screen.findByRole("heading", { name: "Shop 2" })).toHaveFocus();
    expect(sent).toEqual([["PATCH", { updated_at: "v0", name: "Shop 2" }]]);

    await click("Edit Shop 2");
    await userEvent.click(screen.getByLabelText("Allow questions about shop data"));
    await userEvent.type(screen.getByLabelText("Websites"), "{Enter}https://new.example");
    await click("Save");
    await waitFor(() => expect(row("Shop 2")).toHaveTextContent("https://new.example"));
    expect(sent[1]![1]).toEqual({
      updated_at: "v1",
      allow_shop_data: true,
      allowed_origins: [...key().allowed_origins, "https://new.example"],
    });
  });

  it("do not get back a site that somebody else has removed", async () => {
    const { sent, change } = backend([key()]);
    show([key()]);
    await click("Edit Shop");
    await userEvent.type(screen.getByLabelText("Websites"), "{Enter}https://new.example");
    change("k1", { allowed_origins: ["https://shop.example"], allow_shop_data: true });
    await click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("nothing was saved");
    expect(screen.getByText("Websites: https://shop.example")).toBeVisible();
    expect(screen.getByText("Shop data", { selector: "p" })).toBeVisible();
    expect((screen.getByLabelText("Websites") as HTMLTextAreaElement).value).toContain("new");
    await click("Save");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(sent[1]![1]).toMatchObject({ updated_at: "v1", allow_shop_data: false });
  });

  it("are turned off after a question, whatever else has changed", async () => {
    const { sent, change } = backend([key()]);
    show([key()]);
    await click("Turn off Shop");
    const dialog = screen.getByRole("alertdialog", { name: "Turn off “Shop”?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(sent).toEqual([]);
    change("k1", { name: "Renamed" });
    await click("Turn off Shop");
    await click("Turn off");
    const heading = await screen.findByRole("heading", { name: "Renamed" });
    expect(row("Renamed")).toHaveTextContent("RenamedOff");
    await waitFor(() => expect(heading).toHaveFocus());
    expect(sent).toEqual([["PATCH", { active: false }]]);
  });

  it("are turned on only as they are on the screen", async () => {
    const off = key({ active: false });
    const { sent, change } = backend([off]);
    show([off]);
    change("k1", { allowed_origins: ["https://other.example"] });
    await click("Turn on Shop");
    expect(await screen.findByRole("alert")).toHaveTextContent("it was not turned on");
    await waitFor(() => expect(row("Shop")).toHaveTextContent("https://other.example"));
    await click("Turn on Shop");
    await waitFor(() => expect(row("Shop")).toHaveTextContent(/^ShopOn/));
    expect(sent.map(([, body]) => body)).toEqual([
      { active: true, updated_at: "v0" },
      { active: true, updated_at: "v1" },
    ]);
    expect(screen.getByRole("heading", { name: "Shop" })).toHaveFocus();
  });

  it("speak Bangla", () => {
    backend([]);
    show([key()], "bn");
    expect(screen.getByRole("heading", { name: "ওয়েবসাইট উইজেট" })).toBeVisible();
    expect(row("Shop")).toHaveTextContent('data-lang="bn"');
  });
});
