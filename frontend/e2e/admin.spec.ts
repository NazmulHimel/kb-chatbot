import { expect, type Page, test } from "@playwright/test";

// The admin that backend/tests/e2e_server.py creates in its fresh databases.
const EMAIL = "e2e-admin@example.com";
const PASSWORD = "e2e only, not a secret";

async function logIn(page: Page) {
  await page.getByLabel("E-mail").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
}

test("an admin adds a file, sees it being read, and deletes it", async ({ page }) => {
  await page.goto("/admin/sources");
  await expect(page).toHaveURL(/\/login\?next=%2Fadmin%2Fsources$/);
  await logIn(page);
  await expect(page).toHaveURL(/\/admin\/sources$/);

  const sources = page.locator("section").filter({ has: page.getByText("All sources") });
  const jobs = page.locator("section").filter({ has: page.getByText("Recent jobs") });
  await expect(page.getByRole("link", { name: "Sources" })).toHaveAttribute("aria-current", "page");
  await expect(sources.getByRole("listitem")).toHaveCount(1); // the FAQ dataset

  await page.getByLabel("Choose files, or drop them here").setInputFiles([
    {
      name: "gifts.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("# Gifts\n\nWe wrap gifts."),
    },
    { name: "tool.exe", mimeType: "application/octet-stream", buffer: Buffer.from("x") },
  ]);
  const gifts = sources.getByRole("listitem").filter({ hasText: "gifts.md" });
  await expect(gifts.getByText("Ready")).toBeVisible({ timeout: 15_000 });
  await expect(jobs.getByText("1 updated, 0 unchanged")).toBeVisible();
  await expect(page.getByText(/This file cannot be used\. .*\.exe/)).toBeVisible();
  await gifts.getByRole("button", { name: "Documents of gifts.md" }).click();
  await expect(gifts.getByText("1 passage")).toBeVisible();

  await page.getByLabel("Web page").fill("http://127.0.0.1:8020/");
  await page.getByRole("button", { name: "Add page" }).click();
  await expect(page.getByText(/This address cannot be used\./)).toBeVisible();

  // The server sends the page with its data: the browser asks for nothing.
  const calls: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/")) calls.push(request.url());
  });
  await page.reload();
  await expect(sources.getByRole("listitem")).toHaveCount(2);
  await expect(jobs.getByRole("listitem")).not.toHaveCount(0);
  await expect(sources.locator("time").first()).not.toBeEmpty(); // the browser has taken over
  expect(calls).toEqual([]);

  await gifts.getByRole("button", { name: "Delete gifts.md" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(gifts).toHaveCount(0);
  await expect(sources.getByRole("heading", { name: "All sources" })).toBeFocused();

  // There and back: the chat links to the panel for admins.
  await page.getByRole("link", { name: "Go to the chat" }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await page.getByRole("link", { name: "Admin panel" }).click();
  await expect(page).toHaveURL(/\/admin\/sources$/);
});

test("an admin reviews what the bot has learned", async ({ page, context }) => {
  await page.goto("/admin/knowledge");
  await logIn(page);
  await expect(page).toHaveURL(/\/admin\/knowledge$/);
  await expect(page.getByRole("tab", { name: "Answers 1 waiting for review" })).toBeVisible();

  const calls: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/")) calls.push(request.url());
  });
  await page.reload();
  const list = page.getByRole("tabpanel").getByRole("listitem");
  await expect(list).toContainText("Do you wrap gifts?");
  await expect(list.locator("time")).not.toBeEmpty(); // the browser has taken over
  expect(calls).toEqual([]);

  // Someone else changes the answer that is on the screen: approving shows the new text.
  const other = await context.newPage();
  await other.goto("/admin/knowledge");
  await other.getByRole("button", { name: "Edit" }).click();
  await other.getByLabel("Answer", { exact: true }).fill("Yes, for free.");
  await other.getByRole("button", { name: "Save" }).click();
  await expect(other.getByText("Saved.")).toBeVisible();
  await other.close();
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(list.getByRole("alert")).toContainText("The text has changed in the meantime.");
  await expect(list).toContainText("Yes, for free.");
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Nothing is waiting for review.")).toBeVisible();
  await page.getByLabel("Show").selectOption("Approved");
  await expect(list).toContainText("Yes, for free.");

  // A query is tried on the shop database before it is used.
  await page.getByRole("tab", { name: "SQL examples 1 waiting for review" }).click();
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(list.getByRole("alert")).toContainText("no such column: nope");
  await page.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("SQL query").fill("SELECT COUNT(*) AS orders FROM orders");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("button", { name: "Edit" })).toBeFocused();
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Nothing is waiting for review.")).toBeVisible();
});

