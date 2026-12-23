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
