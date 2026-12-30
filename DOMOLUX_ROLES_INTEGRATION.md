# DOMOLUX Roles Integration Contract

This document defines the stable integration contract between the Domolux Roles
Home Assistant integration (`custom_components/domolux_roles/`) and independent
DOMOLUX HTML applications. It is implemented by:

| File                                            | Purpose                                                                                                                                             |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `custom_components/domolux_roles/bridge_api.py` | Backend WebSocket commands for current-user context, live context subscriptions, and composite permission updates.                                  |
| `domolux-roles-bridge.js`                       | Standalone browser ES module that wraps the contract with validation, typed errors, subscription cleanup, and reconnect refresh.                    |
| `test-roles-integration.html`                   | Standalone integration lab page to verify connection, context display, live updates, and permission updates against a real Home Assistant instance. |
| `tests/test_domolux_bridge_api.py`              | Security, contract, validation, atomicity, and subscription regression tests.                                                                       |

The integration remains the single source of truth for identity,
authorization, and policy storage. The bridge does not replace or duplicate
existing role authorization; all reads and writes are authorized and validated
by Home Assistant and the existing Domolux Roles backend.

---

## 1. Hosting and installation

The HTML application and `domolux-roles-bridge.js` can be hosted anywhere that
can open an authenticated WebSocket to Home Assistant:

- Serve the files from Home Assistant by copying them under
  `/config/www/domolux-roles-bridge/` (for example
  `domolux-roles-bridge.js` and `test-roles-integration.html`) and opening
  `https://<your-ha>/local/domolux-roles-bridge/test-roles-integration.html`.
- Or serve them from any HTTPS/HTTP site that can reach Home Assistant's
  WebSocket endpoint `ws(s)://<host>/api/websocket`.

Then import the bridge module from your application:

```js
import { DomoluxRolesBridge } from "./domolux-roles-bridge.js";
```

The bridge requires an **already authenticated** Home Assistant connection or
`hass` object (for example the object exposed by Home Assistant frontend
panels/integrations, or a `home-assistant-js-websocket` connection).

---

## 2. Quick start

```js
import {
  DomoluxRolesBridge,
  isDomoluxBridgeError,
} from "./domolux-roles-bridge.js";

// `hass` may be a Home Assistant hass object (with hass.callWS /
// hass.connection.subscribeMessage) or an authenticated connection object.
const bridge = new DomoluxRolesBridge(hass);

// Current-user context (server-derived identity; no client identity fields).
const context = await bridge.getContext();

if (context.identity.is_father) {
  // show family/permission management UI
}

// Live updates for the current connection.
const subscription = await bridge.subscribeContext(
  (event) => {
    // event = { event: "context_changed", reason, context }
    renderContext(event.context);
  },
  {
    onError: (error) => {
      showError(error.code, error.message);
    },
  }
);

renderContext(subscription.context);

// later: await subscription.unsubscribe();

// Father-only composite permission update (server enforces authorization).
const result = await bridge.updatePermissions({
  user_id: "22222222-2222-4222-8222-222222222222",
  default_access_level: "read",
  set_entity_rules: [
    {
      target_type: "entity",
      target_id: "light.kitchen",
      access_level: "control",
      rule_id: "rule-light-kitchen",
    },
  ],
});
// result = { success: true, permissions, policy_revision }
```

---

## 3. Security model and identity rules

### 3.1 Server-derived identity

- Identity, role, capabilities, and effective permissions are derived by the
  backend exclusively from `connection.user` (the Home Assistant authenticated
  WebSocket session) and the authoritative Domolux Roles store.
- Client-supplied values such as `user_id`, `role`, `is_admin`, `token`, or
  localStorage/sessionStorage data are **never** accepted as caller identity.
- The context commands ignore unknown/forged client fields; they only read the
  authenticated connection.
- `domolux/bridge/permissions/update` accepts a `user_id` only as the **target
  managed family member** of a Father-authorized operation; it is never used as
  the caller's identity.
- The admin permission mutation relies on the existing `_require_father`
  guard, target-member verification, atomic mutation helper, HA group sync,
  and revocation ordering. There is no second role system.
