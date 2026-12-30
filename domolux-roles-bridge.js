// ============================================================================
// DOMOLUX Roles Bridge
// ============================================================================
//
// A standalone browser bridge between an independent DOMOLUX HTML application
// and the Domolux Roles Home Assistant integration (`custom_components/
// domolux_roles`). It consumes only the documented WebSocket API:
//
//   domolux/bridge/context/get          current-user context (read)
//   domolux/bridge/context/subscribe    live current-user context (read)
//   domolux/bridge/permissions/update   Father-only composite mutation (admin)
//
// SECURITY CONTRACT
// -----------------
// * The bridge NEVER accepts a role, user id, or token as caller identity.
//   Identity is resolved by Home Assistant from the authenticated WebSocket
//   connection on the server. Client-side fields are display hints only.
// * The bridge does not replace or duplicate backend authorization. Every
//   read and write is authorized and validated by the server. Capabilities
//   in the context are for UI presentation; the server remains authoritative.
// * A shared Home Assistant access token authenticates as ONE Home Assistant
//   user. To use different Domolux roles (Father, Child, Admin), each person
//   must connect with their own Home Assistant user session/account.
// * Never persist or infer identity in localStorage/sessionStorage. Pass an
//   already authenticated Home Assistant WebSocket connection or a `hass`
//   object.
//
// QUICK USE
// ---------
//   import {
//     DomoluxRolesBridge,
//     DomoluxBridgeError,
//   } from "./domolux-roles-bridge.js";
//
//   const bridge = new DomoluxRolesBridge(hass); // HA hass or authenticated connection
//   const context = await bridge.getContext();
//
//   const subscription = await bridge.subscribeContext(({ reason, context }) => {
//     render(context, reason);
//   }, { onError: (err) => showError(err) });
//   // subscription.context is the initial snapshot
//   // await subscription.unsubscribe() when done
//
//   // Father only (server enforces):
//   await bridge.updatePermissions({
//     user_id: "child-user-uuid",
//     default_access_level: "read",
//     set_entity_rules: [
//       { target_type: "entity", target_id: "light.kitchen", access_level: "control" },
//     ],
//   });
// ============================================================================

export const DOMOLUX_ROLES_BRIDGE_VERSION = "1.0.0";
export const DOMOLUX_CONTEXT_SCHEMA_VERSION = 1;

export const DOMOLUX_BRIDGE_COMMANDS = Object.freeze({
  CONTEXT_GET: "domolux/bridge/context/get",
  CONTEXT_SUBSCRIBE: "domolux/bridge/context/subscribe",
  PERMISSIONS_UPDATE: "domolux/bridge/permissions/update",
});

export const DOMOLUX_ERROR_CODES = Object.freeze({
  // Backend / Home Assistant error codes
  NOT_AUTHENTICATED: "not_authenticated",
  UNAUTHORIZED: "unauthorized",
  ACCESS_DENIED: "access_denied",
  INVALID_FORMAT: "invalid_format",
  INVALID_INPUT: "invalid_input",
  RULE_NOT_FOUND: "rule_not_found",
  INTERNAL_ERROR: "internal_error",
  FAMILY_USER_NOT_FOUND: "family_user_not_found",
  FAMILY_USER_ORPHANED: "family_user_orphaned",
  CANNOT_TARGET_FATHER: "cannot_target_father",
  CANNOT_TARGET_ADMIN: "cannot_target_admin",
  CANNOT_TARGET_OWNER: "cannot_target_owner",
  PERMISSION_DENIED: "permission_denied",
  // Bridge-local error codes
  CONNECTION_UNAVAILABLE: "connection_unavailable",
  SUBSCRIPTION_UNSUPPORTED: "subscription_unsupported",
  INVALID_RESPONSE: "invalid_response",
  CALLBACK_ERROR: "callback_error",
  UNKNOWN_ERROR: "unknown_error",
});

const ACCESS_LEVELS = new Set(["none", "read", "control"]);

