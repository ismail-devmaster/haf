# Performance scripts

## Fast Anything evidence (deterministic micro-workload)

Run from an isolated copy (the repo root is rejected by Fast Anything because of `.claude/skills`):

```bash
cp scripts/performance/microbench.mjs /tmp/opencode/perf/fast/
cd /tmp/opencode/perf/fast
fast-anything scan --no-infer --quick --json --compact -- node microbench.mjs
```

**Baseline result (Node v22.23.2 via shell; Fast Anything bundles Node v24.22.3):**

| Focus                                         | Self share |      Total share | Evidence     |
| --------------------------------------------- | ---------: | ---------------: | ------------ |
| `deepEqual` (microbench.mjs:10)               |      36.2% |            36.2% | hot-compute  |
| `preserveUnchangedRecord` (microbench.mjs:56) |      24.7% | 52.7% cumulative | hot-compute  |
| `makeEntities` (microbench.mjs:75)            |      18.8% |                — | fixture cost |

Interpretation: registry-display update path does meaningful deep-comparison work when new registry objects are built. Identity-preserving fast paths matter (`previousItem === next[key]` / unchanged record reuse).

## Micro-benchmark

```bash
node scripts/performance/microbench.mjs
```

Note: this script currently uses inline copies of `deepEqual`/`preserveUnchangedRecord` rather than importing the real source. A vitest benchmark importing real source is the preferred regression check (see `test/benchmarks/`).

## Bundle baseline

```bash
node scripts/performance/bundle-baseline.mjs --out /tmp/opencode/perf/bundle.json
```

Requires `hass_frontend/` build artifacts.

## Low-resource / target tooling (2026-12-24)

- `hardware-discover.sh` — read-only hardware/firmware/CPU/RAM/disk/network
  capture for the target dc5100. Run on the target:
  `bash scripts/performance/hardware-discover.sh --out /tmp/dc5100-hardware.txt`.
  The dev-host capture under `docs/performance/evidence/` is format validation
  only, not target hardware.
- `ha-runtime-sampler.sh` — read-only CSV sampler for an HA PID:
  `bash scripts/performance/ha-runtime-sampler.sh --pid <pid> --out <csv> --interval 5`.
- `backend_benchmark.py` — deterministic synthetic backend benchmark using
  repository HA stubs:
  `python3 scripts/performance/backend_benchmark.py --rounds 5 --json <path>`.
  Results and caveats: `docs/performance/BACKEND_BASELINE.md`.

See `docs/performance/` for feasibility, memory budget, compatibility,
deployment and low-resource architecture reports, plus
`deploy/low-resource/` templates.
