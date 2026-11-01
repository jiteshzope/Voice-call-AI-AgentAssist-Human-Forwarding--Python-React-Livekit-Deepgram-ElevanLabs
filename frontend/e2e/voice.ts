/** Helpers for e2e tests that drive the real voice pipeline (requires `devstack --e2e --voice`). */
import { chromium, expect, type Browser, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const BACKEND = path.resolve(HERE, "..", "..", "backend");
export const PYTHON = path.join(BACKEND, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const GENERATED = path.join(HERE, ".generated");

/** A WAV of the caller saying `text` (generated once with TTS, then cached). */
export function callerWav(name: string, text: string, lead = 15): string {
  mkdirSync(GENERATED, { recursive: true });
  const file = path.join(GENERATED, `${name}-lead${lead}.wav`);
  if (!existsSync(file)) {
    execFileSync(PYTHON, ["-m", "tests.live.make_fake_mic_wav", file, text, "--lead", String(lead)], { cwd: BACKEND });
  }
  return file;
}

/** A separate Chromium whose fake microphone plays the given WAV once. */
export async function callerBrowser(wav: string): Promise<Browser> {
  return chromium.launch({
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
      `--use-file-for-fake-audio-capture=${wav}%noloop`,
      "--autoplay-policy=no-user-gesture-required",
    ],
  });
}

/** Best-effort: end a call as the given receptionist so a failed test cannot leave them busy for the next one. */
export async function endCallQuietly(api: string, token: string, callId: string | undefined) {
  if (!callId) return;
  try {
    await fetch(`${api}/api/calls/${callId}/complete`, { method: "POST", headers: { Authorization: `Bearer ${token}` } });
  } catch {
    /* already ended */
  }
}

export async function placeCall(page: Page, baseURL: string, customer: string, business = "+493023125100") {
  await page.goto(baseURL);
  await page.getByTestId(`line-${customer}-${business}`).click();
  const started = page.waitForResponse((r) => r.url().endsWith("/api/calls/start"));
  await page.getByRole("button", { name: "Talk to us on live call" }).click();
  const body = await (await started).json();
  await expect(page.getByTestId("in-call")).toBeVisible();
  return body as { callId: string; roomName: string };
}
