import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, type Page, test } from "@playwright/test";

// The scripted model (backend/tests/e2e_server.py) answers every question with this, citing
// the FAQ entry "Return item". A question with "in detail" gets a long, slow answer.
const ANSWER = "You can return an item within 7 days of delivery";

// The chat user that backend/tests/e2e_server.py creates in its fresh databases.
const EMAIL = "e2e@example.com";
const PASSWORD = "e2e only, not a secret";

async function logIn(page: Page, path = "/chat") {
  await page.goto(path);
  await expect(page).toHaveURL(/\/login\?next=/);
  await page.getByLabel("E-mail").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(new RegExp(`${path.replace(/[/]/g, "\\/")}$`));
}

async function ask(page: Page, question: string) {
  const box = page.getByRole("textbox", { name: "Your question" });
  await box.fill(question);
  await box.press("Enter");
}

test("logs in, comes back to the page it was asked for, and logs out", async ({ page }) => {
  await page.goto("/chat/0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b");
  await expect(page).toHaveURL(/\/login\?next=%2Fchat%2F0190a5b2-/);

  await page.getByLabel("E-mail").fill(EMAIL);
  await page.getByLabel("Password").fill("not the password");
  await page.getByRole("button", { name: "Log in" }).click();
  // Next.js has an alert of its own (the route announcer), so the text finds this one.
  await expect(page.getByText("The e-mail address or password is not correct.")).toHaveRole(
    "alert",
  );

  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/chat\/0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b$/);
  // Not this user's conversation (it does not exist): the page says so.
  await expect(page.getByText("This conversation no longer exists.")).toBeVisible();
  const cookies = await page.context().cookies();
  expect(cookies.find((cookie) => cookie.name === "kbbot_access")?.httpOnly).toBe(true);
  expect(await page.evaluate(() => document.cookie)).not.toContain("kbbot_access");

  // A chat user is not an admin.
  await page.goto("/admin");
  await expect(page.getByText("This page needs an admin login.")).toBeVisible();
  await page.goto("/admin/sources");
  await expect(page.getByText("This page needs an admin login.")).toBeVisible();
  await expect(page.getByText("All sources")).toHaveCount(0);

  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/chat");
  await expect(page).toHaveURL(/\/login\?next=%2Fchat$/);
});

test("pages run under a policy that allows only their own scripts", async ({ page }) => {
  // Collected by the browser itself, before any script of the page runs.
  await page.addInitScript(() => {
    const seen: string[] = [];
    Object.assign(window, { cspViolations: seen });
    document.addEventListener("securitypolicyviolation", (event) => {
      seen.push(`${event.violatedDirective} ${event.blockedURI}`);
    });
  });
  const violations = () =>
    page.evaluate(() => (window as unknown as { cspViolations: string[] }).cspViolations);

  const loginPage = await page.goto("/login");
  const headers = loginPage?.headers() ?? {};
  const policy = headers["content-security-policy"] ?? "";
  const nonce = /'nonce-([^']+)'/.exec(policy)?.[1];
  expect(nonce).toBeTruthy();
  expect(policy).toContain("script-src 'self' 'nonce-");
  expect(policy).not.toContain("unsafe-eval");
  expect(headers["x-frame-options"]).toBe("DENY");
  expect(headers["x-content-type-options"]).toBe("nosniff");
  expect(headers["referrer-policy"]).toBe("strict-origin-when-cross-origin");
  // Next put the nonce on its scripts (the browser hides it from the attribute, not the property).
  const nonces = await page
    .locator("script")
    .evaluateAll((scripts) => scripts.map((script) => (script as HTMLScriptElement).nonce));
  expect(nonces.length).toBeGreaterThan(0);
  expect(new Set(nonces)).toEqual(new Set([nonce]));

  // The scripts work: logging in, asking and the streamed answer.
  await page.getByLabel("E-mail").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await ask(page, "Can I return a present?");
  await expect(page.getByRole("main").getByText(ANSWER)).toBeVisible();
  expect(await violations()).toEqual([]);

  // Another page view, another nonce.
  const again = await page.goto("/chat");
  expect(again?.headers()["content-security-policy"]).not.toContain(`'nonce-${nonce}'`);
  expect(await violations()).toEqual([]);
});

test("asks a question and gets an answer with its source", async ({ page }) => {
  await logIn(page);
  await ask(page, "How can I return an item?");

  const main = page.getByRole("main");
  await expect(main.getByText(ANSWER)).toBeVisible();
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/);
  const conversations = page.getByRole("navigation", { name: "Conversations" });
  await expect(
    conversations.getByRole("link", { name: "How can I return an item?" }),
  ).toHaveAttribute("aria-current", "page");

  await main.getByRole("button", { name: "Source 1: Return item" }).first().click();
  await expect(page.getByRole("dialog")).toContainText("Bring the receipt");
});

