#!/usr/bin/env node
/**
 * Deterministic micro-benchmark for hot registry update utilities.
 * Used as a Fast Anything workload and as a quick regression check.
 *
 * Usage: node scripts/performance/microbench.mjs
 */
import { performance } from "node:perf_hooks";

const deepEqual = (a, b) => {
  if (a === b) return true;
  if (a && b && typeof a === "object" && typeof b === "object") {
    if (a.constructor !== b.constructor) return false;
    let i;
    let length;
    if (Array.isArray(a)) {
      length = a.length;
      if (length !== b.length) return false;
      for (i = length; i-- !== 0;) if (!deepEqual(a[i], b[i])) return false;
      return true;
    }
    if (a instanceof Map && b instanceof Map) {
      if (a.size !== b.size) return false;
      for (i of a.entries()) if (!b.has(i[0])) return false;
      for (i of a.entries()) if (!deepEqual(i[1], b.get(i[0]))) return false;
      return true;
    }
    if (a instanceof Set && b instanceof Set) {
      if (a.size !== b.size) return false;
      for (i of a.entries()) if (!b.has(i[0])) return false;
      return true;
    }
    if (ArrayBuffer.isView(a) && ArrayBuffer.isView(b)) {
      length = a.length;
      if (length !== b.length) return false;
      for (i = length; i-- !== 0;) if (a[i] !== b[i]) return false;
      return true;
    }
    if (a.constructor === RegExp) {
      return a.source === b.source && a.flags === b.flags;
    }
    if (a.valueOf !== Object.prototype.valueOf) {
      return a.valueOf() === b.valueOf();
    }
    if (a.toString !== Object.prototype.toString) {
      return a.toString() === b.toString();
    }
    const keys = Object.keys(a);
    const keysB = Object.keys(b);
    length = keys.length;
    if (length !== keysB.length) return false;
    for (i = length; i-- !== 0;) {
      if (!Object.prototype.hasOwnProperty.call(b, keys[i])) return false;
    }
    for (i = length; i-- !== 0;) {
      const key = keys[i];
      if (!deepEqual(a[key], b[key])) return false;
    }
    return true;
  }
  // NaN is the only value not equal to itself; use Number.isNaN for clarity.
  return Number.isNaN(a) && Number.isNaN(b);
};

const preserveUnchangedRecord = (
  previous,
  next,
  equal,
  compareOrder = false
) => {
  if (!previous) return next;
  const previousKeys = Object.keys(previous);
  const nextKeys = Object.keys(next);
  let changed = previousKeys.length !== nextKeys.length;
  if (!changed && compareOrder) {
    changed = previousKeys.some((key, index) => key !== nextKeys[index]);
  }
  for (const key of nextKeys) {
    const previousItem = previous[key];
    if (previousItem !== undefined && equal(previousItem, next[key])) {
      next[key] = previousItem;
    } else {
      changed = true;
    }
  }
  return changed ? next : previous;
};

function makeEntities(n) {
  const out = {};
  for (let i = 0; i < n; i++) {
    out[`light.room_${i}`] = {
      entity_id: `light.room_${i}`,
      device_id: `dev_${i % 100}`,
      area_id: `area_${i % 20}`,
      labels: [`l${i % 5}`, `l${i % 7}`],
      translation_key: null,
      platform: "light",
      entity_category: undefined,
      has_entity_name: true,
      name: `Light ${i}`,
      icon: null,
      hidden: false,
      display_precision: undefined,
    };
  }
  return out;
}

function runCase(name, fn, iterations) {
  // warmup
  for (let i = 0; i < Math.min(20, iterations); i++) fn();
  const start = performance.now();
  let checksum = 0;
  for (let i = 0; i < iterations; i++) checksum += fn();
  const ms = performance.now() - start;
  return { name, iterations, ms: Number(ms.toFixed(2)), checksum };
}

const prev = makeEntities(2000);

const cases = [
  runCase(
    "preserveUnchangedRecord/no-change-2000",
    () => {
      const next = makeEntities(2000);
      const result = preserveUnchangedRecord(prev, next, deepEqual, false);
      return result === prev ? 1 : 0;
    },
    150
  ),
  runCase(
    "preserveUnchangedRecord/small-change-2000",
    () => {
      const next = makeEntities(2000);
      next["light.room_10"] = { ...next["light.room_10"], name: "Changed" };
      next["light.room_999"] = { ...next["light.room_999"], icon: "mdi:lamp" };
      const result = preserveUnchangedRecord(prev, next, deepEqual, false);
      let same = 0;
      // sample a few keys to keep checksum stable
      if (result["light.room_1"] === prev["light.room_1"]) same++;
      if (result["light.room_10"] === prev["light.room_10"]) same++;
      return same;
    },
    150
  ),
  runCase(
    "deepEqual/entity-equal",
    () => {
      const a = prev["light.room_100"];
      const b = { ...a, labels: [...a.labels] };
      return deepEqual(a, b) ? 1 : 0;
    },
    50000
  ),
  runCase(
    "deepEqual/entity-different",
    () => {
      const a = prev["light.room_100"];
      const b = { ...a, name: "Other" };
      return deepEqual(a, b) ? 0 : 1;
    },
    50000
  ),
];

console.log(JSON.stringify({ node: process.version, cases }, null, 2));
