// Full operator workflow in a real browser against a running server that holds the demo data.
// usage: node tests/e2e.mjs [base-url] [screenshot-folder]
import { mkdirSync } from "node:fs";
import { chromium } from "playwright-core";

const base = process.argv[2] ?? "http://127.0.0.1:8000";
const shots = process.argv[3] ?? "../var/screens";
mkdirSync(shots, { recursive: true });
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL ?? "msedge" });
const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
page.setDefaultTimeout(20_000);
const problems = [];
page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
page.on("pageerror", (e) => problems.push(String(e)));
const shot = (name) => page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
const overflow = async (where) => {
  const wide = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
  if (wide) problems.push(`horizontal overflow on ${where}`);
};

await page.goto(base);
await page.getByRole("heading", { name: "Whole recording" }).waitFor();
await page.locator(".chart svg").first().waitFor();
await shot("1-services");
await page.getByRole("link", { name: "Incidents", exact: true }).click();
await page.getByRole("link", { name: "INC-0001" }).click();
await page.locator(".chart svg").first().waitFor();
await page.locator(".chart svg").first().hover();
await shot("2-incident");
await page.getByLabel("Method").selectOption("playbook");
await page.getByRole("button", { name: "Start investigation" }).click();
await page.getByRole("heading", { name: "Supported hypothesis" }).waitFor();
await page.reload(); // state comes back from the server
await page.getByRole("heading", { name: "Supported hypothesis" }).waitFor();
await shot("3-investigation");
await page.locator(".cell.abnormal button").first().click();
await page.getByRole("dialog").waitFor();
await page.waitForTimeout(100);
await page.screenshot({ path: `${shots}/4-evidence.png` });
await page.keyboard.press("Escape");
await page.setViewportSize({ width: 390, height: 844 });
await overflow("investigation, 390px");
await shot("5-mobile");
await page.setViewportSize({ width: 1360, height: 900 });
const download = page.waitForEvent("download");
await page.getByRole("button", { name: "Export Markdown" }).click();
if (!(await download).suggestedFilename().endsWith(".md")) problems.push("export name");
await page.getByRole("button", { name: "Approve report" }).click();
await page.getByRole("button", { name: "Confirm approval" }).click();
await page.getByText("Completed", { exact: true }).waitFor();
await page.getByText("Approved", { exact: true }).waitFor();
await page.getByRole("button", { name: "Write a postmortem" }).click();
await page.getByLabel("Text").waitFor();
await shot("8-postmortem");
await page.getByRole("button", { name: "Publish postmortem" }).click();
await page.getByText(/^Published as/).waitFor();
await page.getByLabel("Type").selectOption({ index: 1 });
await page.goto(`${base}/incidents/INC-0001`);
await page.getByText("Record a confirmed cause").click();
await page.getByRole("combobox", { name: /^Cause/ }).selectOption("db_pool_contention");
await page.getByLabel("How it was confirmed").fill("Pool size raised in the lab; waiting stopped.");
await page.getByRole("button", { name: "Record confirmed cause" }).click();
await page.getByRole("heading", { name: "Confirmed by an engineer" }).waitFor();
await shot("9-corrections");
await page.goto(`${base}/knowledge`);
await page.getByRole("table").waitFor();
await shot("6-knowledge");
await page.goto(`${base}/evaluation`);
await page.getByRole("heading", { name: "Evaluation" }).waitFor();
await page.waitForTimeout(400);
await shot("7-evaluation");
await browser.close();
if (problems.length) { console.error(problems.join("\n")); process.exit(1); }
console.log("operator workflow completed");
