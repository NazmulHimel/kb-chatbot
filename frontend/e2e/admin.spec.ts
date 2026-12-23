import { expect, test } from "@playwright/test";

// The admin that backend/tests/e2e_server.py creates in its fresh databases.
const EMAIL = "e2e-admin@example.com";
const PASSWORD = "e2e only, not a secret";

test("an admin adds a file, sees it being read, and deletes it", async ({ page }) => {
  await page.goto("/admin/sources");
  await expect(page).toHaveURL(/\/login\?next=%2Fadmin%2Fsources$/);
  await page.getByLabel("E-mail").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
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