- The current-user context API is separate from admin APIs. A Child or
  unmanaged user never receives unrestricted admin policy, other users'
  permissions, or any ability to self-promote.

### 3.2 Shared-token limitation (important)

Home Assistant access tokens authenticate as **one Home Assistant user**. A
single shared token or shared browser login therefore always resolves to the
same one HA user and the same Domolux role/identity:

- To use per-person Domolux roles (for example Father and Child), each person
  must connect with their own Home Assistant user account/session (or their own
  user token in development).
- Do not expect multiple roles from one token or from changing client-side
  values. Role changes must be made on the server by an authorized HA user.
- Never persist a token or role in `localStorage`/`sessionStorage` as an
  identity source.

### 3.3 Default-deny and inactive users

- Unmanaged/standard users with no stored rules receive default-deny:
  `all_access: false`, `default_access_level: "none"`, and empty rules.
- Disabled HA users and suspended/disabled managed family members resolve to
  `identity.active: false`, `permissions` with `all_access: false` and
  `default_access_level: "none"`, empty rules, and all capabilities false.
- The context endpoints fail closed on malformed or missing authenticated
  connection identity: `not_authenticated` or `unauthorized`.

---

## 4. WebSocket command: `domolux/bridge/context/get`

Request:

```json
{
  "id": 1,
  "type": "domolux/bridge/context/get"
}
```

Success result:

```json
{
  "context": {
    "schema_version": 1,
    "user": {
      "id": "22222222-2222-4222-8222-222222222222",
      "display_name": "Kid Account",
      "username": "kid"
    },
    "identity": {
      "role": "user",
      "identity_kind": "child",
      "is_father": false,
      "is_admin": false,
      "is_owner": false,
      "is_managed_member": true,
      "member_status": "ACTIVE",
      "active": true,
      "father_assigned": true
    },
    "capabilities": {
      "can_manage_father_assignment": false,
      "can_manage_family": false,
      "can_manage_permissions": false,
      "can_manage_views": false,
      "can_read_catalog": false,
      "can_preview_as_child": false,
      "can_read_own_permissions": true,
      "can_read_own_views": true,
      "can_subscribe_context": true
    },
    "permissions": {
      "all_access": false,
      "default_access_level": "read",
      "entity_rules": {},
      "view_rules": {}
    },
    "policy_revision": 4,
    "revisions": {
      "profile": 4,
      "registry": 0,
      "catalog": 0
    },
    "generated_at": "2026-12-29T16:00:00.000000+00:00"
  }
}
```

### 4.1 Context schema

`schema_version` is currently `1`. Consumers should fail closed (refuse to
trust) unknown schema versions or malformed payloads.

| Field                        | Type                   | Meaning                                                                                                                              |
| ---------------------------- | ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `user.id`                    | string                 | Authenticated Home Assistant user id.                                                                                                |
| `user.display_name`          | string                 | Managed family display name when present, else HA display name/username/id.                                                          |
| `user.username`              | string or null         | Managed family username when present, else HA username or null.                                                                      |
| `identity.role`              | `"father"` or `"user"` | Domolux app role. `"father"` only for a validated active Father who is not an HA admin/owner and not disabled.                       |
| `identity.identity_kind`     | string                 | Precedence: `"father"` > `"owner"` > `"admin"` > `"child"` > `"user"`.                                                               |
| `identity.is_father`         | boolean                | True only for validated active non-admin/non-owner Father assignment.                                                                |
| `identity.is_admin`          | boolean                | HA admin flag from auth/user registry (fallback connection user).                                                                    |
| `identity.is_owner`          | boolean                | HA owner flag from auth/user registry (fallback connection user).                                                                    |
| `identity.is_managed_member` | boolean                | Whether the user has a Domolux managed family member record.                                                                         |
| `identity.member_status`     | string or null         | Managed member status (`"ACTIVE"`, suspended/disabled/other backend status), null if unmanaged.                                      |
| `identity.active`            | boolean                | False when HA user is disabled/inactive or managed member status is not `ACTIVE` (HA admin/owner records are governed by HA status). |
| `identity.father_assigned`   | boolean                | Whether a Father assignment currently exists in the store.                                                                           |
| `policy_revision`            | integer                | Current `revisions.profile` value; changes on security-relevant policy/family/view/role updates.                                     |
| `revisions.profile`          | integer                | Monotonic profile/policy revision.                                                                                                   |
| `revisions.registry`         | integer                | Monotonic registry revision counter (reported for cache invalidation compatibility).                                                 |
| `revisions.catalog`          | integer                | Monotonic catalog revision counter (reported for cache invalidation compatibility).                                                  |
| `generated_at`               | ISO-8601 string        | Server generation time; excluded from subscription dedupe.                                                                           |