const CAPABILITY_KEYS = Object.freeze([
  "can_manage_father_assignment",
  "can_manage_family",
  "can_manage_permissions",
  "can_manage_views",
  "can_read_catalog",
  "can_preview_as_child",
  "can_read_own_permissions",
  "can_read_own_views",
  "can_subscribe_context",
]);

const UPDATE_ALLOWED_KEYS = new Set([
  "user_id",
  "default_access_level",
  "set_entity_rules",
  "remove_entity_rules",
  "set_view_rules",
  "remove_view_rules",
  "reset",
]);

const UPDATE_MUTATION_KEYS = Object.freeze([
  "default_access_level",
  "set_entity_rules",
  "remove_entity_rules",
  "set_view_rules",
  "remove_view_rules",
  "reset",
]);

const hasOwn = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

/**
 * Stable error type raised by the bridge.
 *
 * Inspect `error.code` for stable machine-readable handling. `error.command`
 * is the WebSocket command type involved when known.
 */
export class DomoluxBridgeError extends Error {
  constructor(code, message, details = {}) {
    const safeCode =
      typeof code === "string" && code
        ? code
        : DOMOLUX_ERROR_CODES.UNKNOWN_ERROR;
    const safeMessage =
      typeof message === "string" && message ? message : safeCode;
    super(safeMessage);
    this.name = "DomoluxBridgeError";
    this.code = safeCode;
    this.command = typeof details.command === "string" ? details.command : null;
    if (details.cause !== undefined) {
      this.cause = details.cause;
    }
    if (typeof Error.captureStackTrace === "function") {
      Error.captureStackTrace(this, DomoluxBridgeError);
    }
  }
}

export function isDomoluxBridgeError(error) {
  return error instanceof DomoluxBridgeError;
}

/**
 * Convert any thrown value (including Home Assistant's plain
 * `{ code, message }` WebSocket error objects) into a DomoluxBridgeError.
 */
export function toDomoluxBridgeError(error, command = null) {
  if (error instanceof DomoluxBridgeError) {
    if (!error.command && command) {
      error.command = command;
    }
    return error;
  }

  if (error && typeof error === "object") {
    const code =
      typeof error.code === "string" && error.code
        ? error.code
        : DOMOLUX_ERROR_CODES.UNKNOWN_ERROR;
    const message =
      typeof error.message === "string" && error.message
        ? error.message
        : typeof error.error === "string" && error.error
          ? error.error
          : "Unknown DOMOLUX bridge error.";
    return new DomoluxBridgeError(code, message, { command, cause: error });
  }

  if (typeof error === "string" && error) {
    return new DomoluxBridgeError(DOMOLUX_ERROR_CODES.UNKNOWN_ERROR, error, {
      command,
      cause: error,
    });
  }

  return new DomoluxBridgeError(
    DOMOLUX_ERROR_CODES.UNKNOWN_ERROR,
    "Unknown DOMOLUX bridge error.",
    { command, cause: error }
  );
}

function invalidResponse(message, command) {
  return new DomoluxBridgeError(DOMOLUX_ERROR_CODES.INVALID_RESPONSE, message, {
    command,
  });
}

function invalidInput(message) {
  return new DomoluxBridgeError(DOMOLUX_ERROR_CODES.INVALID_INPUT, message, {
    command: DOMOLUX_BRIDGE_COMMANDS.PERMISSIONS_UPDATE,
  });
}

// ---------------------------------------------------------------------------
// Response contract validation (fail closed)
// ---------------------------------------------------------------------------

/**
 * Validate a context payload against schema version 1.
 * Throws DomoluxBridgeError("invalid_response") on malformed data.
 */
