import { expect, test } from "@playwright/test";

const ROLES = [
  { role: "admin", heading: "Admin dashboard" },
  { role: "business", heading: "Business dashboard" },
  { role: "receptionist", heading: "Receptionist dashboard" },
] as const;

for (const { role, heading } of ROLES) {
  test(`${role} logs in with the prefilled demo credentials`, async ({ page }) => {
    await page.goto(`/${role}/login`);
    await expect(page.getByLabel("Email")).not.toHaveValue("");
    await expect(page.getByLabel("Password")).not.toHaveValue("");
    await page.getByRole("button", { name: "Sign in" }).click(); // no typing: prefilled
    await expect(page).toHaveURL(new RegExp(`/${role}$`));
    await expect(page.getByRole("heading", { name: heading })).toBeVisible();
  });
}

test("protected routes redirect to login and logout ends the session", async ({ page }) => {
  await page.goto("/admin");
  await expect(page).toHaveURL(/\/admin\/login$/);

  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Admin dashboard" })).toBeVisible();

  // a user of another role is sent to their own dashboard
  await page.goto("/receptionist");
  await expect(page).toHaveURL(/\/admin$/);

  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/admin\/login$/);
  await page.goto("/admin");
  await expect(page).toHaveURL(/\/admin\/login$/);
});

test("wrong password shows an error", async ({ page }) => {
  await page.goto("/business/login");
  await page.getByLabel("Password").fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Invalid credentials");
});