test("an admin describes a shop table", async ({ page, context }) => {
  await page.goto("/admin/schema/orders");
  await expect(page).toHaveURL(/\/login\?next=%2Fadmin%2Fschema%2Forders$/);
  await logIn(page);
  await expect(page.getByRole("heading", { name: "orders", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "All tables" }).click();
  await expect(page).toHaveURL(/\/admin\/schema$/);

  const calls: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/")) calls.push(request.url());
  });
  await page.reload();
  await expect(page.getByRole("link", { name: "Shop tables" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.getByRole("link", { name: "orders", exact: true }).click();
  const status = page.getByLabel("Description of status");
  await expect(status).toBeVisible();
  expect(calls).toEqual([]);

  // Leaving with a text that is not saved: the browser asks, and stays here.
  await status.fill("Where the order is");
  page.once("dialog", (dialog) => void dialog.dismiss());
  await page.getByRole("link", { name: "Sources" }).click();
  await expect(status).toHaveValue("Where the order is");
  await expect(page).toHaveURL(/\/admin\/schema\/orders$/);

  // Someone else describes the table meanwhile: both texts are kept.
  const other = await context.newPage();
  await other.goto("/admin/schema/orders");
  await other.getByLabel("Description of the table").fill("Customer orders");
  await other.getByRole("button", { name: "Save" }).click();
  await expect(other.getByText(/^Saved\./)).toBeVisible();
  await other.close();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("nothing was saved");
  await expect(page.getByLabel("Description of the table")).toHaveValue("Customer orders");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText(/^Saved\./)).toBeVisible();
  await page.getByText("What the bot reads").click();
  await expect(page.locator("pre")).toContainText("Description: Customer orders");
  await expect(page.locator("pre")).toContainText("Where the order is");

  await page.getByRole("link", { name: "All tables" }).click();
  await expect(page.getByText("1 described by an admin")).toBeVisible();

  await page.goto("/admin/schema/no%20such%20table");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("does not exist");
});

test("an admin sees how the chat is doing", async ({ page }) => {
  // A question whose answer does not help: it belongs in the report.
  await page.goto("/login?next=%2Fchat");
  await logIn(page);
  await page.getByLabel("Your question").fill("Do you sell purple umbrellas?");
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Not helpful" }).click();
  await expect(page.getByRole("button", { name: "Not helpful" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  await page.goto("/admin/insights");
  const report = page.getByRole("region", { name: "What the bot does not know yet" });
  const topic = report.getByRole("listitem").filter({ hasText: "purple umbrellas" });
  await expect(topic).toContainText("1 rated not helpful");

  const calls: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/")) calls.push(new URL(request.url()).pathname);
  });
  await page.reload();
  await expect(topic).toBeVisible();
  expect(calls).toEqual(["/api/v1/admin/gap-report"]); // the numbers came with the page

  const routes = page.getByRole("region", { name: "Where answers came from" });
  await routes.getByText("Show as a table").click();
  const documents = routes.getByRole("row", { name: /^Documents \d/ });
  await expect(documents).toContainText("100%");
  const count = await documents.getByRole("cell").first().innerText();

  // The bar under the pointer, and the keyboard, show the same number.
  await routes.locator(".recharts-bar-rectangle").first().hover();
  await expect(routes.locator(".recharts-tooltip-wrapper")).toContainText(`${count}Answers`);

  // The tooltip is beside its bar.
  const steps = page.getByRole("region", { name: "Time per step" });
  const bar = steps.locator(".recharts-bar-rectangle").last();
  await bar.hover();
  const tooltip = steps.locator(".recharts-tooltip-wrapper");
  await expect(tooltip).toContainText("Whole answer");
  const [at, of] = [(await tooltip.boundingBox())!, (await bar.boundingBox())!];
  expect(Math.max(at.y - (of.y + of.height), of.y - (at.y + at.height))).toBeLessThan(40);

  await page.getByLabel("Period").selectOption("Last 30 days");
  await expect(topic).toBeVisible();
  expect(calls).toContain("/api/v1/admin/stats");
});

test("an admin finds a conversation and sees how its answer was made", async ({ page }) => {
  await page.goto("/login?next=%2Fchat");
  await logIn(page);
  await page.getByLabel("Your question").fill("Can I return a scarf? Call 01712345678.");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("button", { name: "Not helpful" })).toBeVisible();

  await page.goto("/admin/conversations");
  await page.getByLabel("Text in a question or an answer").fill("scarf");
  await page.getByRole("button", { name: "Search" }).click();
  const list = page.getByRole("main").getByRole("listitem");
  await expect(list).toHaveCount(1);
  await expect(list).toContainText("Can I return a scarf?");
  await expect(list).not.toContainText("01712345678");
  await expect(page).toHaveURL(/\/admin\/conversations\?q=scarf$/);

  // The search is in the address, so the server sends the found list with the page.
  const calls: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/")) calls.push(request.url());
  });
  await page.reload();
  await expect(list).toHaveCount(1);
  await list.getByRole("link").click();
  await expect(page).toHaveURL(/\/admin\/conversations\/[^/?]+\?q=scarf$/);
  const answer = list.filter({ has: page.getByRole("heading", { name: "Answer" }) });
  await expect(answer).toContainText("You can return an item within 7 days of delivery [1].");
  await expect(answer).toContainText("e2e-scripted");
  const passage = answer.locator("details").first();
  await expect(passage).toContainText("Used in the answer");
  await passage.locator("summary").click();
  await expect(passage.getByText("Bring the receipt.")).toBeVisible();
  expect(calls).toEqual([]);

  await page.getByRole("link", { name: "All conversations" }).click();
  await expect(page.getByLabel("Text in a question or an answer")).toHaveValue("scarf");
  await expect(list).toHaveCount(1);
  await page.getByRole("link", { name: "Conversations", exact: true }).click();
  await expect(page.getByLabel("Text in a question or an answer")).toHaveValue("");
  await expect(list).not.toHaveCount(1); // the other tests have asked something too
});