test("stops an answer, and the conversation keeps what was written", async ({ page }) => {
  await logIn(page);
  await ask(page, "Explain returns in detail");
  const main = page.getByRole("main");
  await expect(main.getByText(/Part 3 of a long answer/)).toBeVisible();

  await page.getByRole("button", { name: "Stop" }).click();

  await expect(main.getByText("Stopped before the end.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible();
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/);
  await page.reload();
  await expect(main.getByText("Stopped before the end.")).toBeVisible();
  await expect(main.getByText(/Part 3 of a long answer/)).toBeVisible();
  await expect(main.getByText(/Part 299/)).toHaveCount(0);
});

test("records a vote, which the reopened conversation still shows", async ({ page }) => {
  await logIn(page);
  await ask(page, "Which payment methods can I use?");
  const helpful = page.getByRole("button", { name: "Helpful", exact: true });
  await helpful.click();
  await page.getByRole("button", { name: "Add a comment" }).click();
  await page.getByRole("textbox", { name: "Comment (optional)" }).fill("Clear");
  await page
    .locator("form")
    .filter({ hasText: "Comment" })
    .getByRole("button", { name: "Send" })
    .click();
  await expect(page.getByText("Thank you for your feedback.")).toBeVisible();

  await page.getByRole("link", { name: "New chat" }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await page
    .getByRole("navigation", { name: "Conversations" })
    .getByRole("link", { name: "Which payment methods can I use?" })
    .click();

  await expect(page.getByRole("main").getByText(ANSWER)).toBeVisible();
  await expect(helpful).toHaveAttribute("aria-pressed", "true");
});

// The widget key `backend/tests/e2e_server.py` creates; it allows only http://localhost:3299.
const WIDGET_KEY = "wk_e2e_demo_widget_key";

/** The demo page with the widget, as `site` would serve it, loading the script from the chat. */
async function serveDemo(page: Page, site: string, baseURL: string | undefined) {
  // The demo page on a site of its own (`localhost` is another site than `127.0.0.1`). The
  // browser asks before a page it did not load from this PC reaches this PC; a real site loads
  // the script from the chat's public address, where nobody is asked.
  await page.context().grantPermissions(["local-network-access"]);
  const demo = readFileSync(join(process.cwd(), "public", "widget-demo.html"), "utf8")
    .replace('src="/embed.js"', `src="${baseURL}/embed.js"`)
    .replace(/data-key="[^"]*"/, `data-key="${WIDGET_KEY}"`);
  expect(demo).toContain(WIDGET_KEY);
  await page.route(site, (route) => route.fulfill({ contentType: "text/html", body: demo }));
  await page.goto(site);
}

// Widget visitors are not logged in: the widget gets a visitor token for its key.
test("the widget on another site: asks, closes, and keeps the conversation for the next visit", async ({
  page,
  baseURL,
}) => {
  await serveDemo(page, "http://localhost:3299/", baseURL);

  // Neither side changes the other's look.
  const bubble = page.getByRole("button", { name: "Open the chat" });
  await expect(bubble).toBeVisible();
  const look = (selector: string) =>
    page.locator(selector).evaluate((element) => {
      const style = getComputedStyle(element);
      return [style.backgroundColor, style.width, style.borderTopStyle, style.fontFamily];
    });
  expect((await look("#page-button")).slice(0, 1)).toEqual(["rgb(0, 255, 0)"]);
  expect((await look("#page-button"))[2]).toBe("dotted");
  expect(await bubble.evaluate((element) => getComputedStyle(element).backgroundColor)).toBe(
    "rgb(24, 24, 27)",
  );
  expect(await bubble.evaluate((element) => getComputedStyle(element).width)).toBe("56px");
  expect(await bubble.evaluate((element) => getComputedStyle(element).borderTopStyle)).toBe("none");

  await bubble.click();
  const chat = page.frameLocator('iframe[title="Chat"]');
  const box = chat.getByRole("textbox", { name: "Your question" });
  await expect(box).toBeFocused();
  await box.fill("How can I return an item?");
  await box.press("Enter");
  await expect(chat.getByRole("main").getByText(ANSWER)).toBeVisible();
  const font = await box.evaluate((element) => getComputedStyle(element).fontFamily);
  expect(font).not.toContain("Comic Sans");

  await chat.getByRole("button", { name: "Close the chat" }).click();
  const closed = page.getByRole("button", { name: "Open the chat" });
  await expect(closed).toBeFocused();
  await expect(page.locator('iframe[title="Chat"]')).toBeHidden();

  await page.reload();
  await page.getByRole("button", { name: "Open the chat" }).click();
  await expect(chat.getByRole("main").getByText("How can I return an item?")).toBeVisible();
  await expect(chat.getByRole("main").getByText(ANSWER)).toBeVisible();
});

test("the widget is not shown on a site its key does not allow", async ({ page, baseURL }) => {
  const widgetPage = page.waitForResponse((response) => response.url().includes("/widget?"));
  await serveDemo(page, "http://localhost:3298/", baseURL);
  await page.getByRole("button", { name: "Open the chat" }).click();

  // The browser refuses to show the chat in the frame: the policy names only the key's site.
  const response = await widgetPage;
  const policy = response.headers()["content-security-policy"];
  expect(policy).toContain("; frame-ancestors http://localhost:3299");
  expect(policy?.match(/frame-ancestors/g)).toHaveLength(1);
  expect(response.headers()["x-frame-options"]).toBeUndefined();
  const frame = page.frame({ url: /\/widget\?/ });
  await expect.poll(() => frame?.url() ?? null).toBeNull();
  await expect(
    page.frameLocator('iframe[title="Chat"]').getByRole("textbox", { name: "Your question" }),
  ).toHaveCount(0);
});

test("the widget page lets no site show it without a valid key", async ({ request }) => {
  for (const key of ["", "wk_unknown_unknown_key", "not-a-key"]) {
    const response = await request.get(`/widget?key=${key}`);
    expect(response.headers()["content-security-policy"]).toContain("frame-ancestors 'none'");
  }
});
