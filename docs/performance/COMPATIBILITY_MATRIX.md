# Domolux Compatibility Matrix

Date: 2026-12-24
Target context: HP Compaq dc5100 (user-reported Pentium 4 630, 1 GB RAM,
80 GB HDD, legacy BIOS). Target values are unverified; see `HARDWARE_PROFILE.md`.

## Installation / runtime matrix

| Component / path                         | Status                          | Evidence / requirement                                                                                                                                    | Action on dc5100                                                                  |
| ---------------------------------------- | ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| Official HAOS **generic x86-64**         | **Incompatible**                | Mini-PC prerequisites: 64-bit + **UEFI boot**, >=32 GB drive with 512-byte logical sectors. HAOS defconfig builds GRUB EFI only. Target is legacy BIOS.   | Do not install; do not build custom HAOS image.                                   |
| Official HAOS as VM                      | **Incompatible**                | VM minimum 2 GB RAM / 2 vCPUs + UEFI; CPU has no VT-x.                                                                                                    | Not viable.                                                                       |
| HA Supervised on Linux                   | **Not recommended/blocked**     | Supervisor stack expects supported Debian environment; extra RAM/CPU overhead on 1 GB.                                                                    | Avoid; use Container.                                                             |
| **HA Container (Core)**                  | **Conditional — primary**       | Docker Engine >=23.0.0; no Apps/Supervisor; official docs do not list 1 GB legacy BIOS as supported. Still needs target smoke/stability proof.            | Try only after hardware discovery; run acceptance gates.                          |
| HA Core in Python venv                   | **Conditional fallback**        | Core 2026.12.3 requires Python >=3.14.2; you manage OS/Python/deps.                                                                                       | Only if Container fails or user prefers no Docker; higher maintenance.            |
| Domolux custom integration               | **Runs on HA Core/Container**   | `manifest.json` dependencies `http`, `frontend`; `requirements: []`; ships Python integration + static frontend assets.                                   | Copy `custom_components/domolux_roles/` into `config/custom_components/`.         |
| Domolux integration via Add-on store     | **Incompatible with Container** | Container has no App store; integration is installed as a custom component, not an add-on. Existing `INSTALL.md` wording "Add-ons" is HAOS-oriented.      | Install via Settings > Devices & services > Add integration, or config entry.     |
| Domolux frontend assets                  | **Client-side**                 | `custom_components/domolux_roles/frontend/` is served by HA static path; JS runs in the browser, not on the P4 server.                                    | Rebuild/deploy assets on dev host if changed (`pnpm build:domolux`); copy folder. |
| Domolux realtime WebSocket / UI features | **Preserved**                   | Core WebSocket subscriptions and panel logic unchanged semantically; tests cover permission revocation, cache invalidation, RTL/Arabic content untouched. | Validate from a modern browser after deploy.                                      |
| Python 3.11+ (integration docs)          | **Superseded by HA Core**       | Domolux docs say Python 3.11+, but HA Core 2026.12.3 requires Python >=3.14.2; use the HA image/venv.                                                     | No separate Python needed with Container.                                         |
| jemalloc in HA Container                 | **Compatible / default**        | Official docs: HA Container uses jemalloc; disable with `DISABLE_JEMALLOC` only if page-size error occurs.                                                | Leave default; do not disable unless logs demand it.                              |
| Docker Desktop                           | **Incompatible**                | Official docs: must use Docker Engine; Desktop unsupported.                                                                                               | Use Linux Docker Engine/Compose v2.                                               |
| 512-byte logical sectors                 | **Likely compatible**           | Official HAOS requires 512n/512e; 2005-era 80 GB HDD usually 512-byte logical, but unverified.                                                            | Verify `lsblk -o LOG-SEC`; relevant mainly to HAOS/disk formatting.               |
| 1 GB RAM vs 2 GB baseline                | **Below minimum / conditional** | Official VM minimum is 2 GB. Container without Supervisor/Apps is lighter but budget max still exceeds 1 GB (see `MEMORY_BUDGET.md`).                     | Pass acceptance gates or upgrade RAM; avoid extra services.                       |

## Hardware capability matrix

| Capability                    | Target status                              | Requirement / impact                                                                 |
| ----------------------------- | ------------------------------------------ | ------------------------------------------------------------------------------------ |
| 64-bit execution (`lm`)       | Expected yes (Pentium 4 630 EM64T); verify | HA Container image is x86-64; required.                                              |
| SSE2                          | Expected yes; verify                       | Baseline x86-64 requirement.                                                         |
| SSSE3 / SSE4.1 / SSE4.2 / AVX | Expected no; verify                        | Modern x86-64-v2/v3 binaries may fault; test base OS and container image on target.  |
| POPCNT / CMPXCHG16B           | Expected no/unknown; verify                | x86-64-v2 features; choose legacy-compatible OS build and prove container startup.   |
| VT-x                          | Expected no                                | No hardware virtualization; HAOS VM not viable.                                      |
| UEFI boot                     | Expected no (legacy BIOS)                  | Rules out official HAOS generic x86-64.                                              |
| RAM 1 GB                      | Reported                                   | Below 2 GB official baseline; see `MEMORY_BUDGET.md`.                                |
| Storage 80 GB HDD             | Reported                                   | Capacity sufficient; speed/reliability/SMART need verification; avoid heavy logging. |
| Network                       | Unknown                                    | Needs wired Ethernet for stable server; verify driver/link.                          |
| Modern browser client         | Separate device                            | Required for usable dashboard; server CPU does not render frontend.                  |

## Domolux security / behavior compatibility checks

Preserved in this pass (covered by tests):

- Entity redaction in `domolux/view/get` remains fail-closed; batch path falls
  back to per-entity evaluation for non-`DomoluxPermissionEvaluator`.
- View-to-entity cache invalidates on view store mutation (`revision/touch`) and
  dashboard mapping changes; permission grants are re-read per request.
- Frontend view cache is scoped by authenticated user; denied/malformed views
  are never cached; permission revocation still immediately unmounts content.
- Real-time WebSocket subscriptions remain active; subscription cleanup handles
  late async resolution without leaks/double-unsubscribe.
- Arabic/English strings, RTL, panels and CSS visual identity remain; low-resource
  CSS only activates under `prefers-reduced-transparency`/`prefers-reduced-motion`.
