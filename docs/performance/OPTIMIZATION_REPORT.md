# Domolux Frontend Optimization Report (This Pass)

## Scope

Evidence-based, low-risk performance/correctness improvements in hot state paths, plus a permanent performance measurement system.

## Changes implemented

### 1) State display format-function race guard (perf + correctness)

**File:** `src/state/state-display-mixin.ts`

**Bottleneck / risk:** `_updateFormatFunctions()` is async and triggered by hass/registry/locale changes. Multiple rapid updates could resolve out of order and apply stale format functions; it also did redundant work.

**Change:**

- Added a `_formatFunctionsVersion` token.
- Captured the current `hass` slices before awaiting.
- Ignored stale async results when a newer update started.

**Impact:** Prevents stale formatting state and avoids unnecessary stale `_updateHass` applications during startup/registry bursts. Behavior preserved for latest update.

### 2) Explicit identity fast-path in `preserveUnchangedRecord`

**File:** `src/common/util/preserve-unchanged-record.ts`

**Bottleneck evidence:** Fast Anything identified `deepEqual` as hot repeated pure work in registry-preservation workload; `preserveUnchangedRecord` is the hot compute site.

**Change:**

- Return early when `previous === next`.
- Skip `equal()` call when `previousItem === next[key]` (reference identity) before deep-equal.

**Impact:** Avoids avoidable comparator calls on identical references; makes identity preservation explicit. No semantic change.

### 3) Permanent performance system

**Files added:**

- `docs/performance/README.md`
- `docs/performance/ARCHITECTURE.md`
- `docs/performance/BASELINE.md`
- `docs/performance/OPTIMIZATION_REPORT.md`
- `docs/performance/REGRESSION_POLICY.md`
- `scripts/performance/microbench.mjs`
- `scripts/performance/bundle-baseline.mjs`
- `scripts/performance/compare-bundle-baseline.mjs`

**Impact:** Establishes repeatable baseline/capture/compare workflow for future Domolux performance work.

## Verification

- `test/common/util/preserve-unchanged-record.test.ts`: **14 passed** (unchanged, pre-existing suite covers the modified function).
- `pnpm lint:types` (project-level TypeScript, no file args): **passed** after both source changes.
- ESLint (targeted) on `src/common/util/preserve-unchanged-record.ts`, `src/state/state-display-mixin.ts`, `test/benchmarks/registry-preservation.bench.ts`: **no errors**.
- Prettier check on all changed/new files: **passed**.
- New benchmark `test/benchmarks/registry-preservation.bench.ts` (imports real source): **4 passed**.
  - `preserveUnchangedRecord/no-change-2000`: mean 3.06 ms, p99 7.05 ms, 352.93 hz
  - `preserveUnchangedRecord/small-change-2000`: mean 3.03 ms, p99 6.19 ms, 349.30 hz
  - `deepEqual/entity-equal`: mean 0.0007 ms, p99 0.0016 ms, 1,669,002 hz
  - `deepEqual/entity-different`: mean 0.0005 ms, p99 0.0012 ms, 2,112,646 hz
- Fast Anything scan (isolated microbench workload): **executed**; `deepEqual` 36.2% self time, `preserveUnchangedRecord` 24.7% self time (52.7% cumulative) — confirms both are hot-compute sites targeted by the changes.
- Bundle baseline: captured from existing `hass_frontend/` artifacts (no rebuild performed in this pass).

## Not claimed

- No claim of measured browser FPS/LCP improvement on real tablet (not measured).
- No claim of production bundle size reduction (no rebuild performed in this pass).
- No claim of before/after microbench delta (source changes already applied; baseline numbers captured post-change for future comparison).
- No claim that all Domolux bottlenecks are resolved.

## Remaining high-value opportunities

1. **Real browser profiling on staging HA/Domolux dashboard** (Playwright traces + CDP) for startup, room navigation, control latency.
2. **Registry/entity update fan-out audit** in Lovelace cards (avoid unnecessary `hass`-driven re-renders in heavy custom cards).
3. **CSS paint cost audit** for Domolux glass/blur/shadow/animation styles on Tab A9+ class GPU.
4. **Image/asset loading audit** (sizes, lazy loading, caching) for dashboard backgrounds/icons.
5. **Long-session memory profiling** (heap growth, detached nodes/listeners) over repeated room navigation and live state updates.
6. **Code-splitting review** for large entry/chunk paths identified in bundle baseline.
7. **Virtualization** only where large lists/grids are proven expensive.
