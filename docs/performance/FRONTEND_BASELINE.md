# Frontend Baseline and Low-Resource Changes

Date: 2026-12-24
Status: **Artifact/microbench baseline measured on dev host; real browser and
tablet performance not measured (blocked)**. The HP Compaq dc5100 runs the HA
server only; frontend rendering happens in the user's browser on a modern
client device.

## Environment and repository state

- Host: Kali Linux x86_64 dev laptop (i3-6100U, ~7.7 GiB RAM, SSD); NOT dc5100.
- Node: `v22.23.2`; pnpm: `12.21.0`; Fast Anything: `v3.2.0`.
- Branch: `domolux-roles/hardening-p1`; HEAD `410b5eada7 fast part 1@2` plus
  uncommitted performance/hardening changes from this pass.
- Existing artifact baseline was captured 2026-12-23 from the already-present
  `hass_frontend/` build at commit `fe9250c3bc`. It was **not rebuilt** after
  the 2026-12-24 source edits, so it is a historical artifact baseline, not a
  post-optimization bundle measurement.

## Artifact-size baseline (Measured, 2026-12-23; pre-current-build)

Command: `node scripts/performance/bundle-baseline.mjs` (existing artifacts).

| Metric                            |       Value |
| --------------------------------- | ----------: |
| Total artifact bytes              | 183,571,454 |
| JS bytes                          |  55,390,883 |
| CSS bytes                         |      87,274 |
| JSON bytes (translations/locales) |  27,901,954 |
| Map bytes                         |  55,214,665 |
| WASM bytes                        |     946,860 |
| JS files                          |       2,351 |
| Total files                       |      11,565 |

Top JS bundles by size:

- `frontend_es5/38719.baa06b079e544205.js` — 1,124,269 B
- `frontend_latest/38719.844c7e321e64a14f.js` — 1,106,679 B
- `frontend_es5/onboarding.29a1bd82b3f20e3b.js` — 798,957 B
- `frontend_latest/app.*` / `frontend_es5/app.*` — ~616 KB / ~712 KB

Notes: map files are not execution payload; artifact bytes are not cold
network load. **Current post-change bundle delta is Not measured** (no rebuild
performed; rebuild via `pnpm build` on dev machine before deployment if a
bundle-size comparison is required).

## Deterministic microbenchmarks (Measured, 2026-12-23)

Fast Anything scan of `scripts/performance/microbench.mjs` (isolated copy):
`deepEqual` 36.2% self time, `preserveUnchangedRecord` 24.7% self / 52.7%
cumulative, `makeEntities` 18.8%. Existing vitest bench on real source:

| Case                                      |      Mean |       p99 |        hz |
| ----------------------------------------- | --------: | --------: | --------: |
| preserveUnchangedRecord/no-change-2000    |   3.06 ms |   7.05 ms |    352.93 |
| preserveUnchangedRecord/small-change-2000 |   3.03 ms |   6.19 ms |    349.30 |
| deepEqual/entity-equal                    | 0.0007 ms | 0.0016 ms | 1,669,002 |
| deepEqual/entity-different                | 0.0005 ms | 0.0012 ms | 2,112,646 |

These numbers come from the earlier baseline pass; they are not re-measured
after the 2026-12-24 source edits.

## 2026-12-24 frontend changes (behavioral / low-resource)

1. **View client cache (`src/data/domolux_view_client.ts`)**
   - Cache scoped by authenticated user id, so switching accounts cannot leak a
     previously cached view; removed unused summary cache.
   - `getView` reuses allowed cached views by id or normalized path;
     supports `forceRefresh`; denied/malformed responses are never cached.
   - Real-time update events invalidate by view id/path across cache scopes.
   - Subscription cleanup handles unsubscribe-before-async-resolution and
     double-unsubscribe without leaks.

2. **Subscription lifecycle (`src/data/domolux_roles.ts`)**
   - `subscribeDomoluxRole` and `subscribeMyViewPermissions` guard callbacks and
     late-resolving subscription functions after unsubscribe; prevent double
     unsubscribe.

3. **Dashboard / manage panels
   (`src/panels/domolux-dashboard/ha-domolux-dashboard.ts`,
   `ha-domolux-manage.ts`)**
   - `hass` changed only when user/connection changes, so high-frequency entity
     state churn no longer re-renders the whole panel.
   - Track identity for permission subscription and release both permission and
     view subscriptions on disconnect.
   - Request tokens cancel/supersede stale view loads on route changes; repeated
     same-path loads are deduplicated; same-path refresh does not flash spinner.
   - Permission revocation still immediately clears view and unmounts content.

4. **Low-resource CSS profile
   (`src/panels/config/domolux-roles/ha-domolux-family-manager.ts`)**
   - `@media (prefers-reduced-transparency: reduce)` disables
     `backdrop-filter` blur on the dialog backdrop.
   - `@media (prefers-reduced-motion: reduce)` minimizes transitions/animations
     while preserving layout/functionality. Normal UX/identity unchanged.

## Tests (Measured)

Command:

```bash
pnpm exec vitest run --config test/vitest.config.ts \
  test/data/domolux_view_client.test.ts \
  test/panels/domolux-dashboard/ha-domolux-dashboard.test.ts \
  test/data/domolux_roles.test.ts
```

Result: **3 test files passed, 39 tests passed** (view client 19, dashboard 10,
roles 10). New/expanded coverage protects:

- cache reuse/forceRefresh, per-user scoping, event invalidation, late-resolving
  subscription cleanup;
- hass state churn render skipping, cached permission refresh without duplicate
  WebSocket fetch, stale response rejection after route change, subscription
  release on disconnect.

## Not measured / blocked

- Real browser startup/LCP/FCP/TTI on staging HA — no running staging instance
  in session.
- Samsung Tab A9+ tablet interaction latency/scroll smoothness.
- Post-change production bundle size (requires rebuild) — **Not measured**.
- Long-session heap/listener growth under live HA WebSocket traffic — blocked.
- Visual regression screenshots in a real browser — blocked; CSS change is
  media-query gated and layout-neutral.

## Acceptance for deployment

Validate on target/staging from a modern browser: Domolux dashboard load,
permission revocation, Arabic/English/RTL layout, and reduced-motion/transparency
visibility. Bundle baseline compare should be run after any production frontend
build (`node scripts/performance/compare-bundle-baseline.mjs before.json after.json`).
