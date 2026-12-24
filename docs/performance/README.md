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