### 4.2 Effective `permissions`

`permissions` is the caller's own effective permission view only.

| Caller state                                            | `all_access` | `default_access_level`                                                 | `entity_rules` / `view_rules` |
| ------------------------------------------------------- | ------------ | ---------------------------------------------------------------------- | ----------------------------- |
| Inactive (disabled HA user or suspended managed member) | `false`      | `"none"`                                                               | `{}` / `{}`                   |
| Active Father, HA admin, or HA owner                    | `true`       | `"control"`                                                            | `{}` / `{}`                   |
| Active managed child or unmanaged user                  | `false`      | Stored `UserPermissionSet` default (default-deny `"none"` when absent) | Own stored rules only         |

Rule map shapes when present:

```json
{
  "entity_rules": {
    "rule-id": {
      "rule_id": "rule-id",
      "target_type": "entity | device | area",
      "target_id": "light.kitchen",
      "access_level": "none | read | control",
      "created_at": "ISO-8601",
      "updated_at": "ISO-8601"
    }
  },
  "view_rules": {
    "living-room": {
      "view_path": "living-room",
      "effect": "allow | deny",
      "access_level": "none | read | control",
      "created_at": "ISO-8601",
      "updated_at": "ISO-8601"
    }
  }
}
```

### 4.3 `capabilities`

Capabilities are **UI hints** derived from the caller's server-side state; the
server remains authoritative for every operation.

| Capability                     | True when                             |
| ------------------------------ | ------------------------------------- |
| `can_manage_father_assignment` | Active AND (HA admin OR HA owner)     |
| `can_manage_family`            | Active AND validated Father           |
| `can_manage_permissions`       | Active AND validated Father           |
| `can_manage_views`             | Active AND validated Father           |
| `can_read_catalog`             | Active AND validated Father           |
| `can_preview_as_child`         | Active AND (Father OR admin OR owner) |
| `can_read_own_permissions`     | Active                                |
| `can_read_own_views`           | Active                                |
| `can_subscribe_context`        | Active                                |

---

## 5. WebSocket command: `domolux/bridge/context/subscribe`

Request:

```json
{
  "id": 11,
  "type": "domolux/bridge/context/subscribe"
}
```

Immediate success result:

```json
{
  "subscribed": true,
  "context": { "...": "same context schema as context/get" }
}
```

Subsequent server events on the same command id:

```json
{
  "event": "context_changed",
  "reason": "permission.updated",
  "context": { "...": "recomputed context schema" }
}
```

### 5.1 Subscription behavior

- The backend subscribes to Home Assistant bus events:
  `domolux_permissions_updated`, `domolux_role_changed`,
  `domolux_family_changed`, `domolux_view_updated`, and
  `domolux_context_changed`.
- The backend recomputes the caller's context from the store after relevant
  events and sends a `context_changed` event only when the serialized context
  (excluding the volatile `generated_at`) actually differs. Duplicate bus
  events are deduplicated.
- Relevance rules:
  - `domolux_permissions_updated`: only when `data.user_id` is the subscriber.
    Permission streams never leak another user's changes.
  - `domolux_role_changed` / `domolux_family_changed`: relevant when
    `data.user_id` is the subscriber, or for active privileged observers
    (Father/admin/owner) when a non-empty `data.user_id` is present.
  - `domolux_view_updated`: relevant to subscribers.
  - `domolux_context_changed`: relevant when `data.user_id` is absent, the
    subscriber, or a privileged observer receives a targeted event.
