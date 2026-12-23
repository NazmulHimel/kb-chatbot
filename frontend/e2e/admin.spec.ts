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
