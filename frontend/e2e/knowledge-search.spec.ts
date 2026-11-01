import { expect, test } from "@playwright/test";
import { API, ACCOUNTS, apiToken, loginAs, uniqueSuffix } from "./helpers";

const DOC = `# Emergency service

Our emergency call-out fee is 89 EUR on weekdays and 129 EUR at night, on weekends and on public holidays.
A technician arrives within two hours anywhere in Berlin.
`;

/** Upload through the API and wait for the outbox → Celery → pgvector pipeline to mark it ready. */
async function uploadAndWaitReady(): Promise<string> {
  const token = await apiToken("business", ACCOUNTS.business);
  const filename = `emergency-${uniqueSuffix()}.md`;
  const form = new FormData();
  form.append("file", new Blob([DOC], { type: "text/markdown" }), filename);
  const uploaded = await fetch(`${API}/api/business/documents`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: form,
  });
  expect(uploaded.status).toBe(201);
  const { id } = await uploaded.json();
  for (let i = 0; i < 60; i++) {
    const docs = await (await fetch(`${API}/api/business/documents`, { headers: { Authorization: `Bearer ${token}` } })).json();
    const doc = docs.find((d: { id: string }) => d.id === id);
    if (doc.status === "ready") return filename;
    if (doc.status === "failed") throw new Error(doc.error);
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error("document was not ingested in time (are the dispatcher and Celery worker running?)");
}

test("receptionist finds the answer in the business documents", async ({ page }) => {
  const filename = await uploadAndWaitReady();
  await loginAs(page, "receptionist");
  await page.getByRole("link", { name: /Müller Haustechnik GmbH/ }).click();

  const panel = page.getByRole("region", { name: "Knowledge search" });
  await panel.getByLabel("Search the business documents").fill("emergency call-out fee");
  await panel.getByRole("button", { name: "Search" }).click();

  const passage = panel.getByTestId("kb-passage").filter({ hasText: filename });
  await expect(passage.first()).toContainText("129 EUR");
  await expect(passage.first().locator("mark").first()).toBeVisible();
  await expect(panel.getByTestId("kb-answer")).toContainText("EUR");
});
