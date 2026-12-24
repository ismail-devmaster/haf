# Domolux Frontend Performance Baseline

## Environment

- Date: 2026-12-23
- Repo: `/home/ismabeast/Desktop/ponglearn/haf` (`ismail-devmaster/haf`)
- Branch: `domolux-roles/hardening-p1`
- Commit: `fe9250c3bc trying show my local ha in minipc without copy past domo folder`
- Working tree: clean at start of audit
- Node (shell): `v22.23.2`
- pnpm: `12.21.0`
- Fast Anything: `v3.2.0` (doctor OK; JS/TS replay profiling available)

## Build artifact baseline (existing `hass_frontend/`)

Source: `node scripts/performance/bundle-baseline.mjs` (existing build artifacts present in repo workspace).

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

Top JS bundles (by size):

- `frontend_es5/38719.baa06b079e544205.js` (1,124,269 B)
- `frontend_latest/38719.844c7e321e64a14f.js` (1,106,679 B)
- `frontend_es5/onboarding.29a1bd82b3f20e3b.js` (798,957 B)
- `frontend_es5/app.dc1e8a37fbcbad2a.js` (712,181 B)
- `frontend_latest/onboarding.da1ad14d64373327.js` (694,122 B)
- `frontend_latest/app.9abfc19156ef776c.js` (615,865 B)

Notes:

- This is an artifact-size baseline, not a cold network-load measurement.
- Map files are large but not shipped as execution payload in normal runs.
- Real device/network measurements (A9+ tablet, staging HA) were **not available** in this session.

## Fast Anything micro-profile (deterministic JS workload)

Command (clean dir): `fast-anything scan --no-infer --quick --json --compact -- node microbench.mjs`

Workload: 150 iterations of `preserveUnchangedRecord` + `deepEqual` over 2000 entities (no-change and small-change cases), plus 50000 `deepEqual` entity comparisons.

Fast Anything findings (replay level):

- `deepEqual` (microbench.mjs:10): 36.2% self time, hot-compute.
- `preserveUnchangedRecord` (microbench.mjs:56): 24.7% self time / 52.7% cumulative share, hot-compute.
- `makeEntities` (microbench.mjs:75): 18.8% self time, fixture cost.
- 89% of run time spent computing in `runCase`.

Interpretation:

- Registry-display update path does meaningful deep-comparison work when new registry objects are built.
- Identity-preserving fast paths matter (`previousItem === next[key]` / unchanged record reuse).
- State-display formatting recomputation should avoid stale async overwrites during bursty updates.

Note: Fast Anything requires an isolated working directory (repo root is rejected due to `.claude/skills`). Run from a copied microbench.

## Micro-benchmark baseline (vitest bench, real source)

Source: `pnpm test:bench -- test/benchmarks/registry-preservation.bench.ts` — imports the actual `src/common/util/deep-equal` and `src/common/util/preserveUnchangedRecord`.

| Case                                      |      Mean |       p99 |        hz |
| ----------------------------------------- | --------: | --------: | --------: |
| preserveUnchangedRecord/no-change-2000    |   3.06 ms |   7.05 ms |    352.93 |
| preserveUnchangedRecord/small-change-2000 |   3.03 ms |   6.19 ms |    349.30 |
| deepEqual/entity-equal                    | 0.0007 ms | 0.0016 ms | 1,669,002 |
| deepEqual/entity-different                | 0.0005 ms | 0.0012 ms | 2,112,646 |

Microbench script (inline copies, Node v22.23.2) for reference:

| Case                                      | Iterations | Time (ms) |
| ----------------------------------------- | ---------: | --------: |
| preserveUnchangedRecord/no-change-2000    |        150 |    731.03 |
| preserveUnchangedRecord/small-change-2000 |        150 |    717.65 |
| deepEqual/entity-equal                    |      50000 |      70.8 |
| deepEqual/entity-different                |      50000 |     32.06 |

## Not measured (blocked/unavailable)

- Real browser LCP/FCP/TTI on Domolux dashboard (no running HA staging instance + device session in this environment).
- Physical Samsung Tab A9+ interaction latency.
- Long-session memory leak profiling on real HA WebSocket traffic.
- Full production rebuild before/after comparison (would require long build; not executed in this pass).