test("an admin puts the chat on a website, and takes it away again", async ({ page, context }) => {
  const SITE = "http://localhost:3297";
  await page.goto("/admin/widget");
  await logIn(page);
  await page.getByRole("button", { name: "New key" }).click();
  await page.getByLabel("Name").fill("Blog");
  await page.getByLabel("Websites").fill(`${SITE}/blog`);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("scheme, host and port");
  await page.getByLabel("Websites").fill(`${SITE}/`);
  await page.getByRole("button", { name: "Create" }).click();
  const key = page
    .getByRole("main")
    .getByRole("listitem")
    .filter({ has: page.getByRole("heading", { name: "Blog" }) });
  await expect(key).toContainText(`Websites: ${SITE}`);
  await key.getByText("Code for the website").click();
  const code = await key.locator("code").innerText();

  // The code as it is, on a page of that website.
  // (Why the permission: see `serveDemo` in chat.spec.ts.)
  await context.grantPermissions(["local-network-access"]);
  const blog = await context.newPage();
  await blog.route(`${SITE}/`, (route) =>
    route.fulfill({ contentType: "text/html", body: `<!doctype html><h1>Blog</h1>${code}` }),
  );
  await blog.goto(`${SITE}/`);
  await blog.getByRole("button", { name: "Open the chat" }).click();
  const box = blog
    .frameLocator('iframe[title="Chat"]')
    .getByRole("textbox", { name: "Your question" });
  await expect(box).toBeVisible();

  await key.getByRole("button", { name: "Turn off Blog" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Turn off" }).click();
  await expect(key.getByText("Off", { exact: true })).toBeVisible();
  await expect(key.getByRole("heading", { name: "Blog" })).toBeFocused();
  const widgetPage = blog.waitForResponse((response) => response.url().includes("/widget?"));
  await blog.reload();
  await blog.getByRole("button", { name: "Open the chat" }).click();
  expect((await widgetPage).headers()["content-security-policy"]).toContain(
    "frame-ancestors 'none'",
  );
  await expect(box).toHaveCount(0);
  await blog.close();
});