- `reason` is taken from event data `reason` if present; otherwise defaults:
  `permissions_updated`, `role_changed`, `family_changed`, `view_updated`,
  `context_changed`. Permission mutations through the revocation orchestrator
  may emit values such as `permission.updated` or `permission.reduced`.
- Subscriptions register with `DomoluxSessionRegistry` (`kind: "context"`,
  notify callback). Session registry rescans call `notify`, producing a
  recomputed context event with reason `subscription_refresh`.
- Cleanup: unsubscribing removes all bus listeners and registry tracking.
  Home Assistant automatically invokes cleanup when the WebSocket connection
  closes. No leaked listeners or cross-connection context updates remain.
- The initial subscription call fails with `unauthorized` for an
  unauthenticated/disabled connection, and with `access_denied` when the
  resolved context is inactive (`can_subscribe_context: false`). No listeners
  are registered on failure.

The JavaScript bridge wraps this command: it establishes the subscription
first, then fetches an initial `context/get` snapshot (buffering any event
arriving during setup and selecting the newer context), returns
`{ context, unsubscribe }`, and on a Home Assistant connection `ready` event
after reconnect refreshes the snapshot, delivering a `connection_ready` event
if the context changed.

---

## 6. WebSocket command: `domolux/bridge/permissions/update`

Request (composite, strict schema):

```json
{
  "id": 21,
  "type": "domolux/bridge/permissions/update",
  "user_id": "22222222-2222-4222-8222-222222222222",
  "default_access_level": "read",
  "remove_entity_rules": ["rule-old"],
  "set_entity_rules": [
    {
      "target_type": "entity",
      "target_id": "light.kitchen",
      "access_level": "control",
      "rule_id": "rule-light-kitchen"
    }
  ],
  "remove_view_rules": ["old-view"],
  "set_view_rules": [
    {
      "view_path": "kids-room",
      "effect": "allow",
      "access_level": "read"
    }
  ]
}
```

### 6.1 Authorization and target rules

- Caller must be the active validated Domolux Father (`_require_father`). All
  other callers, including HA admins/owners who are not Father and managed
  children, receive `unauthorized` (`"Privilege error: Father role required."`).
- The target `user_id` must be a valid UUID (or 32-hex id accepted by
  `USER_ID_SCHEMA`) and must be a managed Domolux family member.
- Rejected targets:
  - Father target -> `cannot_target_father`
  - missing managed member -> `family_user_not_found`
  - managed record mapping to HA admin -> `cannot_target_admin`
  - managed record mapping to HA owner -> `cannot_target_owner`
  - orphaned managed record may return `family_user_orphaned`
- Client-side identity cannot self-promote; target checks and Father
  authorization happen server-side on the existing code path.

### 6.2 Strict payload fields

Only these top-level keys are accepted by the bridge payload (in addition to
WebSocket `id` and `type`): `user_id`, `default_access_level`,
`set_entity_rules`, `remove_entity_rules`, `set_view_rules`,
`remove_view_rules`, `reset`. Unknown top-level or nested fields are rejected.

| Field                  | Rules                                                                                                                                                                                                                                                                          |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `user_id`              | Required non-empty valid user id (target managed member).                                                                                                                                                                                                                      |
| `default_access_level` | Optional: `"none"`, `"read"`, or `"control"`.                                                                                                                                                                                                                                  |
| `set_entity_rules`     | Optional non-empty array (max 256). Item object has required `target_type` (`"entity"`, `"device"`, `"area"`), required `target_id` (string, 1–512 chars), required `access_level` (`"none"`, `"read"`, `"control"`), optional `rule_id` (string, 1–512 chars). No extra keys. |
| `remove_entity_rules`  | Optional non-empty array (max 256) of rule id strings; duplicate rule IDs rejected.                                                                                                                                                                                            |
| `set_view_rules`       | Optional non-empty array (max 64). Item object has required `view_path` (lowercase alphanumeric and hyphens, max 512 chars), required `effect` (`"allow"` or `"deny"`), optional `access_level` (`"none"`, `"read"`, `"control"`). No extra keys.                              |
| `remove_view_rules`    | Optional non-empty array (max 64) of view path strings; duplicate paths rejected.                                                                                                                                                                                              |
| `reset`                | Optional boolean. `reset: true` must be the only mutation. `reset: false` requires at least one other mutation field.                                                                                                                                                          |

