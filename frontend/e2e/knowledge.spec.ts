import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { loginAs, uniqueSuffix } from "./helpers";

const FAQ = `# Müller Haustechnik FAQ

## Emergency service
Our emergency call-out fee is 89 EUR on weekdays and 129 EUR at night and on weekends.
`;

test("owner uploads a document, sees it listed and downloads it", async ({ page }) => {
  const filename = `sample-faq-${uniqueSuffix()}.md`;
  await loginAs(page, "business");
  await page.getByRole("link", { name: "Knowledge base" }).click();
  await expect(page.getByRole("heading", { name: "Knowledge base" })).toBeVisible();

  await page.getByLabel("Choose a document").setInputFiles({
    name: filename,
    mimeType: "text/markdown",
    buffer: Buffer.from(FAQ, "utf-8"),
  });
  await page.getByRole("button", { name: "Upload" }).click();

  const row = page.getByTestId(`doc-row-${filename}`);
  await expect(row).toBeVisible();
  await expect(row).toContainText(`${Buffer.byteLength(FAQ)} B`);
  await expect(row.getByTestId("doc-status")).toHaveText(/Uploaded|Queued|Processing|Ready/);

  const downloadPromise = page.waitForEvent("download");
  await row.getByRole("button", { name: filename, exact: true }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe(filename);
  const path = await download.path();
  expect(readFileSync(path!, "utf-8")).toBe(FAQ);

  // Delete with confirmation: the row disappears and stays gone after a reload.
  await row.getByRole("button", { name: `Delete ${filename}` }).click();
  await expect(page.getByRole("heading", { name: "Delete this document?" })).toBeVisible();
  await page.getByRole("button", { name: "Keep" }).click();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: `Delete ${filename}` }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(row).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Knowledge base" })).toBeVisible();
  await expect(page.getByTestId(`doc-row-${filename}`)).toHaveCount(0);
});

test("unsupported files are rejected with a message", async ({ page }) => {
  await loginAs(page, "business");
  await page.goto("/business/documents");
  await page.getByLabel("Choose a document").setInputFiles({
    name: "malware.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("MZ this is not a pdf"),
  });
  await page.getByRole("button", { name: "Upload" }).click();
  await expect(page.getByRole("alert")).toContainText("not a PDF");
});
