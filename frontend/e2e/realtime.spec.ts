/**
 * Realtime through the nginx round-robin load balancer (two FastAPI processes).
 * Run with: E2E_FRONTEND_PORT=5174 VITE_API_BASE_URL=http://127.0.0.1:58080 npx playwright test e2e/realtime.spec.ts
 * (backend: devstack --e2e --host 0.0.0.0, plus `docker compose --profile lb up -d nginx`).
 */
import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginAs, uniqueSuffix } from "./helpers";

const VIA_LB = (process.env.VITE_API_BASE_URL ?? "").includes("58080");

test.describe("realtime via load balancer", () => {
  test.skip(!VIA_LB, "set VITE_API_BASE_URL to the nginx load balancer (port 58080)");

  test("document status turns Ready without a reload", async ({ page }) => {
    const filename = `live-status-${uniqueSuffix()}.md`;
    await loginAs(page, "business");
    await expect(page.getByTestId("connection-indicator")).toHaveText("Online");
    await page.getByRole("link", { name: "Knowledge base" }).click();
    await page.getByLabel("Choose a document").setInputFiles({
      name: filename,
      mimeType: "text/markdown",
      buffer: Buffer.from("# Notdienst\nDie Anfahrtspauschale beträgt 89 EUR.\n", "utf-8"),
    });
    await page.getByRole("button", { name: "Upload" }).click();
    const badge = page.getByTestId(`doc-row-${filename}`).getByTestId("doc-status");
    await expect(badge).toBeVisible();
    // The page never reloads: the badge is updated by WebSocket events relayed across processes.
    await expect(badge).toHaveText("Ready", { timeout: 30_000 });
  });

  test("receptionist reconnects automatically after the connection drops", async ({ page }) => {
    await loginAs(page, "receptionist");
    const indicator = page.getByTestId("connection-indicator");
    await expect(indicator).toHaveText("Online");

    execFileSync("docker", ["compose", "--profile", "lb", "stop", "nginx"], { cwd: "..", stdio: "ignore" });
    await expect(indicator).not.toHaveText("Online", { timeout: 15_000 });
    execFileSync("docker", ["compose", "--profile", "lb", "start", "nginx"], { cwd: "..", stdio: "ignore" });
    await expect(indicator).toHaveText("Online", { timeout: 40_000 });
  });
});