General rules:

- At least one mutation field is required.
- Empty mutation lists are rejected.
- Non-boolean `reset` values are rejected.
- Malformed user ids, view paths, enums, non-string values, unknown keys, and
  oversized lists are rejected with `invalid_input` (or `invalid_format` when
  Home Assistant's WebSocket schema rejects the message before the handler;
  both fail closed). The backend also performs explicit Python validation so
  direct callers and tests get the same strict behavior.
- Home Assistant WebSocket schema validation uses strict JSON types: booleans
  must be real booleans and arrays must be real JSON arrays.

### 6.3 Mutation semantics and atomicity

The backend applies the composite update through the existing per-user locked
atomic mutation routine (`_execute_atomic_permission_mutation`):

1. Acquire the per-target user lock.
2. Snapshot the current `UserPermissionSet`.
3. Build the candidate in memory and apply validated mutations:
   - `reset: true` sets default to `"none"` and clears entity and view rules.
   - Removals run before sets.
   - `remove_entity_rules` requires the rule id to exist, otherwise
     `rule_not_found` is raised before HA sync/persistence. Removing a rule also
     purges other duplicate rules for the same `(target_type, target_id)`.
   - `set_entity_rules` reuses an explicit `rule_id`, else an existing rule id
     for the same target, else generates `rule_<target_type>_<8 hex chars>`.
     Setting a target replaces duplicate rules for that target and rejects
     entity rule count above 256.
   - `remove_view_rules` requires the view path to exist, otherwise
     `rule_not_found` is raised before HA sync/persistence.
   - `set_view_rules` normalizes effect/access level like the existing
     permission API:
     - omitted `access_level`: `allow` -> `control`, `deny` -> `none`
     - `access_level` `"read"`/`"control"` -> `effect: "allow"` with that level
     - `access_level` `"none"` -> `effect: "deny"`, `access_level: "none"`
     - view rule count above 64 rejected.
4. Synchronize and verify the HA managed group policy through the existing
   adapter.
5. Persist through the ordered revocation orchestrator when present (or bump
   profile revision and save directly in a fallback environment).
6. On HA sync/verification failure or store persistence failure, roll back HA
   policy/store state to the old snapshot and return an error. No partial
   permission update is reported as success.

Success result:

```json
{
  "success": true,
  "permissions": {
    "user_id": "22222222-2222-4222-8222-222222222222",
    "default_access_level": "control",
    "entity_rules": { "...": {} },
    "view_rules": { "...": {} },
    "updated_at": "2026-12-29T16:05:00+00:00"
  },
  "policy_revision": 5
}
```

`permissions` is the complete new `UserPermissionSet.to_dict()` and
`policy_revision` is the new profile revision. The response is returned only
after the update is persisted. Related permission events notify that target's
own context subscriber (and session registry/revocation watchers); the target
recomputes its context on the next event/delivery.

---

## 7. Error contract

Home Assistant WebSocket errors are objects of the form:

```json
{ "code": "invalid_input", "message": "Unknown field(s): ['role']" }
```

In `domolux-roles-bridge.js`, promises reject with a `DomoluxBridgeError`
instance exposing:

- `error.name === "DomoluxBridgeError"`
- `error.code` — stable machine-readable code
- `error.message` — human-readable message
- `error.command` — WebSocket command involved when known (or null)
- `error.cause` — original error object/value when wrapped

Known codes:

