# Low-Resource Architecture — Domolux on Legacy x86-64

Date: 2026-12-24
Scope: architecture for running the Domolux/Home Assistant backend on the
HP Compaq dc5100 class machine (reported Pentium 4 630, 1 GB RAM, 80 GB HDD,
legacy BIOS) **if** physical validation passes. No feature removal or security
shortcuts are part of this design.

## 1. Topology

```
Modern browser client (tablet/phone/PC)
  |  HTTP 8123 / WebSocket (real-time states, Domolux permissions/views)
  v
Lightweight 64-bit legacy-BIOS Linux host (dc5100)
  |- Docker Engine (>=23) + Compose v2
  |- Home Assistant Container (Core only, no Supervisor, no Apps)
  |    |- custom_components/domolux_roles (Python integration)
  |    |- static Domolux frontend assets under /api/domolux_roles/frontend
  |    \- SQLite recorder DB + .storage (on 80 GB HDD)
  \- system services kept minimal (sshd/journald capped; no desktop)
```

- **Server responsibilities:** Python event loop, WebSocket API, permission
  enforcement, persistence, static asset serving.
- **Client responsibilities:** Lit web components rendering, dashboard DOM,
  CSS blur/animation (subject to user reduced-motion/transparency preferences).
- **Why Container:** HAOS generic x86-64 requires UEFI (incompatible) and a
  2 GB RAM / 2 vCPU baseline; Supervisor/Apps add memory and CPU. Container
  runs HA Core directly with Docker Engine >=23 and avoids the Supervisor/Apps
  stack. Trade-off: **no Apps** (accepted explicitly, documented in
  `COMPATIBILITY_MATRIX.md`).
- **Network:** host networking for mDNS/discovery compatibility and port 8123;
  firewall only port 8123/22 on LAN as needed. No cloud dependency for Domolux.

## 2. Runtime resource controls

| Area       | Control                                                                                         | Rationale                                                        |
| ---------- | ----------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| Memory     | Avoid `default_config:`; load explicit integrations; no Apps/auxiliary services                 | See `MEMORY_BUDGET.md`; 1 GB leaves little headroom              |
| Recorder   | `purge_keep_days: 7`, `auto_repack: false`, `commit_interval: 30`, exclude noisy domains/events | Fewer SQLite writes/locks and slower HDD I/O amplification       |
| Logs       | Docker `json-file` max-size 10 MB × 3; logger default `warning`; cap journald                   | Protect 80 GB disk and reduce I/O                                |
| Shutdown   | Compose `stop_grace_period: 60s`                                                                | Clean SQLite shutdown; avoids corrupt DB warnings                |
| Swap       | Optional small swap only as OOM safety net; not performance                                     | Swap on HDD is very slow; do not rely on it                      |
| CPU        | Single Core process; no Supervisor updater/App containers; no desktop; maybe `nice`/CPUWeight   | P4 630 has 1 core/2 threads; leave headroom for WebSocket/UI     |
| Allocation | Keep HA Container default jemalloc; `DISABLE_JEMALLOC` only for page-size errors                | Official docs: jemalloc is default for memory/runtime efficiency |
| Storage    | Keep root/data below ~75% used; monitor SMART if authorized                                     | Old 80 GB HDD failure/latency risk                               |

## 3. Domolux backend architecture optimizations

### Request-scoped entity evaluation

`DomoluxPermissionEvaluator` builds an immutable `EntityEvaluationContext`
once per WebSocket request:

- father/admin status (one async user lookup per request),
- user permission grants snapshot,
- view→entity topology map.

`ws_view_get` collects all requested `(entity_id, required_access)` bindings,
evaluates them via `evaluate_entities_access()`, then filters card bindings.
Fail-closed semantics are unchanged; a denied entity is dropped exactly as
before. Custom/mock evaluators that are not `DomoluxPermissionEvaluator` keep
the original per-entity await path.

### Derived topology cache with invalidation

`_get_view_entity_map()` builds the mapping from Domolux view store cards plus
`dashboard_view_entities` (Lovelace/custom dashboards). It is cached and keyed
by:

- view store object identity and monotonic revision (`DomoluxViewStore.revision`,
  incremented by add/remove/load/reset/error paths and `touch()` after
  `DomoluxViewManager` card add/remove),
- dashboard mapping identity/size signature.

Permission changes are **not** cached: `grants` are read per request from
`DomoluxRoleStore`, and revoked permissions remain enforced immediately.
`invalidate_view_entity_map_cache()` is available for explicit invalidation.

### Security invariants preserved

- Entity binding redaction still happens server-side before `send_result`.
- Children/non-admin users never receive disallowed entity bindings.
- View access checks remain per request (`evaluate_view_access`).
- Existing revocation/read/service/registry guards and storage boundaries are
  untouched.

## 4. Domolux frontend architecture for low-resource use

- **Avoid hass-churn re-renders:** dashboard/manage panels only treat `hass` as
  changed when user or connection identity changes; entity state updates flow
  through existing Lit bindings rather than re-rendering the whole panel tree.
- **Bounded network work:** per-user cache prevents redundant view fetches;
  request tokens drop stale out-of-order responses; same-path refresh is
  deduplicated; disconnect releases subscriptions and in-flight requests.
- **Subscription safety:** async subscribe functions handle unsubscribe-before-
  resolve and prevent duplicate unsubscription, avoiding leaked listeners.
- **Cheap rendering profile:** honoring OS/browser reduced-transparency and
  reduced-motion removes costly backdrop blur/animation while keeping layout,
  Arabic/English copy, RTL and all controls intact.
- **No feature removal:** dashboard, manage, family manager, permission
  dialogs, real-time revocation watcher, and security behavior remain.

## 5. What is intentionally not done

- No custom HAOS image or legacy-BIOS patch (unsupported, unrequested risk).
- No removal/simplification of Domolux features or permission checks.
- No aggressive hard memory limit that causes OOM kills by default; tune only
  after target measurements.
- No browser/tablet "optimization" claims without profiling evidence.
- No target benchmarks claimed from dev-laptop synthetic tests.

## 6. Scale / upgrade path

If the dc5100 fails acceptance gates (see `HARDWARE_FEASIBILITY.md`), identify
the exact bottleneck:

- **CPU instruction fault:** need x86-64-v2 CPU or rebuild legacy-compatible
  userspace/image (still no HAOS without UEFI).
- **RAM/OOM:** upgrade to at least 2 GB; official HAOS/VM path then becomes
  eligible only with UEFI.
- **Disk I/O:** replace HDD with SSD (SATA/IDE adapter as applicable) or reduce
  recorder load further.
- **Need HA Apps/one-click backups:** requires UEFI-capable hardware (official
  HAOS) or an external host; dc5100 is not a supported target.
