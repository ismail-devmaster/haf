#!/usr/bin/env node
/**
 * Captures bundle size baseline from hass_frontend/ build artifacts.
 * Usage:
 *   node scripts/performance/bundle-baseline.mjs --out /tmp/opencode/perf/bundle.json
 */
import fs from "node:fs";
import path from "node:path";

const root = process.cwd();
const outArgIndex = process.argv.indexOf("--out");
const outPath = outArgIndex !== -1 ? process.argv[outArgIndex + 1] : null;
const distDir = path.join(root, "hass_frontend");

function walk(dir) {
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) files.push(...walk(full));
    else files.push(full);
  }
  return files;
}

function sumByExt(files, ext) {
  return files
    .filter((f) => f.ext === ext)
    .reduce((acc, f) => acc + f.bytes, 0);
}

if (!fs.existsSync(distDir)) {
  console.error(`Missing ${distDir}. Run a production build first.`);
  process.exit(1);
}

const files = walk(distDir).map((full) => {
  const stat = fs.statSync(full);
  return {
    file: path.relative(root, full),
    bytes: stat.size,
    ext: path.extname(full).toLowerCase(),
  };
});

const jsFiles = files.filter((f) => f.ext === ".js");
const topJs = [...jsFiles].sort((a, b) => b.bytes - a.bytes).slice(0, 20);

const report = {
  generatedAt: new Date().toISOString(),
  commit: process.env.GIT_COMMIT || null,
  distDir: path.relative(root, distDir),
  totals: {
    allBytes: files.reduce((a, f) => a + f.bytes, 0),
    jsBytes: sumByExt(files, ".js"),
    cssBytes: sumByExt(files, ".css"),
    jsonBytes: sumByExt(files, ".json"),
    mapBytes: sumByExt(files, ".map"),
    wasmBytes: sumByExt(files, ".wasm"),
    fileCount: files.length,
    jsFileCount: jsFiles.length,
  },
  topJs,
};

const json = JSON.stringify(report, null, 2);
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, json);
  console.log(`Wrote ${outPath}`);
} else {
  console.log(json);
}