| Code                       | Source              | Meaning                                                                                                                |
| -------------------------- | ------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `not_authenticated`        | backend             | Connection has no valid authenticated user id.                                                                         |
| `unauthorized`             | backend/HA          | Disabled/unauthenticated connection, or caller is not active Father for permission update.                             |
| `access_denied`            | backend             | Subscription requested by an inactive account.                                                                         |
| `invalid_format`           | HA WebSocket schema | Message failed schema validation before the handler (unknown fields, wrong types, out of range).                       |
| `invalid_input`            | backend/bridge      | Invalid payload, unknown fields, empty/oversized lists, invalid enum/path, duplicate removal IDs, reset conflict, etc. |
| `rule_not_found`           | backend             | Removal referenced a missing entity rule id or view path.                                                              |
| `family_user_not_found`    | backend             | Target is not a managed Domolux family member.                                                                         |
| `family_user_orphaned`     | backend             | Target managed member is orphaned.                                                                                     |
| `cannot_target_father`     | backend             | Target is the Father account.                                                                                          |
| `cannot_target_admin`      | backend             | Target maps to an HA admin account.                                                                                    |
| `cannot_target_owner`      | backend             | Target maps to an HA owner account.                                                                                    |
| `permission_denied`        | backend             | Existing permission enforcement denial.                                                                                |
| `internal_error`           | backend             | Store/transaction/internal failure (details may be included in message).                                               |
| `connection_unavailable`   | bridge              | Provided source does not expose a usable HA connection/`callWS`.                                                       |
| `subscription_unsupported` | bridge              | Connection does not expose `subscribeMessage`.                                                                         |
| `invalid_response`         | bridge              | Backend response/event failed contract validation (or unsupported schema version).                                     |
| `callback_error`           | bridge              | Consumer `onEvent` callback threw (reported via `onError`).                                                            |
| `unknown_error`            | bridge              | Unexpected non-standard error value.                                                                                   |

Home Assistant connection errors such as `connection_lost` are preserved with
their original code when thrown by the underlying connection.

Bridge API convenience helpers exported:

```js
import {
  DOMOLUX_BRIDGE_COMMANDS,
  DOMOLUX_ERROR_CODES,
  DOMOLUX_CONTEXT_SCHEMA_VERSION,
  DOMOLUX_ROLES_BRIDGE_VERSION,
  DomoluxBridgeError,
  isDomoluxBridgeError,
  toDomoluxBridgeError,
  assertValidContext,
  DomoluxRolesBridge,
  createDomoluxRolesBridge,
} from "./domolux-roles-bridge.js";
```

---

## 8. Browser bridge API (`domolux-roles-bridge.js`)

### 8.1 Construction

Accepted forms:

```js
new DomoluxRolesBridge(hass); // HA hass object with callWS + connection.subscribeMessage
new DomoluxRolesBridge(connection); // home-assistant-js-websocket connection
new DomoluxRolesBridge({ hass }); // options form
new DomoluxRolesBridge({ connection, eventTarget, onError });
new DomoluxRolesBridge(hass, {
  callWS,
  subscribeMessage,
  eventTarget,
  onError,
});
```

Transport resolution order:

- `callWS`: explicit override -> source `callWS`/`sendMessagePromise` -> `hass.connection.callWS`
- `subscribeMessage`: explicit override -> source `subscribeMessage` -> `hass.connection.subscribeMessage`
- reconnect event target: explicit `eventTarget` -> source connection with `addEventListener`/`removeEventListener`

Construction throws `DomoluxBridgeError` with code `connection_unavailable` when
no callable `callWS` can be resolved. `subscribeContext` throws
`subscription_unsupported` when no `subscribeMessage` is available.

### 8.2 `bridge.getContext()`

Calls `domolux/bridge/context/get`, validates the response is a schema-version
1 context, and returns the context object. Malformed responses throw
`invalid_response`; backend errors throw `DomoluxBridgeError` with the backend
code/message.

### 8.3 `bridge.subscribeContext(onEvent, { onError }?)`

- Validates `onEvent` is a function.
- Calls `domolux/bridge/context/subscribe`; establishes subscription before
  fetching the initial context snapshot.
- Buffers events during setup and returns the newer context in
  `{ context, unsubscribe }`; `onEvent` is invoked for subsequent changes with
  `{ event: "context_changed", reason, context }`.
- Deduplicates context payloads by stable serialization excluding
  `generated_at`.
- Validates every event payload; malformed events are reported to `onError` as
  `invalid_response` and do not crash the subscription.
- Invalid callback/event errors are reported to `onError`; exceptions thrown by
  `onEvent` are wrapped as `callback_error` and reported to `onError` without
  breaking the subscription.
