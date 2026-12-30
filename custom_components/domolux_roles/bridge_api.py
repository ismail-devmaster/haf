"""DOMOLUX Roles integration bridge WebSocket API.

This module is the stable contract between the Domolux Roles Home Assistant
integration and independent DOMOLUX HTML applications:

* ``domolux/bridge/context/get`` returns the authenticated caller's minimal,
  server-derived role/permission context.
* ``domolux/bridge/context/subscribe`` streams recomputed context changes for
  the authenticated caller and cleans up with the WebSocket connection.
* ``domolux/bridge/permissions/update`` performs a composite, atomic permission
  mutation for managed family members (Father only).

SECURITY INVARIANTS:
1. Identity is derived exclusively from the authenticated HA connection
   (``connection.user`` / HA auth); client-supplied identity is never trusted.
2. Admin operations reuse the existing ``_require_father`` authorization and
   the existing atomic permission mutation routine. No parallel role system is
   introduced.
3. Subscription payloads only ever contain the caller's own recomputed,
   server-verified context. No raw HA events or other users' policies leak.
4. All inputs are strictly validated at the boundary (explicit Python checks
   plus voluptuous schemas) and fail closed.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import inspect
import json
import logging
import re
import uuid
from typing import Any, Callable

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import Unauthorized
import voluptuous as vol

from .api import get_session_registry
from .api_schemas import (
    ACCESS_LEVEL,
    BOUNDED_STR,
    EFFECT,
    RULE_ID,
    TARGET_TYPE,
    USER_ID_SCHEMA,
    VIEW_PATH_SCHEMA,
)
from .const import (
    ACCESS_LEVEL_CONTROL,
    ACCESS_LEVEL_NONE,
    ACCESS_LEVEL_READ,
    DOMAIN,
    EFFECT_ALLOW,
    EFFECT_DENY,
    ROLE_FATHER,
    ROLE_USER,
    STORAGE_MAX_ENTITY_RULES,
    STORAGE_MAX_STRING_LEN,
    STORAGE_MAX_VIEW_RULES,
    TARGET_AREA,
    TARGET_DEVICE,
    TARGET_ENTITY,
)
from .family_api import (
    ERR_FATHER_REQUIRED,
    ERR_INTERNAL_ERROR,
    ERR_INVALID_INPUT,
    _require_father,
)
from .models import (
    DomoluxRoleValidationError,
    EntityPermissionRule,
    UserPermissionSet,
    ViewPermissionRule,
    validate_user_id,
)
from .permission_api import (
    ERR_RULE_NOT_FOUND,
    _async_fire_permissions_updated,
    _execute_atomic_permission_mutation,
    _verify_target_family_member,
)
from .revocation import get_revocation_orchestrator
from .store import DomoluxRoleStore

_LOGGER = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# Machine-readable error codes (ERR_RULE_NOT_FOUND/ERR_INVALID_INPUT/
# ERR_INTERNAL_ERROR are imported above and re-exported from this module).
ERR_NOT_AUTHENTICATED = "not_authenticated"
ERR_UNAUTHORIZED = "unauthorized"
ERR_ACCESS_DENIED = "access_denied"

VALID_ACCESS_LEVELS = {ACCESS_LEVEL_NONE, ACCESS_LEVEL_READ, ACCESS_LEVEL_CONTROL}
VALID_TARGET_TYPES = {TARGET_ENTITY, TARGET_DEVICE, TARGET_AREA}
VALID_EFFECTS = {EFFECT_ALLOW, EFFECT_DENY}

_VIEW_PATH_PATTERN = re.compile(r"^[a-z0-9-]+$")
_MAX_PERMISSION_LIST_SIZE = max(STORAGE_MAX_ENTITY_RULES, STORAGE_MAX_VIEW_RULES)


def _strict_bool(value: Any) -> bool:
    """Voluptuous validator accepting only real JSON booleans."""
    if type(value) is not bool:
        raise vol.Invalid("Expected a boolean.")
    return value


def _strict_list(value: Any) -> list[Any]:
    """Voluptuous validator accepting only JSON arrays (lists)."""
    if not isinstance(value, list):
        raise vol.Invalid("Expected a list.")
    return value


def _strict_str(value: Any) -> str:
    """Voluptuous validator accepting only real JSON strings."""
    if not isinstance(value, str):
        raise vol.Invalid("Expected a string.")
    return value


_STRICT_USER_ID = vol.All(_strict_str, USER_ID_SCHEMA)
_STRICT_ACCESS_LEVEL = vol.All(_strict_str, ACCESS_LEVEL)
_STRICT_TARGET_TYPE = vol.All(_strict_str, TARGET_TYPE)
_STRICT_EFFECT = vol.All(_strict_str, EFFECT)
_STRICT_BOUNDED_STR = vol.All(_strict_str, BOUNDED_STR)
_STRICT_RULE_ID = vol.All(_strict_str, RULE_ID)
_STRICT_VIEW_PATH = vol.All(_strict_str, VIEW_PATH_SCHEMA)

_EVENT_CONTEXT_CHANGED = "domolux_context_changed"
_EVENT_PERMISSIONS_UPDATED = "domolux_permissions_updated"
_EVENT_ROLE_CHANGED = "domolux_role_changed"
_EVENT_FAMILY_CHANGED = "domolux_family_changed"
_EVENT_VIEW_UPDATED = "domolux_view_updated"

_SUBSCRIBED_EVENTS = (
    _EVENT_PERMISSIONS_UPDATED,
    _EVENT_ROLE_CHANGED,
    _EVENT_FAMILY_CHANGED,
    _EVENT_VIEW_UPDATED,
    _EVENT_CONTEXT_CHANGED,
)

_ALLOWED_UPDATE_KEYS = {
    "id",
    "type",
    "user_id",
    "default_access_level",
    "set_entity_rules",
    "remove_entity_rules",
    "set_view_rules",
    "remove_view_rules",
    "reset",
}
_MUTATION_KEYS = (
    "default_access_level",
    "set_entity_rules",
    "remove_entity_rules",
    "set_view_rules",
    "remove_view_rules",
    "reset",
)


class BridgeValidationError(Exception):
    """Validation error carrying a stable machine-readable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_store(hass: HomeAssistant) -> DomoluxRoleStore:
    """Retrieve active DomoluxRoleStore instance from hass.data."""
    domain_data = getattr(hass, "data", None)
    if isinstance(domain_data, dict):
        for entry_data in domain_data.get(DOMAIN, {}).values():
            if isinstance(entry_data, dict) and "store" in entry_data:
                return entry_data["store"]
    raise RuntimeError("DomoluxRoleStore instance not found in hass.data.")


