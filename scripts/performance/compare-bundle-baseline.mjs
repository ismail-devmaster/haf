#!/usr/bin/env node
/**
 * Compare two bundle baseline JSON files.
 * Usage: node scripts/performance/compare-bundle-baseline.mjs before.json after.json
 */
import fs from "node:fs";

const [beforePath, afterPath] = process.argv.slice(2);
if (!beforePath || !afterPath) {
  console.error(
    "Usage: compare-bundle-baseline.mjs <before.json> <after.json>"
  );
  process.exit(2);
}

const before = JSON.parse(fs.readFileSync(beforePath, "utf8"));
const after = JSON.parse(fs.readFileSync(afterPath, "utf8"));

function row(label, b, a) {
  const delta = a - b;
  const pct = b === 0 ? 0 : (delta / b) * 100;
  return {
    metric: label,
    before: b,
    after: a,
    delta,
    deltaPct: Number(pct.toFixed(2)),
  };
}

const rows = [
  row("allBytes", before.totals.allBytes, after.totals.allBytes),
  row("jsBytes", before.totals.jsBytes, after.totals.jsBytes),
  row("cssBytes", before.totals.cssBytes, after.totals.cssBytes),
  row("mapBytes", before.totals.mapBytes, after.totals.mapBytes),
  row("jsFileCount", before.totals.jsFileCount, after.totals.jsFileCount),
];

console.log(
  JSON.stringify({ before: beforePath, after: afterPath, rows }, null, 2)
);
