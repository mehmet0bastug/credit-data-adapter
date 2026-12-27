/** The whole system through the browser: real containers, synthetic data, no fixed waits. */
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const KEYS = { BANK001: "demo-api-key-001", BANK002: "demo-api-key-002", BANK003: "demo-api-key-003" };
const SEEDED = { RETAIL: 1500, COMMERCIAL: 600 }; // rows per bank, see scripts/make_demo_data.py

async function activeVersion(request: APIRequestContext, tenant: keyof typeof KEYS, loanType: string) {
  const response = await request.get("/api/sync", {
    headers: { "X-API-Key": KEYS[tenant] },
    params: { tenant_id: tenant, loan_type: loanType },
  });
  return response.ok() ? (await response.json()).active : null;
}

function makeFiles(folder: string, count: number, ...flags: string[]) {
  execFileSync("python3", ["-m", "scripts.synthetic", "RETAIL", String(count), folder, "--seed", String(count), ...flags], {
    cwd: ROOT,
  });
  return { credits: `${folder}/credits.csv`, payments: `${folder}/payments.csv` };
}

async function openTab(page: Page, name: string) {
  await page.getByRole("navigation").getByRole("button", { name, exact: true }).click();
}

async function uploadAndSync(page: Page, files: { credits: string; payments: string }) {
  await openTab(page, "Yükle ve senkronize et");
  await page.getByLabel(/Krediler/).setInputFiles(files.credits);
  await page.getByLabel(/Ödeme planı/).setInputFiles(files.payments);
  await page.getByRole("button", { name: "Yükle", exact: true }).click();
  await expect(page.getByText("sürümünü aldı")).toBeVisible();
  await page.getByRole("button", { name: "Şimdi senkronize et" }).click();
}

test("a clean start ends with three filled banks", async ({ request }) => {
  for (const tenant of Object.keys(KEYS) as (keyof typeof KEYS)[]) {
    for (const [loanType, rows] of Object.entries(SEEDED)) {
      await expect
        .poll(async () => (await activeVersion(request, tenant, loanType).catch(() => null))?.credit_rows, {
          message: `${tenant} ${loanType}`,
          timeout: 120_000,
        })
        .toBe(rows);
    }
  }
});

test("a valid upload is shown and survives a broken one", async ({ page, request }, testInfo) => {
  const valid = makeFiles(testInfo.outputPath("valid"), 800);
  const broken = makeFiles(testInfo.outputPath("broken"), 300, "--broken");

  await page.goto("/");
  await page.getByLabel("API key").fill(KEYS.BANK001);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByText("Toplam kalan bakiye")).toBeVisible();

  await uploadAndSync(page, valid);
  await expect.poll(async () => (await activeVersion(request, "BANK001", "RETAIL"))?.credit_rows).toBe(800);
  const before = await activeVersion(request, "BANK001", "RETAIL");
  await openTab(page, "Veri");
  await expect(page.getByText("/ 800 satır")).toBeVisible();
  const rows = await page.locator("tbody").innerText();

  await uploadAndSync(page, broken);
  await expect(page.getByText(`v${before.version + 1} reddedildi, v${before.version} gösteriliyor`)).toBeVisible();
  await page.getByRole("button", { name: "Hataları gör" }).click();
  await expect(page.getByText("INVALID_DATE")).toBeVisible();
  await expect(page.getByText("ORPHAN_PAYMENT")).toBeVisible();

  await openTab(page, "Veri");
  await expect(page.getByText("/ 800 satır")).toBeVisible();
  expect(await page.locator("tbody").innerText()).toBe(rows);
  expect(await activeVersion(request, "BANK001", "RETAIL")).toEqual(before);
});
