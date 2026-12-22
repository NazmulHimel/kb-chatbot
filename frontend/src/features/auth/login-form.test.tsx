import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { Language } from "@/lib/i18n/language";

import { LoginForm } from "./login-form";

const navigation = vi.hoisted(() => ({ goTo: vi.fn(), goToLogin: vi.fn() }));
vi.mock("@/lib/auth/navigation", () => navigation);

beforeEach(() => navigation.goTo.mockClear());

function backend(answer: () => Response | Promise<Response>) {
  const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async () => answer(),
  );
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function problem(status: number, code: string, headers: Record<string, string> = {}) {
  return Response.json(
    { type: `urn:kbbot:problem:${code}`, status },
    { status, headers: { "content-type": "application/problem+json", ...headers } },
  );
}

function showForm(language: Language = "en") {
  render(
    <Providers language={language}>
      <LoginForm next="/chat/c1" />
    </Providers>,
  );
}

async function logIn(email = "ana@example.com", password = "a long pass phrase") {
  await userEvent.type(screen.getByLabelText("E-mail"), email);
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
}

describe("LoginForm", () => {
  it("logs in and loads the page the visitor came from", async () => {
    const fetch = backend(() => Response.json({ user: {} }));
    showForm();
    expect(screen.getByLabelText("E-mail")).toHaveFocus();
    expect(screen.getByLabelText("E-mail")).toHaveAttribute("autocomplete", "username");
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");

    await logIn();

    await waitFor(() => expect(navigation.goTo).toHaveBeenCalledWith("/chat/c1"));
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe("/api/auth/login");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      email: "ana@example.com",
      password: "a long pass phrase",
    });
    // Busy until the next page is there.
    expect(screen.getByRole("button", { name: "Logging in…" })).toBeDisabled();
  });

  it("says that e-mail or password is wrong, without saying which", async () => {
    backend(() => problem(401, "unauthenticated"));
    showForm();
    await logIn();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The e-mail address or password is not correct.",
    );
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Log in" })).toBeEnabled();
    expect(navigation.goTo).not.toHaveBeenCalled();
  });

  it("treats a login the server cannot accept (422) like a wrong one", async () => {
    backend(() => problem(422, "validation-failed"));
    showForm();
    await logIn();
    expect(await screen.findByText(/not correct/)).toHaveRole("alert");
  });

  it.each([
    ["4", "Too many wrong attempts. Please try again in 4 seconds."],
    ["1", "Too many wrong attempts. Please try again in 1 second."],
    ["61", "Too many wrong attempts. Please try again in 2 minutes."],
    ["junk", "Too many wrong attempts. Please try again in 1 second."],
  ])("says how long to wait after too many tries (Retry-After %s)", async (wait, text) => {
    backend(() => problem(429, "rate-limited", { "retry-after": wait }));
    showForm();
    await logIn();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
  });

  it.each([
    [() => problem(502, "backend-unavailable"), "The server is not answering right now."],
    [
      () => Promise.reject(new TypeError("Failed to fetch")),
      "The server cannot be reached. Check your connection",
    ],
    [() => problem(403, "cross-site-request"), "Something went wrong. Please try again."],
  ])("explains other failures", async (answer, text) => {
    backend(answer);
    showForm();
    await logIn();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
  });

  it("clears the last error when trying again", async () => {
    const fetch = backend(() => problem(401, "unauthenticated"));
    showForm();
    await logIn();
    await screen.findByText(/not correct/);

    let finish!: (response: Response) => void;
    fetch.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)));
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(screen.queryByText(/not correct/)).toBeNull();
    finish(Response.json({ user: {} }));
    await waitFor(() => expect(navigation.goTo).toHaveBeenCalled());
  });

  it("speaks Bangla", async () => {
    backend(() => problem(429, "rate-limited", { "retry-after": "120" }));
    showForm("bn");
    await userEvent.type(screen.getByLabelText("ই-মেইল"), "ana@example.com");
    await userEvent.type(screen.getByLabelText("পাসওয়ার্ড"), "pw");
    await userEvent.click(screen.getByRole("button", { name: "লগইন করুন" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "অনেকবার ভুল চেষ্টা হয়েছে। 2 মিনিট পরে আবার চেষ্টা করুন।",
    );
  });
});
