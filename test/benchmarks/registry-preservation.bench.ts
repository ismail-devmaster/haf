import { describe, test } from "vitest";
import { deepEqual } from "../../src/common/util/deep-equal";
import { preserveUnchangedRecord } from "../../src/common/util/preserve-unchanged-record";

function makeEntities(
  n: number
): Record<string, { entity_id: string; name: string; labels: string[] }> {
  const out: Record<
    string,
    { entity_id: string; name: string; labels: string[] }
  > = {};
  for (let i = 0; i < n; i++) {
    out[`light.room_${i}`] = {
      entity_id: `light.room_${i}`,
      name: `Light ${i}`,
      labels: [`l${i % 5}`, `l${i % 7}`],
    };
  }
  return out;
}

describe("registry preservation", () => {
  const prev = makeEntities(2000);

  test("no-change 2000 entities", async ({ bench }) => {
    await bench("preserveUnchangedRecord/no-change-2000", () => {
      const next = makeEntities(2000);
      preserveUnchangedRecord(prev, next, deepEqual);
    }).run();
  });

  test("small-change 2000 entities", async ({ bench }) => {
    await bench("preserveUnchangedRecord/small-change-2000", () => {
      const next = makeEntities(2000);
      next["light.room_10"] = { ...next["light.room_10"], name: "Changed" };
      next["light.room_999"] = { ...next["light.room_999"], labels: ["x"] };
      preserveUnchangedRecord(prev, next, deepEqual);
    }).run();
  });

  test("deepEqual entity equal", async ({ bench }) => {
    await bench("deepEqual/entity-equal", () => {
      const a = prev["light.room_100"];
      const b = { ...a, labels: [...a.labels] };
      deepEqual(a, b);
    }).run();
  });

  test("deepEqual entity different", async ({ bench }) => {
    await bench("deepEqual/entity-different", () => {
      const a = prev["light.room_100"];
      const b = { ...a, name: "Other" };
      deepEqual(a, b);
    }).run();
  });
});
