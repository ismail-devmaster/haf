# Performance-Critical Architecture (Domolux / HA Frontend)

## Runtime shape

- **Entry**: `src/entrypoints/app.ts` / `src/entrypoints/core.ts` (HA app shell + core).
- **State core**: `src/state/connection-mixin.ts` subscribes to HA WebSocket collections (entities, entity registry display, devices, areas, floors, config, services, panels, etc.) and updates `hass`.
- **State display**: `src/state/state-display-mixin.ts` computes locale/entity formatting functions when relevant hass slices change.
- **UI framework**: Lit-based web components (`ha-*`, `hui-*`, dialogs, panels).
- **Dashboards**: Lovelace panels/cards under `src/panels/lovelace/`.
- **Domolux-specific areas observed**: Domolux branding/onboarding strings, Domolux roles config panel (`src/panels/config/domolux-roles/`), custom distribution card, custom wake-word integration assets.

## Hot paths

1. **WebSocket entity state updates** (`subscribeEntities` -> `_updateHass({ states })`)
   - Frequency: high (every state change). Must remain real-time.
2. **Registry display updates** (`subscribeEntityRegistryDisplay`)
   - Builds entity map and uses `preserveUnchangedRecord` + `deepEqual` to preserve identity.
   - Cost scales with registry size.
3. **Format function recomputation** (`state-display-mixin`)
   - Runs when locale/config/registries change; should not race or apply stale results.
4. **Lovelace rendering**
   - Card/config changes and `hass.states` updates trigger Lit updates; expensive cards amplify cost.
5. **CSS effects**
   - Backdrop filters/blur/shadows/animations can be costly on low-end tablets (A9+ class).

## Optimization rules

- Optimize only measured hotspots.
- Preserve HA WebSocket correctness and real-time behavior.
- Keep Domolux visual identity; prefer cheaper equivalent effects.
- Prefer identity-stable data (`preserveUnchangedRecord`) over broad re-renders.
- Avoid breaking RTL, themes, custom cards, or HA routing.