export function assertValidContext(context) {
  const command = DOMOLUX_BRIDGE_COMMANDS.CONTEXT_GET;

  if (!isPlainObject(context)) {
    throw invalidResponse("Context response must be an object.", command);
  }
  if (context.schema_version !== DOMOLUX_CONTEXT_SCHEMA_VERSION) {
    throw invalidResponse(
      `Unsupported context schema_version: ${String(context.schema_version)}.`,
      command
    );
  }

  const { user, identity, capabilities, permissions, revisions } = context;
  if (
    !isPlainObject(user) ||
    typeof user.id !== "string" ||
    user.id.length === 0
  ) {
    throw invalidResponse("Context user.id is missing or invalid.", command);
  }

  if (
    !isPlainObject(identity) ||
    typeof identity.role !== "string" ||
    typeof identity.identity_kind !== "string" ||
    typeof identity.is_father !== "boolean" ||
    typeof identity.is_admin !== "boolean" ||
    typeof identity.is_owner !== "boolean" ||
    typeof identity.is_managed_member !== "boolean" ||
    typeof identity.active !== "boolean" ||
    typeof identity.father_assigned !== "boolean"
  ) {
    throw invalidResponse(
      "Context identity payload is missing required fields.",
      command
    );
  }

  if (!isPlainObject(capabilities)) {
    throw invalidResponse("Context capabilities must be an object.", command);
  }
  for (const key of CAPABILITY_KEYS) {
    if (typeof capabilities[key] !== "boolean") {
      throw invalidResponse(
        `Context capability "${key}" must be a boolean.`,
        command
      );
    }
  }

  if (
    !isPlainObject(permissions) ||
    typeof permissions.all_access !== "boolean" ||
    !ACCESS_LEVELS.has(permissions.default_access_level) ||
    !isPlainObject(permissions.entity_rules) ||
    !isPlainObject(permissions.view_rules)
  ) {
    throw invalidResponse(
      "Context permissions payload is missing required fields.",
      command
    );
  }

  if (typeof context.policy_revision !== "number") {
    throw invalidResponse("Context policy_revision must be a number.", command);
  }
  if (
    !isPlainObject(revisions) ||
    typeof revisions.profile !== "number" ||
    typeof revisions.registry !== "number" ||
    typeof revisions.catalog !== "number"
  ) {
    throw invalidResponse(
      "Context revisions payload is missing required fields.",
      command
    );
  }
  if (typeof context.generated_at !== "string" || !context.generated_at) {
    throw invalidResponse(
      "Context generated_at must be a non-empty string.",
      command
    );
  }

  return context;
}

function assertValidPermissionsUpdateResult(result) {
  const command = DOMOLUX_BRIDGE_COMMANDS.PERMISSIONS_UPDATE;
  if (
    !isPlainObject(result) ||
    result.success !== true ||
    !isPlainObject(result.permissions) ||
    typeof result.policy_revision !== "number"
  ) {
    throw invalidResponse("Permissions update response is malformed.", command);
  }
  return {
    success: true,
    permissions: result.permissions,
    policy_revision: result.policy_revision,
  };
}

