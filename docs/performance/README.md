# Domolux Frontend Performance System

This directory defines the permanent performance workflow for the Domolux (Home Assistant) frontend.

## Goals

- Measure real user-facing performance before and after changes.
- Catch regressions in bundle size, render/update cost, and interaction latency.
- Keep optimizations evidence-based and reversible.

## Layers

1. **Build/bundle baseline** (`scripts/performance/bundle-baseline.mjs`)
   - Records production build artifact sizes from `hass_frontend/`.
   - Produces JSON + Markdown snapshots for comparison.

2. **Deterministic micro-benchmarks** (`scripts/performance/microbench.mjs`)
   - Measures hot JS utilities used during state/registry updates.
   - Used with Fast Anything for function-level profiling when appropriate.

3. **Browser journey benchmarks** (`scripts/performance/browser-benchmark.mjs`)
   - Playwright-based representative journeys (startup, dashboard, navigation).
   - Captures navigation timing, long tasks, and memory samples when available.
   - Intended to run against a dev server or staging HA instance.

4. **Fast Anything profiling**
   - Use `fast-anything doctor` to verify tooling.
   - Use `fast_scan`/`fast_go` on deterministic workloads (see `microbench.mjs`).
   - Keep Fast Anything evidence in `docs/performance/` reports.

## Quick commands

```bash
# Bundle baseline (after a build)
node scripts/performance/bundle-baseline.mjs --out /tmp/opencode/perf

# Compare two bundle baselines
node scripts/performance/compare-bundle-baseline.mjs before.json after.json

# Micro-benchmark
node scripts/performance/microbench.mjs

# Browser benchmark (requires running frontend + HA)
node scripts/performance/browser-benchmark.mjs --url http://localhost:8123 --output /tmp/opencode/perf
```

## Performance budgets (initial, baseline-derived)

Budgets should be updated after the first stable baseline on target hardware.

- Initial JS payload (entry + core chunks): **do not increase** without justification.
- Total `hass_frontend/*.js`: **do not increase > 2%** without justification.
- Long tasks during startup/navigation: **trend down**.
- JS heap after repeated navigation: **no unbounded growth**.
- Interaction latency (light toggle / room nav): **no regression > 10%**.

## Reporting

Store results as JSON and summarize in `docs/performance/BASELINE.md` / `OPTIMIZATION_REPORT.md`.
Include environment, commit, browser, device class, and run count.
Never report a single noisy run as proof.

## Low-resource / dc5100 report set (2026-12-24)

- `HARDWARE_PROFILE.md` — reported target vs measured dev host profile (target
  discovery blocked).
- `HARDWARE_FEASIBILITY.md` — HAOS incompatible (UEFI/2 GB baseline); HA
  Container on legacy-BIOS 64-bit Linux is the conditional primary path.
- `COMPATIBILITY_MATRIX.md` — installation, hardware-capability, and
  Domolux/security compatibility status.
- `MEMORY_BUDGET.md` — estimated MiB budget ranges for 1 GB RAM.
- `BACKEND_BASELINE.md` — synthetic before/after benchmark + Python tests.
- `FRONTEND_BASELINE.md` — artifact/microbench baseline + 2026-12-24 frontend
  changes/tests.
- `LOW_RESOURCE_ARCHITECTURE.md` — topology, caches, CSS profile, invariants.
- `DEPLOYMENT_GUIDE.md` — conditional target deployment steps and gates.
- `evidence/` — raw dev-host JSON/hardware captures.
- `deploy/low-resource/` (repo root) — compose/config templates, optional
  systemd unit, backup/rollback guide.

### New commands

```bash
# Read-only target hardware capture (validated on dev host only)
bash scripts/performance/hardware-discover.sh --out /tmp/dc5100-hardware.txt

# Deterministic backend benchmark (synthetic HA stubs, dev host)
python3 scripts/performance/backend_benchmark.py --rounds 5 \
  --json /tmp/opencode/perf/backend.json

# Read-only HA PID resource sampler for target soak
bash scripts/performance/ha-runtime-sampler.sh \
  --pid "$(docker inspect -f '{{.State.Pid}}' homeassistant)" \
  --out /tmp/opencode/perf/dc5100-soak.csv --interval 5
```

Use system `python3` for pytest (`.venv` lacks pytest/HA packages). For
targeted frontend tests use
`pnpm exec vitest run --config test/vitest.config.ts <files>` because
`pnpm test -- <files>` timed out in this environment.
