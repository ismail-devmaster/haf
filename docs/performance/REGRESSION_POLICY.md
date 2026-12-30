# Performance Regression Policy

## Principle

No performance-sensitive change is considered complete without evidence.

## Required for perf-related PRs

1. **Baseline**: capture before metrics (bundle baseline and/or microbench/browser benchmark as relevant).
2. **Change rationale**: name the bottleneck and why the change addresses it.
3. **After measurement**: same workload, same environment.
4. **Correctness checks**: relevant tests/lint/typecheck/build.
5. **Report**: include numbers, environment, and "not measured" items.

## Budgets / thresholds

- JS bundle bytes (`hass_frontend` total): warn at +1%, fail review at +2% unless justified.
- Top entry chunk size: no unexplained growth.
- Microbench hot utility regressions: >5% requires investigation (repeat runs first).
- Browser interaction metrics: >10% regression on median of >=5 runs blocks merge.
- Memory: no sustained growth across repeated navigation cycles.

## Noise handling

- Use >=5 runs for browser/microbench comparisons where possible.
- Compare medians; report min/max.
- Treat sub-threshold differences as inconclusive.

## CI recommendation

- Fast: bundle baseline compare on built artifacts (when build exists).
- Fast: microbench smoke run (informational/noisy-machine caution).
- Scheduled/manual: Playwright browser traces against staging HA with fixed dataset.
- Manual/required before release: tablet-class device smoke (A9+ target viewport/profile).

## Evidence artifact format

Store JSON outputs under `/tmp/opencode/perf/` locally or CI artifacts; summarize in PR/docs.
Include commit SHA, Node version, browser version, device/profile, and command used.

## Domolux 2026-12-24 low-resource additions

### Backend regression gate

Run when touching `permission_evaluator.py`, `view_api.py`, `view_store.py`,
`view_manager.py`, or permission caching:

```bash
python3 scripts/performance/backend_benchmark.py --rounds 5 \
  --json /tmp/opencode/perf/backend.json
python3 -m pytest tests/test_domolux_view_access_batch.py tests/test_domolux_permission_evaluator.py tests/test_domolux_view_api.py -q
```

- Compare medians on the same host with `>=5` rounds; treat <2× noise on
  synthetic cases as inconclusive.
- `checksum` and correctness counts must match baseline; any mismatch is a
  correctness failure regardless of speed.
- Cache invalidation tests must pass whenever view store mutations or
  dashboard mappings can change the derived entity map.
- Never present dev-host synthetic numbers as dc5100/target performance.

### Frontend regression gate

Run when touching Domolux view client, role subscriptions, dashboard/manage
panels, or family-manager CSS:

```bash
pnpm exec vitest run --config test/vitest.config.ts \
  test/data/domolux_view_client.test.ts \
  test/panels/domolux-dashboard/ha-domolux-dashboard.test.ts \
  test/data/domolux_roles.test.ts
```

Required behaviors protected:

- denied/malformed views never cached; cache scoped per user; event invalidation;
- no panel re-render on pure entity-state churn (same user/connection);
- stale route responses ignored; disconnect releases subscriptions;
- permission revocation still unmounts content immediately;
- reduced-motion/reduced-transparency CSS does not alter default layout/features.

### Target validation gate (before claiming dc5100 feasibility)

- Capture `hardware-discover.sh` output, `ha-runtime-sampler.sh` soak CSV,
  `docker stats`, image tag/digest and distro/kernel.
- Label all target numbers **Measured** only after collection on the target;
  otherwise use **Estimated/Blocked**.
- Minimum gates: no OOM kills, no sustained swap thrash, clean SQLite shutdown
  (no unfinished-session/corrupt DB warnings), Domolux permission/RTL/Arabic/
  realtime flows working from a modern browser, 24h stability.
- Official HAOS compatibility must not be claimed for legacy-BIOS/1 GB targets.

### Validation caveats

- `pnpm lint:types` must be run without file arguments. At the time of this
  pass it fails on pre-existing `test/state/state-display-mixin.test.ts`
  diagnostics unrelated to Domolux changes; do not hide new diagnostics inside
  that baseline.
- `ha-domolux-family-manager.ts` carries pre-existing ESLint/Prettier debt on
  untouched lines; keep new changes scoped and formatted.
- Targeted `pnpm test -- ...` timed out in this environment; use
  `pnpm exec vitest run --config test/vitest.config.ts <files>`.
- Use system `python3` (3.14.7) for pytest; `.venv` lacks pytest/HA packages.