- `unsubscribe()` is idempotent, removes bus/connection listeners, and awaits
  the underlying Home Assistant unsubscribe. Call it when the UI is destroyed or
  the connection changes.
- On a connection `ready` event after reconnect, calls `getContext()` again and
  delivers `context_changed` with reason `connection_ready` if the snapshot
  changed (bridge-local reason).

### 8.4 `bridge.updatePermissions(patch)`

- Applies local top-level strict checks (plain object, no unknown fields,
  non-empty `user_id`, at least one mutation, boolean `reset` rules,
  `default_access_level` enum, list fields are arrays), then calls
  `domolux/bridge/permissions/update`.
- Never includes a caller-provided `type`/`id` override from `patch`.
- Validates response shape and returns
  `{ success: true, permissions, policy_revision }`.
- Backend errors reject with `DomoluxBridgeError` preserving code/message, e.g.
  `unauthorized`, `rule_not_found`, `invalid_input`, `cannot_target_father`.

---

## 9. Integration lab page (`test-roles-integration.html`)

`test-roles-integration.html` is a standalone no-build test page for a real
Home Assistant instance. It:

1. Opens a WebSocket to `ws(s)://<HA host>/api/websocket` and authenticates with
   a token entered in the UI (kept only in page memory; never written to
   localStorage/sessionStorage).
2. Creates `DomoluxRolesBridge` over that authenticated connection.
3. Displays the current-user context, identity fields, capabilities, effective
   permissions, revisions, and raw JSON.
4. Supports `Refresh context`, `Subscribe live`, `Unsubscribe`, and an event
   log. Live subscription events update the context display.
5. Provides a strict JSON editor and example payloads for
   `domolux/bridge/permissions/update`, displays success/wrapped errors, and
   keeps the send button available to verify server-side `unauthorized`
   rejection for non-Father users.

Suggested manual verification:

1. Copy `domolux-roles-bridge.js` and `test-roles-integration.html` under HA
   `/config/www/domolux-roles-bridge/` and open
   `https://<ha>/local/domolux-roles-bridge/test-roles-integration.html`.
2. Connect with a **Child** Home Assistant user's token/session. Confirm
   `identity.identity_kind` shows `child`, `can_manage_permissions` is false,
   and only that child's own permissions appear.
3. Attempt a permission update as the Child and confirm the UI shows
   `unauthorized` with no store change (verify via another context refresh).
4. Connect with the **Father** user's token/session. Confirm
   `identity.is_father` is true and `can_manage_permissions` is true.
5. Subscribe live, then from the Father or another HA session change the
   child's permissions/family state or a view; confirm the appropriate context
   event updates the page for the affected connection and does not leak other
   users' changes to a Child.
6. As Father, send a composite payload targeting a managed child (obtain the
   child user id from existing Father-only family listing UI/API). Confirm
   success, updated permissions, incremented `policy_revision`, and target
   Child live context update.
7. Test invalid payloads (unknown field, empty list, invalid enum, missing rule
   id, `reset: true` with another mutation) and verify fail-closed errors and
   no partial change.

---

## 10. Automated tests and validation

Backend regression tests live in `tests/test_domulux_bridge_api.py` and cover:

- command registration
- context identity precedence, Father/Admin/Owner/Child/unmanaged cases,
  disabled and suspended inactive behavior, default-deny, client-forgery
  resistance
- context subscription initial result, listener cleanup, dedupe, self-only
  permission events, privileged relevance, view events, session-registry
  notify, disabled/inactive rejection
- composite update Father-only authorization, strict validation fail-closed
  behavior, reset, target verification, atomic rollback on missing rules and HA
  sync failure, orchestrator/fallback synchronization, response shape and
  revision behavior
- preservation of existing permission/view API event behavior via the full
  existing regression suite

Commands run in this repository (Python 3.14, mocked HA test harness):

```bash
PYTHONPATH=. pytest -q tests/test_domolux_bridge_api.py
# 20 passed

PYTHONPATH=. pytest -q tests --ignore=tests/performance
# 2687 passed, 77 warnings
```

Live staging/live Home Assistant validation is intentionally separate and
should be performed with `test-roles-integration.html` against a non-production
or approved staging instance using separate HA users for Father and Child.