def _get_manager(hass: HomeAssistant) -> Any:
    """Retrieve active DomoluxRoleManager instance from hass.data."""
    domain_data = getattr(hass, "data", None)
    if isinstance(domain_data, dict):
        for entry_data in domain_data.get(DOMAIN, {}).values():
            if isinstance(entry_data, dict) and "manager" in entry_data:
                return entry_data["manager"]
    raise RuntimeError("DomoluxRoleManager instance not found in hass.data.")


def _flag(obj: Any, name: str) -> bool:
    """Read a boolean HA flag strictly without trusting truthy mock objects."""
    return getattr(obj, name, False) is True


def _str_or_none(value: Any) -> str | None:
    """Return value only when it is a non-empty plain string."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_view_path(value: Any) -> str:
    if not isinstance(value, str):
        raise BridgeValidationError(ERR_INVALID_INPUT, "view_path must be a string.")
    cleaned = value.strip().lower()
    if not cleaned:
        raise BridgeValidationError(ERR_INVALID_INPUT, "view_path cannot be empty.")
    if not _VIEW_PATH_PATTERN.match(cleaned):
        raise BridgeValidationError(
            ERR_INVALID_INPUT,
            f"Invalid view_path '{value}'. Must be lowercase alphanumeric and hyphens.",
        )
    if len(cleaned) > STORAGE_MAX_STRING_LEN:
        raise BridgeValidationError(
            ERR_INVALID_INPUT, "view_path exceeds maximum length."
        )
    return cleaned


def _validate_string(value: Any, field_name: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must be a string."
        )
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} cannot be empty."
        )
    if len(cleaned) > STORAGE_MAX_STRING_LEN:
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} exceeds maximum length."
        )
    return cleaned


# ---------------------------------------------------------------------------
# Context construction
# ---------------------------------------------------------------------------

async def _async_lookup_ha_user(hass: HomeAssistant, user_id: str) -> Any:
    auth = getattr(hass, "auth", None)
    if auth is None:
        return None
    get_user = getattr(auth, "async_get_user", None)
    if not callable(get_user):
        return None
    try:
        result = get_user(user_id)
        if inspect.isawaitable(result):
            result = await result
        return result
    except Exception as err:  # pragma: no cover - defensive
        _LOGGER.debug("Could not query HA auth for %s: %s", user_id, err)
        return None


async def build_context_for_connection(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
) -> dict[str, Any]:
    """Build the minimal, server-derived context for ``connection``.

    The caller's identity, role, capabilities and effective permissions are
    computed exclusively from the authenticated HA connection and Domolux
    store. Any client-supplied values are ignored.
    """
    user = getattr(connection, "user", None)
    if user is None:
        raise BridgeValidationError(
            ERR_NOT_AUTHENTICATED, "Unauthenticated connection."
        )

    user_id = getattr(user, "id", None)
    if not isinstance(user_id, str) or not user_id:
        raise BridgeValidationError(
            ERR_NOT_AUTHENTICATED, "Authenticated user has no valid ID."
        )

    store = _get_store(hass)
    manager = _get_manager(hass)

    auth_user = await _async_lookup_ha_user(hass, user_id)

    def flag(name: str) -> bool:
        return _flag(auth_user, name) or _flag(user, name)

    is_admin = flag("is_admin")
    is_owner = flag("is_owner")
    ha_disabled = (
        flag("is_disabled")
        or getattr(auth_user, "is_active", True) is False
        or getattr(user, "is_active", True) is False
    )

    # Managed family membership.
    member = None
    try:
        member = store.get_family_member(user_id)
    except Exception:
        member = None
    is_managed_member = member is not None
    member_status = None
    if member is not None:
        raw_status = getattr(member, "status", None)
        if isinstance(raw_status, str) and raw_status:
            member_status = raw_status

    # Role evaluation reuses the existing fail-closed manager.
    role_value = ROLE_USER
    father_assignment = None
    try:
        role = manager.get_user_role(user_id)
        role_value = getattr(role, "value", str(role))
        father_assignment = manager.get_father_assignment()
    except Exception as err:  # pragma: no cover - defensive
        _LOGGER.debug("Could not evaluate Domolux role for %s: %s", user_id, err)
        role_value = ROLE_USER
        father_assignment = None

    father_assigned = father_assignment is not None
    is_father = (
        role_value == ROLE_FATHER
        and father_assigned
        and getattr(father_assignment, "user_id", None) == user_id
        and not is_admin
        and not is_owner
        and not ha_disabled
    )
    if not is_father:
        role_value = ROLE_USER

    # Managed members that are suspended (status != ACTIVE) are inactive. HA
    # admins/owners are governed by HA rather than the family status field.
    member_inactive = (
        is_managed_member
        and not (is_admin or is_owner)
        and member_status != "ACTIVE"
    )
    active = not ha_disabled and not member_inactive

    if is_father:
        identity_kind = "father"
    elif is_owner:
        identity_kind = "owner"
    elif is_admin:
        identity_kind = "admin"
    elif is_managed_member:
        identity_kind = "child"
    else:
        identity_kind = "user"

    # Effective permissions: inactive users get nothing; trusted roles get full
    # access; active children/unmanaged users get their stored rules.
    if not active:
        permissions: dict[str, Any] = {
            "all_access": False,
            "default_access_level": ACCESS_LEVEL_NONE,
            "entity_rules": {},
            "view_rules": {},
        }
    elif is_father or is_admin or is_owner:
        permissions = {
            "all_access": True,
            "default_access_level": ACCESS_LEVEL_CONTROL,
            "entity_rules": {},
            "view_rules": {},
        }
    else:
        try:
            perm_set = store.get_user_permissions(user_id)
            perm_dict = perm_set.to_dict()
        except Exception:
            perm_dict = {
                "default_access_level": ACCESS_LEVEL_NONE,
                "entity_rules": {},
                "view_rules": {},
            }
        permissions = {
            "all_access": False,
            "default_access_level": perm_dict.get(
                "default_access_level", ACCESS_LEVEL_NONE
            ),
            "entity_rules": perm_dict.get("entity_rules", {}),
            "view_rules": perm_dict.get("view_rules", {}),
        }

    # Display identity.
    display_name = None
    username = None
    if member is not None:
        display_name = _str_or_none(getattr(member, "display_name", None))
        username = _str_or_none(getattr(member, "username", None))
    if display_name is None:
        display_name = (
            _str_or_none(getattr(auth_user, "name", None))
            or _str_or_none(getattr(user, "name", None))
        )
    if username is None:
        username = (
            _str_or_none(getattr(auth_user, "username", None))
            or _str_or_none(getattr(user, "username", None))
        )
    if display_name is None:
        display_name = username or user_id

    # Revisions.
    revisions_raw = getattr(store, "revisions", None)
    if isinstance(revisions_raw, dict):
        revisions = {
            "profile": int(revisions_raw.get("profile", 0) or 0),
            "registry": int(revisions_raw.get("registry", 0) or 0),
            "catalog": int(revisions_raw.get("catalog", 0) or 0),
        }
    else:
        revisions = {"profile": 0, "registry": 0, "catalog": 0}
    policy_revision = revisions["profile"]

    active_father = active and is_father
    privileged = active and (is_father or is_admin or is_owner)
    capabilities = {
        "can_manage_father_assignment": active and (is_admin or is_owner),
        "can_manage_family": active_father,
        "can_manage_permissions": active_father,
        "can_manage_views": active_father,
        "can_read_catalog": active_father,
        "can_preview_as_child": privileged,
        "can_read_own_permissions": active,
        "can_read_own_views": active,
        "can_subscribe_context": active,
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "user": {
            "id": user_id,
            "display_name": display_name,
            "username": username,
        },
        "identity": {
            "role": role_value,
            "identity_kind": identity_kind,
            "is_father": is_father,
            "is_admin": is_admin,
            "is_owner": is_owner,
            "is_managed_member": is_managed_member,
            "member_status": member_status,
            "active": active,
            "father_assigned": father_assigned,
        },
        "capabilities": capabilities,
        "permissions": permissions,
        "policy_revision": policy_revision,
        "revisions": revisions,
        "generated_at": _now_iso(),
    }


# Async alias kept for callers that prefer the explicit prefix.
async_build_context_for_connection = build_context_for_connection


def _context_signature(context: dict[str, Any]) -> str:
    """Return a stable signature excluding the volatile generated_at field."""
    stable = {k: v for k, v in context.items() if k != "generated_at"}
    return json.dumps(stable, sort_keys=True, separators=(",", ":"), default=str)


# ---------------------------------------------------------------------------
# WebSocket handlers: current-user context
# ---------------------------------------------------------------------------

@websocket_api.websocket_command(
    {
        vol.Required("type"): "domolux/bridge/context/get",
    }
)
@websocket_api.async_response
async def ws_bridge_context_get(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the authenticated user's Domolux context."""
    user = getattr(connection, "user", None)
    if user is None or _flag(user, "is_disabled"):
        connection.send_error(
            msg["id"],
            ERR_UNAUTHORIZED,
            "Unauthenticated or disabled connection.",
        )
        return

    try:
        context = await build_context_for_connection(hass, connection)
    except BridgeValidationError as err:
        connection.send_error(
            msg["id"],
            ERR_UNAUTHORIZED if err.code == ERR_NOT_AUTHENTICATED else err.code,
            err.message,
        )
        return
    except Exception as err:
        _LOGGER.error("Failed to build Domolux bridge context: %s", err)
        connection.send_error(
            msg["id"],
            ERR_INTERNAL_ERROR,
            "An error occurred while retrieving context.",
        )
        return

    connection.send_result(msg["id"], {"context": context})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "domolux/bridge/context/subscribe",
    }
)
@websocket_api.async_response
async def ws_bridge_context_subscribe(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Subscribe to recomputed context changes for the authenticated user."""
    user = getattr(connection, "user", None)
    if user is None or _flag(user, "is_disabled"):
        connection.send_error(
            msg["id"],
            ERR_UNAUTHORIZED,
            "Unauthenticated or disabled connection.",
        )
        return

    try:
        initial_context = await build_context_for_connection(hass, connection)
    except BridgeValidationError as err:
        connection.send_error(
            msg["id"],
            ERR_UNAUTHORIZED if err.code == ERR_NOT_AUTHENTICATED else err.code,
            err.message,
        )
        return
    except Exception as err:
        _LOGGER.error("Failed to build initial Domolux bridge context: %s", err)
        connection.send_error(
            msg["id"],
            ERR_INTERNAL_ERROR,
            "An error occurred while retrieving context.",
        )
        return

    if not initial_context.get("capabilities", {}).get("can_subscribe_context"):
        connection.send_error(
            msg["id"],
            ERR_ACCESS_DENIED,
            "Account is not active.",
        )
        return

    self_user_id = initial_context["user"]["id"]
    msg_id = msg["id"]
    last_signature = _context_signature(initial_context)
    lock = asyncio.Lock()
    closed = False
    pending_tasks: set[asyncio.Task[Any]] = set()
    unsub_callbacks: list[Callable[[], Any]] = []

    def _is_privileged(ctx: dict[str, Any]) -> bool:
        identity = ctx.get("identity", {})
        return bool(
            identity.get("is_father")
            or identity.get("is_admin")
            or identity.get("is_owner")
        )

    def _event_relevant(
        event_type: str,
        event: Any,
        ctx: dict[str, Any],
    ) -> bool:
        data = getattr(event, "data", None)
        if not isinstance(data, dict):
            data = {}
        target = data.get("user_id")

        if event_type == _EVENT_PERMISSIONS_UPDATED:
            # Permission streams are strictly self-only.
            return target == self_user_id
        if event_type in (_EVENT_ROLE_CHANGED, _EVENT_FAMILY_CHANGED):
            if target == self_user_id:
                return True
            if isinstance(target, str) and target and _is_privileged(ctx):
                return True
            return False
        if event_type == _EVENT_VIEW_UPDATED:
            return True
        if event_type == _EVENT_CONTEXT_CHANGED:
            if target is None:
                return True
            return target == self_user_id or (
                isinstance(target, str) and _is_privileged(ctx)
            )
        return False

    def _reason_for(event_type: str, event: Any) -> str:
        data = getattr(event, "data", None)
        if isinstance(data, dict):
            reason = data.get("reason")
            if isinstance(reason, str) and reason:
                return reason
        return {
            _EVENT_PERMISSIONS_UPDATED: "permissions_updated",
            _EVENT_ROLE_CHANGED: "role_changed",
            _EVENT_FAMILY_CHANGED: "family_changed",
            _EVENT_VIEW_UPDATED: "view_updated",
            _EVENT_CONTEXT_CHANGED: "context_changed",
        }.get(event_type, event_type or "context_changed")

    async def _recompute(
        reason: str,
        event_type: str | None = None,
        event: Any = None,
    ) -> None:
        nonlocal last_signature
        if closed:
            return
        async with lock:
            if closed:
                return
            try:
                ctx = await build_context_for_connection(hass, connection)
            except Exception as err:
                _LOGGER.debug(
                    "Domolux context recompute skipped for %s: %s",
                    self_user_id,
                    err,
                )
                return
            if event_type is not None and not _event_relevant(
                event_type, event, ctx
            ):
                return
            signature = _context_signature(ctx)
            if signature == last_signature:
                return
            last_signature = signature
            try:
                connection.send_event(
                    msg_id,
                    {
                        "event": "context_changed",
                        "reason": reason,
                        "context": ctx,
                    },
                )
            except Exception as err:  # pragma: no cover - defensive
                _LOGGER.debug(
                    "Domolux context event delivery failed for %s: %s",
                    self_user_id,
                    err,
                )

    def _schedule(reason: str) -> None:
        if closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(_recompute(reason))
        pending_tasks.add(task)
        task.add_done_callback(pending_tasks.discard)

    def _make_listener(event_type: str):
        async def _listener(event: Any) -> None:
            if closed:
                return
            await _recompute(_reason_for(event_type, event), event_type, event)

        return _listener

    def _notify() -> None:
        # Called synchronously by DomoluxSessionRegistry.refresh_user_subscriptions.
        _schedule("subscription_refresh")

    def _unsubscribe() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        for task in list(pending_tasks):
            task.cancel()
        pending_tasks.clear()
        for unsub in list(unsub_callbacks):
            try:
                result = unsub()
                if inspect.isawaitable(result):
                    if inspect.iscoroutine(result):
                        result.close()
            except Exception as err:  # pragma: no cover - defensive
                _LOGGER.debug("Domolux context unsubscribe failed: %s", err)
        unsub_callbacks.clear()

    bus = getattr(hass, "bus", None)
    listen = getattr(bus, "async_listen", None) if bus is not None else None
    if callable(listen):
        for event_type in _SUBSCRIBED_EVENTS:
            try:
                unsub = listen(event_type, _make_listener(event_type))
                if callable(unsub):
                    unsub_callbacks.append(unsub)
            except Exception as err:  # pragma: no cover - defensive
                _LOGGER.warning(
                    "Could not subscribe to %s for Domolux context: %s",
                    event_type,
                    err,
                )

    registry = get_session_registry(hass)
    if registry is not None:
        record = registry.register_subscription(
            connection,
            msg_id,
            _unsubscribe,
            kind="context",
            notify=_notify,
        )
        if record is None:
            subscriptions = getattr(connection, "subscriptions", None)
            if isinstance(subscriptions, dict):
                subscriptions[msg_id] = _unsubscribe
    else:
        subscriptions = getattr(connection, "subscriptions", None)
        if isinstance(subscriptions, dict):
            subscriptions[msg_id] = _unsubscribe

    connection.send_result(
        msg_id,
        {"subscribed": True, "context": initial_context},
    )


# ---------------------------------------------------------------------------
# Composite strict permission update
# ---------------------------------------------------------------------------

def _validate_entity_rule_list(value: Any, field_name: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must be a list."
        )
    if not value:
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must contain at least one rule."
        )
    if len(value) > STORAGE_MAX_ENTITY_RULES:
        raise BridgeValidationError(
            ERR_INVALID_INPUT,
            f"{field_name} exceeds maximum of {STORAGE_MAX_ENTITY_RULES} entries.",
        )
    allowed = {"target_type", "target_id", "access_level", "rule_id"}
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"{field_name}[{index}] must be an object.",
            )
        unknown = set(item.keys()) - allowed
        if unknown:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"{field_name}[{index}] has unknown field(s): {sorted(unknown)}",
            )
        target_type = item.get("target_type")
        if target_type not in VALID_TARGET_TYPES:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"Invalid target_type '{target_type}'. Must be one of: {sorted(VALID_TARGET_TYPES)}",
            )
        target_id = _validate_string(
            item.get("target_id"), f"{field_name}[{index}].target_id"
        )
        access_level = item.get("access_level")
        if access_level not in VALID_ACCESS_LEVELS:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"Invalid access_level '{access_level}'. Must be one of: {sorted(VALID_ACCESS_LEVELS)}",
            )
        spec: dict[str, Any] = {
            "target_type": target_type,
            "target_id": target_id,
            "access_level": access_level,
        }
        if "rule_id" in item:
            rule_id = item.get("rule_id")
            if not isinstance(rule_id, str) or not rule_id or len(rule_id) > STORAGE_MAX_STRING_LEN:
                raise BridgeValidationError(
                    ERR_INVALID_INPUT,
                    f"{field_name}[{index}].rule_id must be a non-empty string up to {STORAGE_MAX_STRING_LEN} characters.",
                )
            spec["rule_id"] = rule_id
        normalized.append(spec)
    return normalized


def _validate_rule_id_list(value: Any, field_name: str) -> list[str]:
    if not isinstance(value, list):
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must be a list."
        )
    if not value:
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must contain at least one rule ID."
        )
    if len(value) > STORAGE_MAX_ENTITY_RULES:
        raise BridgeValidationError(
            ERR_INVALID_INPUT,
            f"{field_name} exceeds maximum of {STORAGE_MAX_ENTITY_RULES} entries.",
        )
    seen: set[str] = set()
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item or len(item) > STORAGE_MAX_STRING_LEN:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"{field_name}[{index}] must be a non-empty string up to {STORAGE_MAX_STRING_LEN} characters.",
            )
        if item in seen:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"Duplicate rule ID '{item}' in {field_name}.",
            )
        seen.add(item)
        result.append(item)
    return result


def _validate_view_rule_list(value: Any, field_name: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must be a list."
        )
    if not value:
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must contain at least one rule."
        )
    if len(value) > STORAGE_MAX_VIEW_RULES:
        raise BridgeValidationError(
            ERR_INVALID_INPUT,
            f"{field_name} exceeds maximum of {STORAGE_MAX_VIEW_RULES} entries.",
        )
    allowed = {"view_path", "effect", "access_level"}
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"{field_name}[{index}] must be an object.",
            )
        unknown = set(item.keys()) - allowed
        if unknown:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"{field_name}[{index}] has unknown field(s): {sorted(unknown)}",
            )
        view_path = _validate_view_path(item.get("view_path"))
        effect = item.get("effect")
        if effect not in VALID_EFFECTS:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"Invalid effect '{effect}'. Must be one of: {sorted(VALID_EFFECTS)}",
            )
        access_level = None
        if "access_level" in item:
            access_level = item.get("access_level")
            if access_level not in VALID_ACCESS_LEVELS:
                raise BridgeValidationError(
                    ERR_INVALID_INPUT,
                    f"Invalid access_level '{access_level}'. Must be one of: {sorted(VALID_ACCESS_LEVELS)}",
                )
        # Mirror existing permission_api normalization semantics.
        if access_level is None:
            final_effect = effect
            final_access = (
                ACCESS_LEVEL_CONTROL
                if final_effect == EFFECT_ALLOW
                else ACCESS_LEVEL_NONE
            )
        elif access_level in (ACCESS_LEVEL_READ, ACCESS_LEVEL_CONTROL):
            final_effect = EFFECT_ALLOW
            final_access = access_level
        else:  # ACCESS_LEVEL_NONE
            final_effect = EFFECT_DENY
            final_access = ACCESS_LEVEL_NONE
        normalized.append(
            {
                "view_path": view_path,
                "effect": final_effect,
                "access_level": final_access,
            }
        )
    return normalized


def _validate_view_path_list(value: Any, field_name: str) -> list[str]:
    if not isinstance(value, list):
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must be a list."
        )
    if not value:
        raise BridgeValidationError(
            ERR_INVALID_INPUT, f"{field_name} must contain at least one view path."
        )
    if len(value) > STORAGE_MAX_VIEW_RULES:
        raise BridgeValidationError(
            ERR_INVALID_INPUT,
            f"{field_name} exceeds maximum of {STORAGE_MAX_VIEW_RULES} entries.",
        )
    seen: set[str] = set()
    result: list[str] = []
    for index, item in enumerate(value):
        try:
            path = _validate_view_path(item)
        except BridgeValidationError as err:
            raise BridgeValidationError(
                ERR_INVALID_INPUT, f"{field_name}[{index}]: {err.message}"
            ) from err
        if path in seen:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"Duplicate view_path '{path}' in {field_name}.",
            )
        seen.add(path)
        result.append(path)
    return result


def _validate_permissions_update_payload(msg: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(msg, dict):
        raise BridgeValidationError(ERR_INVALID_INPUT, "Invalid request payload.")
    unknown = set(msg.keys()) - _ALLOWED_UPDATE_KEYS
    if unknown:
        raise BridgeValidationError(
            ERR_INVALID_INPUT,
            f"Unknown field(s): {sorted(unknown)}",
        )

    if "user_id" not in msg:
        raise BridgeValidationError(ERR_INVALID_INPUT, "user_id is required.")
    try:
        target_user_id = validate_user_id(msg.get("user_id"))
    except DomoluxRoleValidationError as err:
        raise BridgeValidationError(ERR_INVALID_INPUT, str(err)) from err

    present = [key for key in _MUTATION_KEYS if key in msg]
    if not present:
        raise BridgeValidationError(
            ERR_INVALID_INPUT,
            "At least one permission mutation field is required.",
        )

    if "reset" in msg:
        reset_value = msg.get("reset")
        if not isinstance(reset_value, bool):
            raise BridgeValidationError(
                ERR_INVALID_INPUT, "reset must be a boolean."
            )
        if reset_value is True:
            if any(key != "reset" for key in present):
                raise BridgeValidationError(
                    ERR_INVALID_INPUT,
                    "reset=true cannot be combined with other mutations.",
                )
            return {"user_id": target_user_id, "reset": True}
        if not any(key != "reset" for key in present):
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                "At least one permission mutation field is required.",
            )

    normalized: dict[str, Any] = {"user_id": target_user_id, "reset": False}

    if "default_access_level" in msg:
        level = msg.get("default_access_level")
        if level not in VALID_ACCESS_LEVELS:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"Invalid default_access_level '{level}'. Must be one of: {sorted(VALID_ACCESS_LEVELS)}",
            )
        normalized["default_access_level"] = level

    if "set_entity_rules" in msg:
        normalized["set_entity_rules"] = _validate_entity_rule_list(
            msg.get("set_entity_rules"), "set_entity_rules"
        )
    if "remove_entity_rules" in msg:
        normalized["remove_entity_rules"] = _validate_rule_id_list(
            msg.get("remove_entity_rules"), "remove_entity_rules"
        )
    if "set_view_rules" in msg:
        normalized["set_view_rules"] = _validate_view_rule_list(
            msg.get("set_view_rules"), "set_view_rules"
        )
    if "remove_view_rules" in msg:
        normalized["remove_view_rules"] = _validate_view_path_list(
            msg.get("remove_view_rules"), "remove_view_rules"
        )

    return normalized


def _apply_permissions_update(ps: UserPermissionSet, normalized: dict[str, Any]) -> None:
    """Apply a validated composite update to ``ps`` in place.

    Raises BridgeValidationError for semantic problems (missing rule, limits)
    *before* the caller syncs HA or persists anything.
    """
    if normalized.get("reset"):
        ps.default_access_level = ACCESS_LEVEL_NONE
        ps.entity_rules.clear()
        ps.view_rules.clear()
        return

    if "default_access_level" in normalized:
        ps.default_access_level = normalized["default_access_level"]

    for rule_id in normalized.get("remove_entity_rules", []):
        existing = ps.entity_rules.get(rule_id)
        if existing is None:
            raise BridgeValidationError(
                ERR_RULE_NOT_FOUND,
                f"Permission rule '{rule_id}' not found for user.",
            )
        target = (existing.target_type, existing.target_id)
        del ps.entity_rules[rule_id]
        for other_id, other in list(ps.entity_rules.items()):
            if (other.target_type, other.target_id) == target:
                del ps.entity_rules[other_id]

    for view_path in normalized.get("remove_view_rules", []):
        if view_path not in ps.view_rules:
            raise BridgeValidationError(
                ERR_RULE_NOT_FOUND,
                f"View permission rule for path '{view_path}' not found.",
            )
        del ps.view_rules[view_path]

    for spec in normalized.get("set_entity_rules", []):
        target_type = spec["target_type"]
        target_id = spec["target_id"]
        existing_rule_id = None
        for rid, rule in ps.entity_rules.items():
            if rule.target_type == target_type and rule.target_id == target_id:
                existing_rule_id = rid
                break
        rule_id = (
            spec.get("rule_id")
            or existing_rule_id
            or f"rule_{target_type}_{uuid.uuid4().hex[:8]}"
        )
        rule = EntityPermissionRule(
            rule_id=rule_id,
            target_type=target_type,
            target_id=target_id,
            access_level=spec["access_level"],
        )
        to_delete = [
            rid
            for rid, existing in ps.entity_rules.items()
            if (
                existing.target_type == target_type
                and existing.target_id == target_id
            )
            or rid == rule_id
        ]
        for rid in to_delete:
            del ps.entity_rules[rid]
        ps.entity_rules[rule_id] = rule
        if len(ps.entity_rules) > STORAGE_MAX_ENTITY_RULES:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"Entity rule limit of {STORAGE_MAX_ENTITY_RULES} exceeded.",
            )

    for spec in normalized.get("set_view_rules", []):
        view_path = spec["view_path"]
        rule = ViewPermissionRule(
            view_path=view_path,
            effect=spec["effect"],
            access_level=spec["access_level"],
        )
        ps.view_rules[view_path] = rule
        if len(ps.view_rules) > STORAGE_MAX_VIEW_RULES:
            raise BridgeValidationError(
                ERR_INVALID_INPUT,
                f"View rule limit of {STORAGE_MAX_VIEW_RULES} exceeded.",
            )


def _get_policy_revision(store: Any) -> int:
    revisions = getattr(store, "revisions", None)
    if isinstance(revisions, dict):
        value = revisions.get("profile", 0)
        if isinstance(value, int):
            return value
    return 0


@websocket_api.websocket_command(
    {
        vol.Required("type"): "domolux/bridge/permissions/update",
        vol.Required("user_id"): _STRICT_USER_ID,
        vol.Optional("default_access_level"): _STRICT_ACCESS_LEVEL,
        vol.Optional("set_entity_rules"): vol.All(
            _strict_list,
            vol.Length(max=STORAGE_MAX_ENTITY_RULES),
            [
                vol.Schema(
                    {
                        vol.Required("target_type"): _STRICT_TARGET_TYPE,
                        vol.Required("target_id"): _STRICT_BOUNDED_STR,
                        vol.Required("access_level"): _STRICT_ACCESS_LEVEL,
                        vol.Optional("rule_id"): _STRICT_RULE_ID,
                    }
                )
            ],
        ),
        vol.Optional("remove_entity_rules"): vol.All(
            _strict_list, vol.Length(max=STORAGE_MAX_ENTITY_RULES), [_STRICT_RULE_ID]
        ),
        vol.Optional("set_view_rules"): vol.All(
            _strict_list,
            vol.Length(max=STORAGE_MAX_VIEW_RULES),
            [
                vol.Schema(
                    {
                        vol.Required("view_path"): _STRICT_VIEW_PATH,
                        vol.Required("effect"): _STRICT_EFFECT,
                        vol.Optional("access_level"): _STRICT_ACCESS_LEVEL,
                    }
                )
            ],
        ),
        vol.Optional("remove_view_rules"): vol.All(
            _strict_list, vol.Length(max=STORAGE_MAX_VIEW_RULES), [_STRICT_VIEW_PATH]
        ),
        vol.Optional("reset"): _strict_bool,
    }
)
@websocket_api.async_response
async def ws_bridge_permissions_update(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Atomically apply a composite permission update (Father only)."""
    try:
        father_id = await _require_father(hass, connection)
    except Unauthorized:
        connection.send_error(
            msg["id"],
            ERR_FATHER_REQUIRED,
            "Privilege error: Father role required.",
        )
        return

    try:
        normalized = _validate_permissions_update_payload(msg)
    except BridgeValidationError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return

    target_user_id = normalized["user_id"]
    try:
        store = _get_store(hass)
    except Exception as err:
        _LOGGER.error("Domolux store unavailable for permission update: %s", err)
        connection.send_error(
            msg["id"],
            ERR_INTERNAL_ERROR,
            "An error occurred while updating permissions.",
        )
        return

    try:
        await _verify_target_family_member(hass, store, target_user_id, father_id)
    except ValueError as err:
        err_code = err.args[0] if err.args else ERR_INVALID_INPUT
        err_msg = err.args[1] if len(err.args) > 1 else str(err)
        connection.send_error(msg["id"], err_code, err_msg)
        return
    except Exception as err:
        _LOGGER.error(
            "Failed verifying target family member for permission update: %s", err
        )
        connection.send_error(
            msg["id"],
            ERR_INTERNAL_ERROR,
            "An error occurred while updating permissions.",
        )
        return

    def mutate(ps: UserPermissionSet) -> None:
        _apply_permissions_update(ps, normalized)

    try:
        new_perm_set = await _execute_atomic_permission_mutation(
            hass, target_user_id, mutate
        )
    except BridgeValidationError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return
    except Exception as err:
        _LOGGER.error(
            "Failed to apply composite permission update for user %s: %s",
            target_user_id,
            err,
        )
        connection.send_error(
            msg["id"],
            ERR_INTERNAL_ERROR,
            f"Transaction failed: {err}",
        )
        return

    orchestrator = get_revocation_orchestrator(hass)
    if orchestrator is None:
        _async_fire_permissions_updated(hass, target_user_id)

    connection.send_result(
        msg["id"],
        {
            "success": True,
            "permissions": new_perm_set.to_dict(),
            "policy_revision": _get_policy_revision(store),
        },
    )


@callback
def async_register_bridge_commands(hass: HomeAssistant) -> None:
    """Register DOMOLUX Roles bridge WebSocket commands."""
    websocket_api.async_register_command(hass, ws_bridge_context_get)
    websocket_api.async_register_command(hass, ws_bridge_context_subscribe)
    websocket_api.async_register_command(hass, ws_bridge_permissions_update)
