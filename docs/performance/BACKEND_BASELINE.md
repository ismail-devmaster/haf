# Backend Baseline and Synthetic Before/After

Date: 2026-12-24
Status: **Measured on development host (synthetic workload)** — **not measured
on the HP Compaq dc5100**. All measurements use real Domolux Python code with
the repository's Home Assistant test stubs, not a live HA instance or target
hardware.

## Environment

| Item     | Value                                                                                      |
| -------- | ------------------------------------------------------------------------------------------ |
| Host     | Kali Linux x86_64 dev laptop; Intel i3-6100U (4 logical CPUs), ~7.7 GiB RAM, SSD           |
| Python   | 3.14.7 (system interpreter; `.venv` has no pytest/HA)                                      |
| Platform | `Linux-6.19.14+kali-amd64-x86_64-with-glibc2.43`                                           |
| Harness  | `scripts/performance/backend_benchmark.py`                                                 |
| Stubs    | `tests/conftest.py` minimal Home Assistant stubs                                           |
| Raw JSON | `docs/performance/evidence/backend-baseline-devhost.json` and `backend-after-devhost.json` |

Reproduce:

```bash
python3 scripts/performance/backend_benchmark.py --rounds 5 --json /tmp/opencode/perf/backend.json
```

## Workload

- 20 Domolux views, 3 cards per view, 6 entity bindings per card.
- Child user (`is_admin=false`) has default read access plus allow view rules
  for `living-room` and `bedroom`.
- `ws_view_get` requests `living-room`; 18 bindings are redacted/evaluated.
- `ws_view_list` lists 20 views.
- `evaluate_entity_access` evaluates one control-level entity 1000 times.
- `evaluate_view_access` evaluates the `living-room` view 1000 times.
- 5 rounds, warmup before measurement; values below are medians of round totals.
- Entity registry lookup is stubbed deterministically; real HA registry I/O is
  **not** part of this synthetic benchmark.

## Results (5 rounds)

| Case                     | Iterations | Baseline median (ms) | After median (ms) | Baseline / iter (ms) | After / iter (ms) | Ratio (baseline ÷ after) | Checksum (same) |
| ------------------------ | ---------: | -------------------: | ----------------: | -------------------: | ----------------: | -----------------------: | --------------: |
| `ws_view_get_redaction`  |         25 |             1577.116 |             8.248 |              63.0846 |            0.3299 |                  ~191.2× |             150 |
| `evaluate_entity_access` |       1000 |             3424.952 |            21.572 |               3.4250 |            0.0216 |                  ~158.8× |            1000 |
| `ws_view_list`           |         25 |                9.321 |             6.598 |               0.3728 |            0.2639 |                   ~1.41× |             500 |
| `evaluate_view_access`   |       1000 |               10.713 |             9.348 |               0.0107 |            0.0093 |                   ~1.15× |            1000 |

Baseline min/max (ms): `ws_view_get_redaction` 1544.231 / 1593.739;
`evaluate_entity_access` 3402.711 / 3457.922; `ws_view_list` 5.740 / 12.821;
`evaluate_view_access` 8.354 / 12.482.

After min/max (ms): `ws_view_get_redaction` 5.868 / 11.049;
`evaluate_entity_access` 21.215 / 23.914; `ws_view_list` 5.986 / 11.881;
`evaluate_view_access` 8.709 / 10.790.

Correctness checks in both runs: `living_room_card_entities_returned = 18`,
`views_listed = 20`, checksums identical (150, 1000, 500, 1000).

## What the optimization changes

Before this pass, `ws_view_get` called `evaluator.evaluate_entity_access()` once
per entity binding. Each call:

1. Checked father/admin status (including an async HA user lookup).
2. Rebuilt the full view→entity map by iterating every view, card and binding,
   plus `dashboard_view_entities`.
3. Resolved one entity and filtered the card's bindings.

The optimized path (`permission_evaluator.py`, `view_api.py`, `view_store.py`,
`view_manager.py`):

- Adds `EntityEvaluationContext` snapshot (father/admin/grants/view map) built
  once per request, reused for all bindings in `ws_view_get`.
- Caches the view→entity map keyed by the view store's monotonic `revision`
  plus dashboard mapping identity/size signature, and invalidates via
  `invalidate_view_entity_map_cache()` / `DomoluxViewStore.touch()`.
- `DomoluxViewStore` increments `revision` on add/remove/load/reset/error
  paths; `DomoluxViewManager` calls `touch()` after card add/remove mutations.
- `ws_view_get` uses `evaluate_entities_access()` only for
  `DomoluxPermissionEvaluator`; other/mock evaluators keep the original
  per-entity path.
- Permission grants are still fetched per request; only derived view/entity
  topology is cached.

The `ws_view_get`/`evaluate_entity_access` ratios mainly prove removal of the
O(views × cards × bindings) map rebuild and repeated admin lookup. `ws_view_list`
and `evaluate_view_access` changes are small/noise-level; do not claim material
improvement for those from this run.

## Tests (Measured)

- `python3 -m pytest tests/test_domolux_view_access_batch.py -q`: **2 passed**
  - view cache invalidates after view mutation
  - batch results equal per-entity results (including denied entity)
- Full Python suite: `python3 -m pytest tests/ -q` → **2667 passed, 77 warnings
  in 9.05s** (Python 3.14.7, pytest 9.2.0). Warnings are pre-existing
  `asyncio.iscoroutinefunction` deprecation in `registry_guard.py`.
- New test file protects: cache staleness after view edits, and semantic
  equivalence between batched and individual permission decisions.

## Caveats / not claimed

- **Not measured on dc5100**: no target access. Absolute wall-clock numbers are
  dev-laptop synthetic numbers.
- Real Home Assistant entity/device/area registry lookups, event loop load,
  and SQLite/recorder overhead may dominate real requests; relative gains in
  production can be smaller. The reduction in repeated serialization/admin
  work should still help on any CPU, but require target sampling.
- No production HA instance or real WebSocket client traffic was benchmarked.
- `scripts/performance/backend_benchmark.py` imports stubs from `tests/conftest.py`
  and stubs registry resolution; it is a repeatable regression/algorithm
  benchmark, not a full HA integration load test.
