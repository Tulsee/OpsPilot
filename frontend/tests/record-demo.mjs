// Records the demo workflow as a captioned video. Needs a running server with fresh demo data and ffmpeg
// for Playwright (`npx playwright-core install ffmpeg`).
// usage: node tests/record-demo.mjs [base-url] [output.webm] [playbook|agentic]
import { copyFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright-core";

const base = process.argv[2] ?? "http://127.0.0.1:8000";
const target = process.argv[3] ?? "../docs/demo.webm";
const mode = process.argv[4] ?? "playbook";
const size = { width: 1280, height: 800 };
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL ?? "msedge" });
const context = await browser.newContext({ viewport: size, recordVideo: { dir: mkdtempSync(join(tmpdir(), "demo-")), size } });
const page = await context.newPage();
page.setDefaultTimeout(180_000);

/** Caption bar at the bottom. It is part of the recording only. */
async function say(text, seconds = 5) {
  await page.evaluate((t) => {
    let bar = document.getElementById("caption");
    if (!bar) {
      bar = document.createElement("div");
      bar.id = "caption";
      bar.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:9999;padding:14px 28px;background:#0b1f33;color:#fff;font:500 20px/1.4 system-ui;text-align:center";
      document.body.append(bar);
    }
    bar.textContent = t;
  }, text);
  await page.waitForTimeout(seconds * 1000);
}
const show = async (locator) => { await locator.scrollIntoViewIfNeeded(); await page.evaluate(() => scrollBy({ top: 160, behavior: "smooth" })); await page.waitForTimeout(700); };

await page.goto(base);
await page.locator(".chart svg").first().waitFor();
await say("OpsPilot helps an engineer investigate an incident. All data shown here is synthetic.", 6);
await say("The overview shows each service, how fresh its data is and what is missing.");
await page.getByRole("link", { name: "Incidents", exact: true }).click();
await page.getByRole("link", { name: "INC-0001" }).waitFor();
await say("Detection rules opened these incidents from recorded telemetry.");
await page.getByRole("link", { name: "INC-0001" }).click();
await page.locator(".chart svg").first().waitFor();
await say("The incident page shows the measurements around the first alert.");
await page.getByLabel("Method").selectOption(mode);
await say(mode === "playbook" ? "An investigation runs read-only checks. This one uses the fixed playbook, without a model." : "An investigation runs read-only checks. A small local model picks some of them.");
await page.getByRole("button", { name: "Start investigation" }).click();
await say("Nothing recorded after the cutoff is visible to the investigation.", 3);
await page.getByRole("heading", { name: "Supported hypothesis" }).waitFor();
await say("The draft names the cause that the stored evidence supports. It is a hypothesis, not proof.", 6);
await page.locator(".cell.abnormal button").first().click();
await page.getByRole("dialog").waitFor();
await say("Every claim links to a stored observation, with its value, unit and time window.", 6);
await page.keyboard.press("Escape");
await show(page.getByRole("button", { name: "Approve report" }));
await say("An engineer has to approve or reject the draft.");
await page.getByRole("button", { name: "Approve report" }).click();
await page.getByRole("button", { name: "Confirm approval" }).click();
await page.getByRole("button", { name: "Write a postmortem" }).waitFor();
await say("After approval the engineer can export the report or publish an edited postmortem.");
await page.goto(`${base}/incidents/INC-0002`);
await page.locator(".chart svg").first().waitFor();
await say("In the second incident the storage signals are missing on purpose.");
await page.getByLabel("Method").selectOption("playbook");
await page.getByRole("button", { name: "Start investigation" }).click();
await page.getByRole("button", { name: "Approve report" }).waitFor();
await page.evaluate(() => scrollTo(0, 0));
await say("The report stays undecided and says what is missing, instead of guessing.", 7);
await page.goto(`${base}/evaluation`);
await page.getByRole("table").first().waitFor();
await say("Held-out tests: the fixed playbook did as well as the full system. The small model alone did badly.", 7);
await say("These results come from a small synthetic lab. Do not expect them on other systems.", 6);
const video = page.video();
await context.close();
copyFileSync(await video.path(), target);
await browser.close();
console.log(target);
