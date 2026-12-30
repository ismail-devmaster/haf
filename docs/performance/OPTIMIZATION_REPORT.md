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

---

# Low-Resource / Hardening Pass (2026-12-24)

Scope: HP Compaq dc5100 feasibility plus safe measured improvements on the dev
host/repo. **No target hardware access existed**, so target results remain
blocked; see `HARDWARE_FEASIBILITY.md` and `HARDWARE_PROFILE.md`.

## Backend changes implemented

1. **Permission evaluator request context + topology cache**
   - `custom_components/domolux_roles/permission_evaluator.py`: added
     `EntityEvaluationContext`, `build_entity_evaluation_context`,
     `evaluate_entity_access_with_context`, `evaluate_entities_access`, and a
     view→entity map cache keyed by view store revision + dashboard mapping
     signature with `invalidate_view_entity_map_cache()`.
   - `ws_view_get` batches entity redaction via `evaluate_entities_access()`
     only for `DomoluxPermissionEvaluator`; other evaluators keep original path.
   - Grants are still fetched per request; permissions remain fail-closed.
2. **View store invalidation hooks**
   - `view_store.py`: monotonic `revision`, `touch()`, bumped on add/remove/
     load/reset/error paths.
   - `view_manager.py`: calls `touch()` after card add/remove mutations.
3. **Backend benchmark script**
   - `scripts/performance/backend_benchmark.py` (deterministic stubs workload,
     `--rounds`, `--json`).

### Measured backend result (dev host synthetic, NOT target)

5 rounds, workload 20 views × 3 cards × 6 bindings, 25 iterations for WS cases
and 1000 for evaluator cases. Details in `BACKEND_BASELINE.md`; raw JSON in
`docs/performance/evidence/`.

| Case                     | Baseline median | After median |                Ratio |
| ------------------------ | --------------: | -----------: | -------------------: |
| `ws_view_get_redaction`  |     1577.116 ms |     8.248 ms |              ~191.2× |
| `evaluate_entity_access` |     3424.952 ms |    21.572 ms |              ~158.8× |
| `ws_view_list`           |        9.321 ms |     6.598 ms | ~1.41× (noise-level) |
| `evaluate_view_access`   |       10.713 ms |     9.348 ms | ~1.15× (noise-level) |

Checksums matched (150 / 1000 / 500 / 1000) and correctness counts were
identical (18 entities, 20 views). These measure removal of repeated
view-map serialization and repeated admin lookup; real HA registry I/O on the
dc5100 may change absolute/relative gains (unmeasured).

Backend tests: `tests/test_domolux_view_access_batch.py` **2 passed**; full
`tests/` suite **2667 passed, 77 warnings in 9.05s** (Python 3.14.7).

## Frontend changes implemented

1. `src/data/domolux_view_client.ts`: user-scoped view cache, cache reuse +
   `forceRefresh`, normalized path/id lookup, event invalidation, safe
   unsubscribe (including late async resolve), removed dead summary cache.
2. `src/data/domolux_roles.ts`: guarded async subscription callbacks/unsubscribe
   in `subscribeDomoluxRole` and `subscribeMyViewPermissions`.
3. `src/panels/domolux-dashboard/ha-domolux-dashboard.ts` and
   `ha-domolux-manage.ts`: `hass` change guard (only user/connection identity
   triggers property update), permission-subscription identity tracking,
   disconnect cleanup, request tokens to drop stale route loads, duplicate
   same-path load prevention, no spinner flash on same-path refresh.
4. `src/panels/config/domolux-roles/ha-domolux-family-manager.ts`: gated
   reduced-transparency (`backdrop-filter: none`) and reduced-motion CSS
   profile; normal UX/layout untouched.

Frontend tests: 3 files, **39 tests passed** (view client 19, dashboard 10,
roles 10) via targeted Vitest command. Details in `FRONTEND_BASELINE.md`.
Real browser/tablet/bundle-post-change measurements remain **not measured**.

## Hardware / deployment artifacts added

- `scripts/performance/hardware-discover.sh` (read-only target discovery;
  validated on dev host only)
- `scripts/performance/ha-runtime-sampler.sh` (read-only PID sampler; smoke
  tested on dev host)
- `deploy/low-resource/` (HA Container compose/config template, optional
  systemd unit, backup/rollback guide, README)
- Reports: `HARDWARE_FEASIBILITY.md`, `HARDWARE_PROFILE.md`,
  `COMPATIBILITY_MATRIX.md`, `MEMORY_BUDGET.md`, `BACKEND_BASELINE.md`,
  `FRONTEND_BASELINE.md`, `LOW_RESOURCE_ARCHITECTURE.md`, `DEPLOYMENT_GUIDE.md`
  (plus this section and `REGRESSION_POLICY.md` update).

## Verification (Measured)

- Backend: `python3 -m pytest tests/test_domolux_view_access_batch.py -q` →
  2 passed; full `tests/` → 2667 passed, 77 pre-existing warnings.
- Frontend targeted Vitest → 39 passed (3 files).
- ESLint on changed source/test files except legacy family-manager file:
  **no errors**; Prettier check on those files: **passed**.
- `src/panels/config/domolux-roles/ha-domolux-family-manager.ts`: only the
  20-line CSS media-query block was added to keep diff minimal; this file has
  **pre-existing** ESLint (template arrow/await/naming) and Prettier debt on
  untouched lines, not introduced by this pass.
- `pnpm lint:types` (no file args): **failed only on pre-existing errors** in
  `test/state/state-display-mixin.test.ts` (mutability/protected/promise
  typing), which is unmodified by this pass; no diagnostics referenced the
  changed Domolux files. Run after the pre-existing test issue is resolved.
- New Python script/test: `ruff check` passes on
  `scripts/performance/backend_benchmark.py` and
  `tests/test_domolux_view_access_batch.py`; existing Domolux files retain
  pre-existing Ruff findings not touched by this pass.
- No commit, push, target changes, firmware/BIOS/disk changes, or destructive
  database operations were performed. Pre-existing unstaged `eslint.config.mjs`
  change was preserved.

## Not claimed in this pass

- No dc5100 hardware/RAM/CPU/disk measurement or benchmark.
- No official HAOS support for dc5100; documentation requirements make it
  **incompatible** (UEFI + 2 GB baseline).
- No production bundle rebuild or browser FPS/LCP improvement claim.
- No guarantee that a 1 GB Container host will stay within memory under real
  integrations; acceptance gates must be run on target.

## Next physical-target steps

1. Run `hardware-discover.sh` on dc5100 and attach output.
2. If preflight passes, deploy `deploy/low-resource/` on lightweight 64-bit
   legacy-BIOS Linux and test Container image startup (CPU instructions,
   jemalloc, SQLite clean shutdown).
3. Run `ha-runtime-sampler.sh` 24h soak + `docker stats`; compare with
   `MEMORY_BUDGET.md` and `HARDWARE_FEASIBILITY.md` gates.
4. Rebuild frontend on dev host (`pnpm build:domolux`) before deploying source
   changes, and collect real browser/tablet profile when staging access exists.