function assertValidContextEvent(event) {
  const command = DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE;
  if (!isPlainObject(event) || event.event !== "context_changed") {
    throw invalidResponse(
      "Malformed context_changed subscription event.",
      command
    );
  }
  if (typeof event.reason !== "string" || event.reason.length === 0) {
    throw invalidResponse(
      "Context subscription event is missing a reason.",
      command
    );
  }
  assertValidContext(event.context);
  return {
    event: "context_changed",
    reason: event.reason,
    context: event.context,
  };
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function stableSerialize(value) {
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableSerialize(item)).join(",")}]`;
  }
  if (isPlainObject(value)) {
    const keys = Object.keys(value).sort();
    return `{${keys
      .map((key) => `${JSON.stringify(key)}:${stableSerialize(value[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value);
}

function contextSignature(context) {
  const stable = {};
  for (const key of Object.keys(context)) {
    if (key === "generated_at") {
      continue;
    }
    stable[key] = context[key];
  }
  return stableSerialize(stable);
}

function isTimestampAtLeast(candidate, base) {
  if (typeof candidate !== "string" || typeof base !== "string") {
    return true;
  }
  return candidate >= base;
}

function resolveTransport(source, options = {}) {
  if (
    source === null ||
    source === undefined ||
    (typeof source !== "object" && typeof source !== "function")
  ) {
    throw new DomoluxBridgeError(
      DOMOLUX_ERROR_CODES.CONNECTION_UNAVAILABLE,
      "An authenticated Home Assistant hass object or WebSocket connection is required.",
      { command: null }
    );
  }

  const nested =
    source.connection &&
    (typeof source.connection === "object" ||
      typeof source.connection === "function")
      ? source.connection
      : null;

  const bindFirst = (names, owners) => {
    for (const owner of owners) {
      if (!owner) {
        continue;
      }
      for (const name of names) {
        if (typeof owner[name] === "function") {
          return owner[name].bind(owner);
        }
      }
    }
    return null;
  };

  const overrideCallWS =
    typeof options.callWS === "function" ? options.callWS : null;
  const overrideSubscribe =
    typeof options.subscribeMessage === "function"
      ? options.subscribeMessage
      : null;

  const callWS =
    overrideCallWS ||
    bindFirst(["callWS", "sendMessagePromise"], [source, nested]);
  const subscribeMessage =
    overrideSubscribe || bindFirst(["subscribeMessage"], [source, nested]);

  if (!callWS) {
    throw new DomoluxBridgeError(
      DOMOLUX_ERROR_CODES.CONNECTION_UNAVAILABLE,
      "The provided connection does not expose a callWS function.",
      { command: null }
    );
  }

  let eventTarget = null;
  if (
    options.eventTarget &&
    typeof options.eventTarget.addEventListener === "function"
  ) {
    eventTarget = options.eventTarget;
  } else if (nested && typeof nested.addEventListener === "function") {
    eventTarget = nested;
  } else if (typeof source.addEventListener === "function") {
    eventTarget = source;
  }

  return {
    callWS,
    subscribeMessage,
    eventTarget,
  };
}

function normalizeConstructorArgs(sourceOrOptions, maybeOptions) {
  let source = sourceOrOptions;
  let options =
    maybeOptions && typeof maybeOptions === "object" ? maybeOptions : {};

  if (
    isPlainObject(sourceOrOptions) &&
    typeof sourceOrOptions.callWS !== "function" &&
    typeof sourceOrOptions.subscribeMessage !== "function" &&
    (hasOwn(sourceOrOptions, "hass") || hasOwn(sourceOrOptions, "connection"))
  ) {
    options = { ...sourceOrOptions, ...options };
    source = hasOwn(sourceOrOptions, "hass")
      ? sourceOrOptions.hass
      : sourceOrOptions.connection;
  }

  return { source, options };
}

function validatePermissionsPatch(patch) {
  if (!isPlainObject(patch)) {
    throw invalidInput("Permissions update payload must be an object.");
  }

  const unknown = Object.keys(patch).filter(
    (key) => !UPDATE_ALLOWED_KEYS.has(key)
  );
  if (unknown.length > 0) {
    throw invalidInput(
      `Unknown permissions update field(s): ${unknown.sort().join(", ")}.`
    );
  }

  if (typeof patch.user_id !== "string" || patch.user_id.trim() === "") {
    throw invalidInput("user_id is required and must be a non-empty string.");
  }

  const present = UPDATE_MUTATION_KEYS.filter((key) => hasOwn(patch, key));
  if (present.length === 0) {
    throw invalidInput("At least one permission mutation field is required.");
  }

  if (hasOwn(patch, "reset")) {
    if (typeof patch.reset !== "boolean") {
      throw invalidInput("reset must be a boolean.");
    }
    if (patch.reset === true && present.some((key) => key !== "reset")) {
      throw invalidInput("reset=true cannot be combined with other mutations.");
    }
    if (patch.reset === false && present.every((key) => key === "reset")) {
      throw invalidInput("At least one permission mutation field is required.");
    }
  }

  if (hasOwn(patch, "default_access_level")) {
    if (!ACCESS_LEVELS.has(patch.default_access_level)) {
      throw invalidInput(
        `Invalid default_access_level "${String(patch.default_access_level)}".`
      );
    }
  }

  // Shallow structural checks; the server performs the authoritative deep
  // validation (targets, limits, duplicate IDs, rule existence, etc.).
  for (const key of [
    "set_entity_rules",
    "remove_entity_rules",
    "set_view_rules",
    "remove_view_rules",
  ]) {
    if (hasOwn(patch, key) && !Array.isArray(patch[key])) {
      throw invalidInput(`${key} must be an array.`);
    }
  }

  const message = {
    type: DOMOLUX_BRIDGE_COMMANDS.PERMISSIONS_UPDATE,
    user_id: patch.user_id,
  };
  for (const key of UPDATE_MUTATION_KEYS) {
    if (hasOwn(patch, key)) {
      message[key] = patch[key];
    }
  }
  return message;
}

// ---------------------------------------------------------------------------
// Public bridge
// ---------------------------------------------------------------------------

export class DomoluxRolesBridge {
  /**
   * @param {object} source An authenticated Home Assistant `hass` object or
   *   `home-assistant-js-websocket` connection, or an options object
   *   `{ hass | connection, callWS?, subscribeMessage?, eventTarget? }`.
   * @param {object} [options] Optional overrides (`callWS`,
   *   `subscribeMessage`, `eventTarget`, `onError`).
   */
  constructor(source, options = {}) {
    const normalized = normalizeConstructorArgs(source, options);
    this._transport = resolveTransport(normalized.source, normalized.options);
    this._defaultOnError =
      typeof normalized.options.onError === "function"
        ? normalized.options.onError
        : null;
  }

  /** The WebSocket command names used by this bridge. */
  get commands() {
    return DOMOLUX_BRIDGE_COMMANDS;
  }

  async callWS(message) {
    try {
      return await this._transport.callWS(message);
    } catch (error) {
      throw toDomoluxBridgeError(error, message.type);
    }
  }

  async subscribeMessage(callback, message) {
    if (!this._transport.subscribeMessage) {
      throw new DomoluxBridgeError(
        DOMOLUX_ERROR_CODES.SUBSCRIPTION_UNSUPPORTED,
        "The provided connection does not support subscribeMessage.",
        { command: message.type }
      );
    }
    try {
      return await this._transport.subscribeMessage(callback, message);
    } catch (error) {
      throw toDomoluxBridgeError(error, message.type);
    }
  }

  /**
   * Fetch the authenticated caller's Domolux context.
   *
   * Identity is derived by the server from the authenticated connection. No
   * client-supplied user id/role/token is sent or trusted.
   *
   * @returns {Promise<object>} Validated context schema version 1.
   */
  async getContext() {
    const response = await this._callWS({
      type: DOMOLUX_BRIDGE_COMMANDS.CONTEXT_GET,
    });
    if (!isPlainObject(response) || !isPlainObject(response.context)) {
      throw invalidResponse(
        "Context response must contain a context object.",
        DOMOLUX_BRIDGE_COMMANDS.CONTEXT_GET
      );
    }
    return assertValidContext(response.context);
  }

  /**
   * Subscribe to live, server-recomputed context changes for the caller.
   *
   * The subscription is established first, then the initial context is fetched
   * so no change between snapshot and subscription is missed.
   *
   * @param {(event: {event: "context_changed", reason: string, context: object}) => void} onEvent
   *   Called for context changes after the initial snapshot.
   * @param {{ onError?: (error: DomoluxBridgeError) => void }} [options]
   * @returns {Promise<{ context: object, unsubscribe: () => Promise<void> }>}
   */
  async subscribeContext(onEvent, options = {}) {
    if (typeof onEvent !== "function") {
      throw new DomoluxBridgeError(
        DOMOLUX_ERROR_CODES.INVALID_INPUT,
        "subscribeContext requires an onEvent callback function.",
        { command: DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE }
      );
    }

    const onError =
      typeof options.onError === "function"
        ? options.onError
        : this._defaultOnError;

    const reportError = (error, command) => {
      const normalized = toDomoluxBridgeError(error, command);
      if (onError) {
        try {
          onError(normalized);
        } catch (_callbackError) {
          // Never let an error handler break the subscription loop.
        }
      }
    };

    let closed = false;
    let ready = false;
    let latestSignature = null;
    let latestContext;
    let latestPending = null;
    let unsubscribeRaw = null;
    let refreshPromise = null;

    const deliver = (reason, context) => {
      const signature = contextSignature(context);
      if (signature === latestSignature) {
        return;
      }
      latestSignature = signature;
      try {
        onEvent({ event: "context_changed", reason, context });
      } catch (error) {
        reportError(
          new DomoluxBridgeError(
            DOMOLUX_ERROR_CODES.CALLBACK_ERROR,
            "The subscribeContext onEvent callback threw an error.",
            {
              command: DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE,
              cause: error,
            }
          ),
          DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE
        );
      }
    };

    const handleMessage = (payload) => {
      if (closed) {
        return;
      }
      let event;
      try {
        event = assertValidContextEvent(payload);
      } catch (error) {
        reportError(error, DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE);
        return;
      }
      if (!ready) {
        if (
          !latestPending ||
          isTimestampAtLeast(
            event.context.generated_at,
            latestPending.context.generated_at
          )
        ) {
          latestPending = event;
        }
        return;
      }
      deliver(event.reason, event.context);
    };

    let eventTarget = null;
    let onReady = null;

    try {
      unsubscribeRaw = await this._subscribeMessage(handleMessage, {
        type: DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE,
      });
      if (typeof unsubscribeRaw !== "function") {
        throw invalidResponse(
          "subscribeMessage did not return an unsubscribe function.",
          DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE
        );
      }

      const initial = await this.getContext();
      let snapshot = initial;
      if (
        latestPending &&
        isTimestampAtLeast(
          latestPending.context.generated_at,
          snapshot.generated_at
        )
      ) {
        snapshot = latestPending.context;
      }
      latestPending = null;
      latestContext = snapshot;
      latestSignature = contextSignature(snapshot);
      ready = true;
    } catch (error) {
      closed = true;
      if (typeof unsubscribeRaw === "function") {
        try {
          await unsubscribeRaw();
        } catch (_unsubError) {
          // Ignore cleanup errors during failed subscription setup.
        }
      }
      throw toDomoluxBridgeError(
        error,
        DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE
      );
    }

    // After a reconnect, subscribeMessage resubscribes automatically but the
    // initial result is not replayed as an event. Fetch a fresh snapshot and
    // notify the consumer if anything changed.
    eventTarget = this._transport.eventTarget;
    if (eventTarget && typeof eventTarget.addEventListener === "function") {
      onReady = () => {
        if (closed || refreshPromise) {
          return;
        }
        refreshPromise = (async () => {
          try {
            const context = await this.getContext();
            if (!closed) {
              deliver("connection_ready", context);
            }
          } catch (error) {
            if (!closed) {
              reportError(error, DOMOLUX_BRIDGE_COMMANDS.CONTEXT_GET);
            }
          } finally {
            refreshPromise = null;
          }
        })();
      };
      try {
        eventTarget.addEventListener("ready", onReady);
      } catch (_error) {
        onReady = null;
      }
    }

    const unsubscribe = async () => {
      if (closed) {
        return;
      }
      closed = true;
      if (
        onReady &&
        eventTarget &&
        typeof eventTarget.removeEventListener === "function"
      ) {
        try {
          eventTarget.removeEventListener("ready", onReady);
        } catch (_error) {
          // Ignore listener cleanup errors.
        }
      }
      onReady = null;
      try {
        await unsubscribeRaw();
      } catch (error) {
        reportError(error, DOMOLUX_BRIDGE_COMMANDS.CONTEXT_SUBSCRIBE);
      }
    };

    return {
      context: latestContext,
      unsubscribe,
    };
  }

  /**
   * Apply an atomic composite permission update to a managed family member.
   * Father role is required and enforced by the server.
   *
   * @param {object} patch Strict payload (without WS `type`/`id`):
   *   `{ user_id, default_access_level?, set_entity_rules?,
   *      remove_entity_rules?, set_view_rules?, remove_view_rules?,
   *      reset? }`
   * @returns {Promise<{ success: true, permissions: object, policy_revision: number }>}
   */
  async updatePermissions(patch) {
    const message = validatePermissionsPatch(patch);
    const result = await this._callWS(message);
    return assertValidPermissionsUpdateResult(result);
  }
}

/** Convenience factory. */
export function createDomoluxRolesBridge(source, options = {}) {
  return new DomoluxRolesBridge(source, options);
}

export default DomoluxRolesBridge;
