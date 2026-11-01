import { expect, test } from "@playwright/test";
import { ACCOUNTS, apiToken, createFreeSlot, loginAs } from "./helpers";

test("Anna books and unbooks a slot; the owner sees both changes", async ({ browser }) => {
  const owner = await apiToken("business", ACCOUNTS.business);
  const slot = await createFreeSlot(owner);

  const annaCtx = await browser.newContext();
  const ownerCtx = await browser.newContext();
  const anna = await annaCtx.newPage();
  const ownerPage = await ownerCtx.newPage();

  await loginAs(anna, "receptionist");
  await expect(anna.getByRole("heading", { name: "Receptionist dashboard" })).toBeVisible();
  await anna.getByRole("link", { name: /Müller Haustechnik GmbH/ }).click();
  await expect(anna.getByRole("heading", { name: "Müller Haustechnik GmbH" })).toBeVisible();
  await expect(anna.getByRole("region", { name: "Business information" })).toContainText("Opening hours");

  const row = anna.getByTestId(`slot-${slot.id}`);
  await row.getByRole("button", { name: "Book", exact: true }).click();
  const modal = anna.getByRole("dialog");
  await modal.getByLabel("Customer name").fill("Max Mustermann");
  await modal.getByLabel("Email").fill("not-an-email");
  await modal.getByLabel("Phone").fill("+49 151 1234 5678");
  await modal.getByRole("button", { name: "Confirm booking" }).click();
  await expect(modal.getByText(/valid email/i)).toBeVisible(); // AC-04.6 field error

  await modal.getByLabel("Email").fill("max@example.com");
  await modal.getByRole("button", { name: "Confirm booking" }).click();
  await expect(modal).toHaveCount(0);
  await expect(row).toContainText("Booked · Max Mustermann");
  await expect(row).toContainText("by Anna Schmidt");

  await loginAs(ownerPage, "business");
  const ownerRow = ownerPage.getByTestId(`slot-${slot.id}`);
  await expect(ownerRow).toContainText("Booked · Max Mustermann");
  await expect(ownerPage.getByRole("list", { name: "Upcoming appointments" })).toContainText("max@example.com");

  await row.getByRole("button", { name: "Unbook" }).click();
  await anna.getByRole("dialog").getByRole("button", { name: "Yes" }).click();
  await expect(row).toContainText("Available");

  await ownerPage.reload();
  await expect(ownerPage.getByTestId(`slot-${slot.id}`)).toContainText("Available");

  await annaCtx.close();
  await ownerCtx.close();
});

test("an unassigned receptionist sees the empty state", async ({ page }) => {
  await loginAs(page, "receptionist", ACCOUNTS.sofia);
  await expect(page.getByText("No businesses assigned yet")).toBeVisible();
});
