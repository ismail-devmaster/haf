#!/usr/bin/env node
/**
 * Basic Playwright browser benchmark for Domolux/HA frontend.
 * Requires: a running HA frontend/dev server and playwright installed.
 *
 * Usage:
 *   node scripts/performance/browser-benchmark.mjs --url http://localhost:8123 --out /tmp/opencode/perf/browser.json
 *
 * Notes:
 * - This measures lab/browser metrics, not real tablet UX.
 * - Run multiple times and compare medians.
 */
import fs from "node:fs";
import path from "node:path";

const args = process.argv.slice(2);
const getArg = (name, fallback = null) => {
  const i = args.indexOf(name);
  return i !== -1 ? args[i + 1] : fallback;
};

const url = getArg("--url", "http://localhost:8123");
const outPath = getArg("--out");
const runs = Number(getArg("--runs", "3"));

async function main() {
  let playwright;
  try {
    playwright = await import("playwright");
  } catch {
    console.error(
      "Playwright is not available. Install deps or run in an environment with playwright."
    );
    process.exit(2);
  }

  const browser = await playwright.chromium.launch({ headless: true });
  const context = await browser.newContext({
    viewport: { width: 1366, height: 768 },
  });
  const page = await context.newPage();

  const results = [];
  for (let i = 0; i < runs; i++) {
    // Sequential: each run must start from a clean cookie state.
    // eslint-disable-next-line no-await-in-loop -- clearCookies must finish before navigating
    await context.clearCookies();
    const start = Date.now();
    // Sequential: navigation timing is measured wall-clock from this start.
    // eslint-disable-next-line no-await-in-loop -- goto must finish before reading timing entries
    const response = await page.goto(url, {
      waitUntil: "load",
      timeout: 60000,
    });
    // Sequential: navigation entries only exist after the page has loaded.
    // eslint-disable-next-line no-await-in-loop -- read nav timing after goto completes
    const nav = await page.evaluate(() => {
      const e = performance.getEntriesByType("navigation")[0];
      if (!e) return null;
      return {
        ttfb: e.responseStart,
        domContentLoaded: e.domContentLoadedEventEnd,
        loadEventEnd: e.loadEventEnd,
        duration: e.duration,
        transferSize: e.transferSize || 0,
      };
    });
    // Sequential: paint entries are consumed right after navigation timing.
    // eslint-disable-next-line no-await-in-loop -- read paint timing in the same measurement cycle
    const paint = await page.evaluate(() =>
      Object.fromEntries(
        performance.getEntriesByType("paint").map((p) => [p.name, p.startTime])
      )
    );
    // Sequential: memory is sampled after paint in this run's measurement cycle.
    // eslint-disable-next-line no-await-in-loop -- read memory after paint completes
    const memory = await page.evaluate(() => {
      const m = performance.memory;
      if (!m) return null;
      return {
        usedJSHeapSize: m.usedJSHeapSize,
        totalJSHeapSize: m.totalJSHeapSize,
      };
    });
    results.push({
      run: i + 1,
      status: response?.status() ?? null,
      wallMs: Date.now() - start,
      nav,
      paint,
      memory,
      url: page.url(),
    });
  }

  await browser.close();

  const report = {
    generatedAt: new Date().toISOString(),
    url,
    runs,
    userAgent: "Playwright Chromium (headless)",
    results,
  };

  const json = JSON.stringify(report, null, 2);
  if (outPath) {
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, json);
    console.log(`Wrote ${outPath}`);
  } else {
    console.log(json);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
