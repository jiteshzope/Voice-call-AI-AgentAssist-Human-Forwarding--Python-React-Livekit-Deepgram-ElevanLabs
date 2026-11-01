import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const BACKEND = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "backend");
const PYTHON = path.join(BACKEND, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");

interface Participant {
  identity: string;
  kind: number;
  tracks: { type: number; source: number }[];
}

/** Ask the LiveKit server API (via the backend's helper) who is in the room. */
function roomParticipants(room: string): Participant[] {
  const out = execFileSync(PYTHON, ["-m", "tests.live.room_participants", room], { cwd: BACKEND, encoding: "utf-8" });
  return JSON.parse(out.trim().split("\n").pop()!);
}

test("caller picks a line, joins a live LiveKit call with microphone audio and hangs up", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Call simulator" })).toBeVisible();

  const tile = page.getByTestId("line-+494066969102-+493023125100");
  await expect(tile).toContainText("Müller Haustechnik GmbH");
  const callButton = page.getByRole("button", { name: "Talk to us on live call" });
  await expect(callButton).toBeDisabled();
  await tile.click();
  await expect(tile).toHaveAttribute("aria-checked", "true");

  const startResponse = page.waitForResponse((r) => r.url().endsWith("/api/calls/start"));
  await callButton.click();
  const started = await (await startResponse).json();

  await expect(page.getByTestId("in-call")).toBeVisible();
  await expect(page.getByTestId("call-status")).not.toHaveText("Connecting…", { timeout: 20_000 });
  await expect(page.getByTestId("call-timer")).not.toHaveText("00:00", { timeout: 5_000 });

  // Server-side proof: the browser is in the room with a published microphone (audio) track.
  let customer: Participant | undefined;
  for (let i = 0; i < 20 && !customer?.tracks.some((t) => t.type === 0); i++) {
    customer = roomParticipants(started.roomName).find((p) => p.identity === `customer-${started.callId}`);
    if (!customer?.tracks.some((t) => t.type === 0)) await page.waitForTimeout(500);
  }
  expect(customer?.tracks.some((t) => t.type === 0)).toBe(true);

  await page.getByRole("button", { name: "Hang up" }).click();
  await expect(page.getByRole("heading", { name: "Call ended" })).toBeVisible();
  await page.getByRole("button", { name: "Back to the simulator" }).click();
  await expect(page.getByRole("heading", { name: "Call simulator" })).toBeVisible();

  await expect.poll(() => roomParticipants(started.roomName).length, { timeout: 15_000 }).toBe(0);
});

test("an unregistered business number is not in service", async ({ page }) => {
  await page.route("**/api/simulation/lines", async (route) => {
    const lines = await (await route.fetch()).json();
    lines[0].businessPhoneNumber = "+493099999999";
    lines[0].id = "fake-line";
    await route.fulfill({ json: lines });
  });
  await page.goto("/");
  await page.getByTestId("line-+494066969101-+493099999999").click();
  await page.getByRole("button", { name: "Talk to us on live call" }).click();
  await expect(page.getByRole("alert")).toHaveText("This number is not in service");
});
