import { expect, test } from "@playwright/test";

test("home page loads and nav links reach the three login pages", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Call simulator" })).toBeVisible();

  const nav = page.getByRole("navigation", { name: "Main" });
  const targets: Array<[string, string]> = [
    ["Admin", "/admin/login"],
    ["Business", "/business/login"],
    ["Receptionist", "/receptionist/login"],
  ];
  for (const [label, path] of targets) {
    await nav.getByRole("link", { name: label }).click();
    await expect(page).toHaveURL(new RegExp(`${path}$`));
    await page.goto("/");
  }
});
