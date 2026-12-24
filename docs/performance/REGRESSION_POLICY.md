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
