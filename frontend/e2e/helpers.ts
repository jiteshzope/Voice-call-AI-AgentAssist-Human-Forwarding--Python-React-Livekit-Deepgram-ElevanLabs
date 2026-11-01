import { expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";

export const API = process.env.E2E_API_URL ?? "http://127.0.0.1:8000";

export const ACCOUNTS = {
  admin: { email: "admin@egroup.demo", password: "Admin@12345" },
  business: { email: "owner@mueller-haustechnik.demo", password: "Business@12345" },
  anna: { email: "anna.schmidt@egroup.demo", password: "Reception@123" },
  ravi: { email: "ravi.kumar@egroup.demo", password: "Reception@123" },
  lukas: { email: "lukas.weber@egroup.demo", password: "Reception@123" },
  sofia: { email: "sofia.garcia@egroup.demo", password: "Reception@123" },
} as const;

export async function loginAs(
  page: Page,
  role: "admin" | "business" | "receptionist",
  account?: { email: string; password: string },
) {
  await page.goto(`/${role}/login`);
  if (account) {
    await page.getByLabel("Email").fill(account.email);
    await page.getByLabel("Password").fill(account.password);
  }
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(new RegExp(`/${role}$`));
}

/** Run SQL against the e2e database (for fixtures the public API cannot create). */
export function sql(statement: string): string {
  return execFileSync(
    "docker",
    ["exec", "-i", "voiceai-postgres-1", "psql", "-U", "voiceai", "-d", "voiceai_e2e", "-tA", "-c", statement],
    { encoding: "utf-8" },
  ).trim();
}

export function uniqueSuffix(): string {
  return `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

export async function apiToken(role: "admin" | "business" | "receptionist", account: { email: string; password: string }) {
  const response = await fetch(`${API}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...account, role }),
  });
  if (!response.ok) throw new Error(`login failed: ${response.status}`);
  return ((await response.json()) as { access_token: string }).access_token;
}
