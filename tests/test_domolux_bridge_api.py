"""Security, contract and regression tests for the DOMOLUX bridge API."""

from __future__ import annotations

import asyncio
import inspect
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.exceptions import Unauthorized

from custom_components.domolux_roles.bridge_api import (
    ERR_ACCESS_DENIED,
    ERR_INVALID_INPUT,
    ERR_RULE_NOT_FOUND,
    ERR_UNAUTHORIZED,
    async_register_bridge_commands,
    build_context_for_connection,
    ws_bridge_context_get,
    ws_bridge_context_subscribe,
    ws_bridge_permissions_update,
)
from custom_components.domolux_roles.const import (
    ACCESS_LEVEL_CONTROL,
    ACCESS_LEVEL_NONE,
    ACCESS_LEVEL_READ,
    DOMAIN,
    EFFECT_ALLOW,
    EFFECT_DENY,
    STATUS_ACTIVE,
    STATUS_SUSPENDED_DISABLED,
    TARGET_DEVICE,
    TARGET_ENTITY,
)
from custom_components.domolux_roles.family_api import (
    ERR_CANNOT_TARGET_FATHER,
    ERR_FAMILY_USER_NOT_FOUND,
)
from custom_components.domolux_roles.models import (
    EntityPermissionRule,
    FamilyMemberRecord,
    FatherRoleAssignment,
    FatherRoleStatus,
    UserPermissionSet,
    ViewPermissionRule,
)
from custom_components.domolux_roles.revocation import DomoluxRevocationOrchestrator
from custom_components.domolux_roles.role_manager import DomoluxRoleManager
from custom_components.domolux_roles.session_registry import DomoluxSessionRegistry
from custom_components.domolux_roles.store import DomoluxRoleStore

FATHER_ID = "11111111-1111-4111-8111-111111111111"
CHILD_ID = "22222222-2222-4222-8222-222222222222"
OTHER_CHILD_ID = "33333333-3333-4333-8333-333333333333"
ADMIN_ID = "99999999-9999-4999-8999-999999999999"
OWNER_ID = "88888888-8888-4888-8888-888888888888"
UNMANAGED_ID = "44444444-4444-4444-8444-444444444444"


class FakeBus:
    """Minimal deterministic HA event bus test double."""

    def __init__(self) -> None:
        self.listeners: dict[str, list] = {}
        self.fired: list[tuple[str, dict]] = []
        self.pending: list = []

    def async_listen(self, event_type, callback):
        self.listeners.setdefault(event_type, []).append(callback)

        def _unsub():
            callbacks = self.listeners.get(event_type, [])
            if callback in callbacks:
                callbacks.remove(callback)

        return _unsub

    def async_fire(self, event_type, data):
        self.fired.append((event_type, dict(data)))
        for callback in list(self.listeners.get(event_type, [])):
            result = callback(SimpleNamespace(event_type=event_type, data=dict(data)))
            if inspect.isawaitable(result):
                self.pending.append(result)

    async def emit(self, event_type, data):
        self.fired.append((event_type, dict(data)))
        for callback in list(self.listeners.get(event_type, [])):
            result = callback(SimpleNamespace(event_type=event_type, data=dict(data)))
            if inspect.isawaitable(result):
                await result

    async def drain(self):
        while self.pending:
            await self.pending.pop(0)


def _make_user(
    user_id: str,
    *,
    name: str,
    username: str,
    is_admin: bool = False,
    is_owner: bool = False,
    is_disabled: bool = False,
):
    user = MagicMock()
    user.id = user_id
    user.name = name
    user.username = username
    user.is_admin = is_admin
    user.is_owner = is_owner
    user.is_disabled = is_disabled
    user.is_active = not is_disabled
    return user


def _setup_hass():
    hass = MagicMock()
    bus = FakeBus()
    hass.bus = bus

    users = {
        FATHER_ID: _make_user(FATHER_ID, name="Father Account", username="father"),
        CHILD_ID: _make_user(CHILD_ID, name="Kid Account", username="kid"),
        OTHER_CHILD_ID: _make_user(
            OTHER_CHILD_ID, name="Other Kid", username="otherkid"
        ),
        ADMIN_ID: _make_user(
            ADMIN_ID, name="Admin", username="admin", is_admin=True
        ),
        OWNER_ID: _make_user(
            OWNER_ID, name="Owner", username="owner", is_owner=True
        ),
        UNMANAGED_ID: _make_user(
            UNMANAGED_ID, name="Unmanaged", username="unmanaged"
        ),
    }

    async def _get_user(user_id):
        return users.get(user_id)

    hass.auth = MagicMock()
    hass.auth.async_get_user = AsyncMock(side_effect=_get_user)
    hass.auth.async_get_users = AsyncMock(return_value=list(users.values()))
    hass.auth._users = {}

    store_helper = MagicMock()
    store_helper.async_load = AsyncMock(return_value=None)
    store_helper.async_save = AsyncMock(return_value=None)

    store = DomoluxRoleStore(hass)
    store._store = store_helper
    store.set_father(
        FatherRoleAssignment(
            user_id=FATHER_ID,
            assigned_at="2026-01-01T00:00:00+00:00",
            assigned_by="system",
            status=FatherRoleStatus.ACTIVE,
        )
    )
    store.add_family_member(
        FamilyMemberRecord(
            user_id=CHILD_ID,
            display_name="Kid Account",
            username="kid",
            managed_group_id="domolux-family-child",
            status=STATUS_ACTIVE,
        )
    )
    store.add_family_member(
        FamilyMemberRecord(
            user_id=OTHER_CHILD_ID,
            display_name="Other Kid",
            username="otherkid",
            managed_group_id="domolux-family-other",
            status=STATUS_ACTIVE,
        )
    )

    manager = DomoluxRoleManager(hass, store)
    registry = DomoluxSessionRegistry()
    adapter = MagicMock()
    adapter.async_sync_managed_user_permissions = AsyncMock()
    adapter.async_assign_native_user_group = AsyncMock()

    hass.data = {
        DOMAIN: {
            "entry": {
                "store": store,
                "manager": manager,
                "adapter": adapter,
                "session_registry": registry,
            }
        }
    }

    return {
        "hass": hass,
        "bus": bus,
        "store": store,
        "manager": manager,
        "registry": registry,
        "adapter": adapter,
        "users": users,
    }


def _connection(env, user, *, subscriptions=None):
    connection = MagicMock()
    connection.user = user
    connection.hass = env["hass"]
    connection.subscriptions = subscriptions if subscriptions is not None else {}
    connection.send_result = MagicMock()
    connection.send_error = MagicMock()
    connection.send_event = MagicMock()
    return connection


def _seed_child_permissions(env, *, user_id=CHILD_ID):
    env["store"].set_user_permissions(
        UserPermissionSet(
            user_id=user_id,
            default_access_level=ACCESS_LEVEL_READ,
            entity_rules={
                "rule-device-1": EntityPermissionRule(
                    rule_id="rule-device-1",
                    target_type=TARGET_DEVICE,
                    target_id="device_kitchen",
                    access_level=ACCESS_LEVEL_READ,
                )
            },
            view_rules={
                "old-view": ViewPermissionRule(
                    view_path="old-view", effect=EFFECT_ALLOW, access_level=ACCESS_LEVEL_CONTROL
                )
            },
        )
    )


def _listener(bus, event_type):
    callbacks = bus.listeners.get(event_type, [])
    assert callbacks, f"no listener registered for {event_type}"
    return callbacks[-1]


def _error_code(connection):
    connection.send_error.assert_called()
    return connection.send_error.call_args[0][1]


# ---------------------------------------------------------------------------
# Registration and context identity/authorization
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_bridge_commands_registered():
    hass = MagicMock()
    with patch(
        "custom_components.domolux_roles.bridge_api.websocket_api.async_register_command"
    ) as register:
        async_register_bridge_commands(hass)

    registered = {
        call.args[1]._ws_schema["type"]: call.args[1]
        for call in register.call_args_list
    }
    assert set(registered) == {
        "domolux/bridge/context/get",
        "domolux/bridge/context/subscribe",
        "domolux/bridge/permissions/update",
    }


@pytest.mark.asyncio
async def test_context_get_father_capabilities_and_all_access():
    env = _setup_hass()
    connection = _connection(env, env["users"][FATHER_ID])

    await ws_bridge_context_get(hass=env["hass"], connection=connection, msg={"id": 1})

    connection.send_error.assert_not_called()
    connection.send_result.assert_called_once()
    result = connection.send_result.call_args[0][1]
    context = result["context"]

    assert context["schema_version"] == 1
    assert context["user"]["id"] == FATHER_ID
    assert context["user"]["display_name"] == "Father Account"
    assert context["identity"] == {
        "role": "father",
        "identity_kind": "father",
        "is_father": True,
        "is_admin": False,
        "is_owner": False,
        "is_managed_member": False,
        "member_status": None,
        "active": True,
        "father_assigned": True,
    }
    assert context["capabilities"] == {
        "can_manage_father_assignment": False,
        "can_manage_family": True,
        "can_manage_permissions": True,
        "can_manage_views": True,
        "can_read_catalog": True,
        "can_preview_as_child": True,
        "can_read_own_permissions": True,
        "can_read_own_views": True,
        "can_subscribe_context": True,
    }
    assert context["permissions"] == {
        "all_access": True,
        "default_access_level": ACCESS_LEVEL_CONTROL,
        "entity_rules": {},
        "view_rules": {},
    }
    assert context["policy_revision"] == env["store"].revisions["profile"]
    assert set(context["revisions"]) == {"profile", "registry", "catalog"}
    serialized = json.dumps(context)
    for forbidden in ("password", "token", "secret"):
        assert forbidden not in serialized


@pytest.mark.asyncio
async def test_context_get_child_returns_only_own_effective_permissions():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    _seed_child_permissions(env, user_id=OTHER_CHILD_ID)
    # Make the other child's rules visibly different.
    other_ps = env["store"].get_user_permissions(OTHER_CHILD_ID)
    other_ps.default_access_level = ACCESS_LEVEL_CONTROL
    other_ps.entity_rules["other-secret-rule"] = EntityPermissionRule(
        rule_id="other-secret-rule",
        target_type=TARGET_ENTITY,
        target_id="light.other_secret",
        access_level=ACCESS_LEVEL_CONTROL,
    )
    connection = _connection(env, env["users"][CHILD_ID])

    await ws_bridge_context_get(env["hass"], connection, {"id": 2})

    context = connection.send_result.call_args[0][1]["context"]
    assert context["identity"]["role"] == "user"
    assert context["identity"]["identity_kind"] == "child"
    assert context["identity"]["is_managed_member"] is True
    assert context["identity"]["member_status"] == STATUS_ACTIVE
    assert context["identity"]["active"] is True
    assert context["capabilities"]["can_manage_family"] is False
    assert context["capabilities"]["can_manage_permissions"] is False
    assert context["capabilities"]["can_manage_views"] is False
    assert context["capabilities"]["can_read_catalog"] is False
    assert context["capabilities"]["can_manage_father_assignment"] is False
    assert context["capabilities"]["can_preview_as_child"] is False
    assert context["capabilities"]["can_read_own_permissions"] is True
    assert context["capabilities"]["can_read_own_views"] is True
    assert context["capabilities"]["can_subscribe_context"] is True
    assert context["permissions"]["all_access"] is False
    assert context["permissions"]["default_access_level"] == ACCESS_LEVEL_READ
    assert "rule-device-1" in context["permissions"]["entity_rules"]
    assert "other-secret-rule" not in context["permissions"]["entity_rules"]
    assert context["permissions"]["view_rules"]["old-view"]["effect"] == EFFECT_ALLOW


@pytest.mark.asyncio
async def test_context_get_admin_and_owner_precedence():
    env = _setup_hass()
    admin_conn = _connection(env, env["users"][ADMIN_ID])
    await ws_bridge_context_get(env["hass"], admin_conn, {"id": 3})
    admin_ctx = admin_conn.send_result.call_args[0][1]["context"]
    assert admin_ctx["identity"]["role"] == "user"
    assert admin_ctx["identity"]["identity_kind"] == "admin"
    assert admin_ctx["identity"]["is_admin"] is True
    assert admin_ctx["identity"]["is_father"] is False
    assert admin_ctx["permissions"]["all_access"] is True
    assert admin_ctx["capabilities"]["can_manage_father_assignment"] is True
    assert admin_ctx["capabilities"]["can_manage_family"] is False
    assert admin_ctx["capabilities"]["can_preview_as_child"] is True

    owner_conn = _connection(env, env["users"][OWNER_ID])
    await ws_bridge_context_get(env["hass"], owner_conn, {"id": 4})
    owner_ctx = owner_conn.send_result.call_args[0][1]["context"]
    assert owner_ctx["identity"]["identity_kind"] == "owner"
    assert owner_ctx["identity"]["is_owner"] is True
    assert owner_ctx["capabilities"]["can_manage_father_assignment"] is True


@pytest.mark.asyncio
async def test_context_get_ignores_forged_client_identity():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    connection = _connection(env, env["users"][CHILD_ID])

    await ws_bridge_context_get(
        env["hass"],
        connection,
        {
            "id": 5,
            "user_id": FATHER_ID,
            "role": "father",
            "is_admin": True,
            "token": "forged",
        },
    )

    context = connection.send_result.call_args[0][1]["context"]
    assert context["user"]["id"] == CHILD_ID
    assert context["identity"]["role"] == "user"
    assert context["identity"]["is_father"] is False
    assert context["identity"]["is_admin"] is False
    assert context["capabilities"]["can_manage_permissions"] is False


@pytest.mark.asyncio
async def test_context_disabled_and_suspended_users_are_inactive():
    env = _setup_hass()
    disabled_conn = _connection(env, env["users"][CHILD_ID])
    disabled_conn.user.is_disabled = True
    disabled_conn.user.is_active = False
    await ws_bridge_context_get(env["hass"], disabled_conn, {"id": 6})
    disabled_conn.send_result.assert_not_called()
    assert disabled_conn.send_error.call_args[0][1] == ERR_UNAUTHORIZED

    # Managed member with suspended status but active HA connection: context
    # reports inactive and empty effective permissions.
    member = env["store"].get_family_member(CHILD_ID)
    member.status = STATUS_SUSPENDED_DISABLED
    _seed_child_permissions(env, user_id=CHILD_ID)
    active_child_user = _make_user(CHILD_ID, name="Kid Account", username="kid")
    env["users"][CHILD_ID] = active_child_user
    suspended_conn = _connection(env, active_child_user)
    await ws_bridge_context_get(env["hass"], suspended_conn, {"id": 7})
    ctx = suspended_conn.send_result.call_args[0][1]["context"]
    assert ctx["identity"]["active"] is False
    assert ctx["identity"]["member_status"] == STATUS_SUSPENDED_DISABLED
    assert ctx["capabilities"]["can_subscribe_context"] is False
    assert ctx["permissions"] == {
        "all_access": False,
        "default_access_level": ACCESS_LEVEL_NONE,
        "entity_rules": {},
        "view_rules": {},
    }


@pytest.mark.asyncio
async def test_context_default_deny_for_unmanaged_user():
    env = _setup_hass()
    connection = _connection(env, env["users"][UNMANAGED_ID])
    await ws_bridge_context_get(env["hass"], connection, {"id": 8})
    ctx = connection.send_result.call_args[0][1]["context"]
    assert ctx["identity"]["identity_kind"] == "user"
    assert ctx["identity"]["is_managed_member"] is False
    assert ctx["permissions"] == {
        "all_access": False,
        "default_access_level": ACCESS_LEVEL_NONE,
        "entity_rules": {},
        "view_rules": {},
    }
    # Existing resolver default-deny remains in force for unmanaged users.
    from custom_components.domolux_roles.resolver import resolve_entity_access

    evaluation = resolve_entity_access(
        env["store"].get_user_permissions(UNMANAGED_ID),
        {"light.kitchen": (None, None)},
        UNMANAGED_ID,
        "light.kitchen",
        required_level=ACCESS_LEVEL_READ,
    )
    assert evaluation.granted is False
    assert evaluation.access_level == ACCESS_LEVEL_NONE


# ---------------------------------------------------------------------------
# Context subscription behavior
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_context_subscription_initial_result_cleanup_and_kinds():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    connection = _connection(env, env["users"][CHILD_ID])

    await ws_bridge_context_subscribe(env["hass"], connection, {"id": 11})

    connection.send_error.assert_not_called()
    connection.send_result.assert_called_once()
    msg_id, payload = connection.send_result.call_args[0]
    assert msg_id == 11
    assert payload["subscribed"] is True
    assert payload["context"]["user"]["id"] == CHILD_ID
    assert 11 in connection.subscriptions
    assert env["registry"].is_tracked(connection) is True
    subs = env["registry"].subscriptions_for_user(CHILD_ID)
    assert len(subs) == 1
    assert subs[0].kind == "context"
    for event_type in (
        "domolux_permissions_updated",
        "domolux_role_changed",
        "domolux_family_changed",
        "domolux_view_updated",
        "domolux_context_changed",
    ):
        assert event_type in env["bus"].listeners

    # Simulate HA closing the connection: the registry cleanup removes both
    # the subscription record and all bus listeners.
    connection.subscriptions[11]()
    assert env["registry"].subscriptions_for_user(CHILD_ID) == []
    for event_type in list(env["bus"].listeners):
        assert env["bus"].listeners[event_type] == []


@pytest.mark.asyncio
async def test_context_subscription_permission_events_self_only_and_deduped():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    _seed_child_permissions(env, user_id=OTHER_CHILD_ID)
    connection = _connection(env, env["users"][CHILD_ID])
    await ws_bridge_context_subscribe(env["hass"], connection, {"id": 12})
    connection.send_event.reset_mock()

    # Permission events for another user must never reach this subscriber.
    env["store"].get_user_permissions(OTHER_CHILD_ID).default_access_level = ACCESS_LEVEL_CONTROL
    await env["bus"].emit(
        "domolux_permissions_updated",
        {"user_id": OTHER_CHILD_ID, "reason": "permission.updated"},
    )
    connection.send_event.assert_not_called()

    # Own permission change is delivered once with recomputed permissions.
    env["store"].get_user_permissions(CHILD_ID).default_access_level = ACCESS_LEVEL_CONTROL
    env["store"].bump_revisions(profile=True)
    await env["bus"].emit(
        "domolux_permissions_updated",
        {"user_id": CHILD_ID, "reason": "permission.updated"},
    )
    connection.send_event.assert_called_once()
    event_id, event_payload = connection.send_event.call_args[0]
    assert event_id == 12
    assert event_payload["event"] == "context_changed"
    assert event_payload["reason"] == "permission.updated"
    assert event_payload["context"]["permissions"]["default_access_level"] == ACCESS_LEVEL_CONTROL

    # Re-delivering an event with no context change is deduped even though
    # generated_at changes.
    connection.send_event.reset_mock()
    await env["bus"].emit(
        "domolux_permissions_updated",
        {"user_id": CHILD_ID, "reason": "permission.updated"},
    )
    connection.send_event.assert_not_called()


@pytest.mark.asyncio
async def test_context_subscription_role_family_view_relevance():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    child_conn = _connection(env, env["users"][CHILD_ID])
    await ws_bridge_context_subscribe(env["hass"], child_conn, {"id": 13})
    child_conn.send_event.reset_mock()

    # A child is not a privileged observer of other members' role changes.
    env["store"].bump_revisions(profile=True)
    await env["bus"].emit(
        "domolux_role_changed",
        {"user_id": OTHER_CHILD_ID, "role": "father"},
    )
    child_conn.send_event.assert_not_called()

    # Child's own family state changes are delivered and recomputed.
    member = env["store"].get_family_member(CHILD_ID)
    member.status = STATUS_SUSPENDED_DISABLED
    await env["bus"].emit(
        "domolux_family_changed",
        {"user_id": CHILD_ID, "action": "disabled"},
    )
    child_conn.send_event.assert_called_once()
    payload = child_conn.send_event.call_args[0][1]
    assert payload["event"] == "context_changed"
    assert payload["context"]["identity"]["active"] is False
    assert payload["context"]["permissions"]["all_access"] is False

    # Father is a privileged observer and receives role/family changes for
    # children, plus view changes.
    father_conn = _connection(env, env["users"][FATHER_ID])
    await ws_bridge_context_subscribe(env["hass"], father_conn, {"id": 14})
    father_conn.send_event.reset_mock()

    env["store"].bump_revisions(profile=True)
    await env["bus"].emit(
        "domolux_role_changed",
        {"user_id": CHILD_ID, "role": "user"},
    )
    father_conn.send_event.assert_called_once()
    assert father_conn.send_event.call_args[0][1]["reason"] == "role_changed"

    father_conn.send_event.reset_mock()
    env["store"].bump_revisions(profile=True)
    await env["bus"].emit(
        "domolux_view_updated",
        {"action": "updated", "view_id": "v1", "view_path": "home"},
    )
    father_conn.send_event.assert_called_once()
    assert father_conn.send_event.call_args[0][1]["reason"] == "view_updated"


@pytest.mark.asyncio
async def test_context_subscription_registry_refresh_notifies():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    connection = _connection(env, env["users"][CHILD_ID])
    await ws_bridge_context_subscribe(env["hass"], connection, {"id": 15})
    connection.send_event.reset_mock()

    env["store"].get_user_permissions(CHILD_ID).default_access_level = ACCESS_LEVEL_CONTROL
    env["store"].bump_revisions(profile=True)
    notified = env["registry"].refresh_user_subscriptions(
        CHILD_ID, reason="permission.reduced"
    )
    assert notified >= 1
    for _ in range(10):
        await asyncio.sleep(0)

    connection.send_event.assert_called_once()
    payload = connection.send_event.call_args[0][1]
    assert payload["event"] == "context_changed"
    assert payload["reason"] == "subscription_refresh"
    assert payload["context"]["permissions"]["default_access_level"] == ACCESS_LEVEL_CONTROL


@pytest.mark.asyncio
async def test_context_subscription_rejects_disabled_and_inactive_users():
    env = _setup_hass()
    disabled_user = _make_user(
        CHILD_ID, name="Kid Account", username="kid", is_disabled=True
    )
    disabled_conn = _connection(env, disabled_user)
    await ws_bridge_context_subscribe(env["hass"], disabled_conn, {"id": 16})
    disabled_conn.send_error.assert_called_once()
    assert disabled_conn.send_error.call_args[0][1] == ERR_UNAUTHORIZED
    assert env["registry"].connection_count() == 0
    assert all(not v for v in env["bus"].listeners.values())

    member = env["store"].get_family_member(CHILD_ID)
    member.status = STATUS_SUSPENDED_DISABLED
    inactive_conn = _connection(env, env["users"][CHILD_ID])
    await ws_bridge_context_subscribe(env["hass"], inactive_conn, {"id": 17})
    inactive_conn.send_error.assert_called_once()
    assert inactive_conn.send_error.call_args[0][1] == ERR_ACCESS_DENIED
    assert env["registry"].connection_count() == 0


# ---------------------------------------------------------------------------
# Composite permission update validation / authorization / atomicity
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_bridge_permissions_update_requires_father():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)

    for caller_id in (CHILD_ID, ADMIN_ID):
        connection = _connection(env, env["users"][caller_id])
        msg = {
            "id": 21,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "default_access_level": ACCESS_LEVEL_CONTROL,
        }
        await ws_bridge_permissions_update(env["hass"], connection, msg)
        connection.send_error.assert_called_once_with(
            21,
            "unauthorized",
            "Privilege error: Father role required.",
        )
        connection.send_result.assert_not_called()

    env["adapter"].async_sync_managed_user_permissions.assert_not_awaited()
    assert (
        env["store"].get_user_permissions(CHILD_ID).default_access_level
        == ACCESS_LEVEL_READ
    )
    # Denied attempts may emit the existing audit event, but never policy
    # mutation events.
    assert not [
        event_type
        for event_type, _ in env["bus"].fired
        if event_type
        in {
            "domolux_permissions_updated",
            "domolux_role_changed",
            "domolux_context_changed",
        }
    ]


@pytest.mark.asyncio
async def test_bridge_permissions_update_validation_errors_are_fail_closed():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    connection = _connection(env, env["users"][FATHER_ID])
    before = env["store"].get_user_permissions(CHILD_ID).to_dict()

    invalid_messages = [
        {
            "id": 30,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "role": "father",
            "default_access_level": ACCESS_LEVEL_READ,
        },
        {
            "id": 31,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
        },
        {
            "id": 32,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "reset": True,
            "default_access_level": ACCESS_LEVEL_NONE,
        },
        {
            "id": 33,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "reset": False,
        },
        {
            "id": 34,
            "type": "domolux/bridge/permissions/update",
            "user_id": "not-a-uuid",
            "default_access_level": ACCESS_LEVEL_READ,
        },
        {
            "id": 35,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "default_access_level": "superuser",
        },
        {
            "id": 36,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "set_entity_rules": [],
        },
        {
            "id": 37,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "set_entity_rules": [
                {
                    "target_type": "planet",
                    "target_id": "mars",
                    "access_level": ACCESS_LEVEL_READ,
                }
            ],
        },
        {
            "id": 38,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "set_entity_rules": [
                {
                    "target_type": TARGET_ENTITY,
                    "target_id": "light.ok",
                    "access_level": ACCESS_LEVEL_READ,
                    "is_admin": True,
                }
            ],
        },
        {
            "id": 39,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "set_view_rules": [
                {
                    "view_path": "Bad Path!",
                    "effect": EFFECT_ALLOW,
                }
            ],
        },
        {
            "id": 40,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "set_view_rules": [
                {
                    "view_path": "kids-room",
                    "effect": EFFECT_ALLOW,
                    "access_level": "root",
                }
            ],
        },
        {
            "id": 41,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "remove_entity_rules": ["missing-rule"],
        },
        {
            "id": 42,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "remove_entity_rules": ["rule-device-1", "rule-device-1"],
        },
        {
            "id": 43,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "remove_view_rules": ["missing-view"],
        },
        {
            "id": 44,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "set_entity_rules": [
                {
                    "target_type": TARGET_ENTITY,
                    "target_id": "light.ok",
                    "access_level": ACCESS_LEVEL_READ,
                }
            ]
            * 300,
        },
    ]

    for msg in invalid_messages:
        connection.reset_mock()
        await ws_bridge_permissions_update(env["hass"], connection, msg)
        connection.send_error.assert_called_once()
        connection.send_result.assert_not_called()
        code = connection.send_error.call_args[0][1]
        expected = ERR_RULE_NOT_FOUND if msg["id"] in (41, 43) else ERR_INVALID_INPUT
        assert code == expected, (msg, code)

    env["adapter"].async_sync_managed_user_permissions.assert_not_awaited()
    env["store"]._store.async_save.assert_not_awaited()
    assert env["store"].get_user_permissions(CHILD_ID).to_dict() == before
    assert env["bus"].fired == []


@pytest.mark.asyncio
async def test_bridge_permissions_update_composite_success_without_orchestrator():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    before_revision = env["store"].revisions["profile"]
    connection = _connection(env, env["users"][FATHER_ID])
    msg = {
        "id": 50,
        "type": "domolux/bridge/permissions/update",
        "user_id": CHILD_ID,
        "default_access_level": ACCESS_LEVEL_CONTROL,
        "remove_entity_rules": ["rule-device-1"],
        "set_entity_rules": [
            {
                "target_type": TARGET_ENTITY,
                "target_id": "light.kitchen",
                "access_level": ACCESS_LEVEL_READ,
                "rule_id": "rule-light-kitchen",
            }
        ],
        "remove_view_rules": ["old-view"],
        "set_view_rules": [
            {
                "view_path": "kids-room",
                "effect": EFFECT_DENY,
            },
            {
                "view_path": "living-room",
                "effect": EFFECT_ALLOW,
                "access_level": ACCESS_LEVEL_READ,
            },
        ],
    }

    await ws_bridge_permissions_update(env["hass"], connection, msg)

    connection.send_error.assert_not_called()
    connection.send_result.assert_called_once()
    result_id, result = connection.send_result.call_args[0]
    assert result_id == 50
    assert result["success"] is True
    assert result["policy_revision"] == env["store"].revisions["profile"]
    assert result["policy_revision"] > before_revision
    perms = result["permissions"]
    assert perms["default_access_level"] == ACCESS_LEVEL_CONTROL
    assert "rule-device-1" not in perms["entity_rules"]
    assert perms["entity_rules"]["rule-light-kitchen"] == {
        "rule_id": "rule-light-kitchen",
        "target_type": TARGET_ENTITY,
        "target_id": "light.kitchen",
        "access_level": ACCESS_LEVEL_READ,
        "created_at": perms["entity_rules"]["rule-light-kitchen"]["created_at"],
        "updated_at": perms["entity_rules"]["rule-light-kitchen"]["updated_at"],
    }
    assert "old-view" not in perms["view_rules"]
    assert perms["view_rules"]["kids-room"]["effect"] == EFFECT_DENY
    assert perms["view_rules"]["kids-room"]["access_level"] == ACCESS_LEVEL_NONE
    assert perms["view_rules"]["living-room"]["effect"] == EFFECT_ALLOW
    assert perms["view_rules"]["living-room"]["access_level"] == ACCESS_LEVEL_READ

    env["adapter"].async_sync_managed_user_permissions.assert_awaited_once()
    env["store"]._store.async_save.assert_awaited_once()
    assert env["bus"].fired == [
        ("domolux_permissions_updated", {"user_id": CHILD_ID})
    ]

    # Persisted store state and context agree on the new effective grants.
    stored = env["store"].get_user_permissions(CHILD_ID)
    assert stored.default_access_level == ACCESS_LEVEL_CONTROL
    father_ctx = await build_context_for_connection(
        env["hass"], _connection(env, env["users"][FATHER_ID])
    )
    assert father_ctx["identity"]["is_father"] is True


@pytest.mark.asyncio
async def test_bridge_permissions_update_reset_success():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    connection = _connection(env, env["users"][FATHER_ID])

    await ws_bridge_permissions_update(
        env["hass"],
        connection,
        {
            "id": 51,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "reset": True,
        },
    )

    connection.send_error.assert_not_called()
    result = connection.send_result.call_args[0][1]
    assert result["permissions"]["default_access_level"] == ACCESS_LEVEL_NONE
    assert result["permissions"]["entity_rules"] == {}
    assert result["permissions"]["view_rules"] == {}
    env["adapter"].async_sync_managed_user_permissions.assert_awaited_once()
    assert env["bus"].fired == [
        ("domolux_permissions_updated", {"user_id": CHILD_ID})
    ]


@pytest.mark.asyncio
async def test_bridge_permissions_update_missing_rule_is_atomic():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    before = env["store"].get_user_permissions(CHILD_ID).to_dict()
    connection = _connection(env, env["users"][FATHER_ID])

    await ws_bridge_permissions_update(
        env["hass"],
        connection,
        {
            "id": 52,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "default_access_level": ACCESS_LEVEL_CONTROL,
            "remove_entity_rules": ["missing-rule"],
        },
    )

    connection.send_result.assert_not_called()
    assert connection.send_error.call_args[0][1] == ERR_RULE_NOT_FOUND
    env["adapter"].async_sync_managed_user_permissions.assert_not_awaited()
    env["store"]._store.async_save.assert_not_awaited()
    assert env["store"].get_user_permissions(CHILD_ID).to_dict() == before
    assert env["bus"].fired == []


@pytest.mark.asyncio
async def test_bridge_permissions_update_ha_sync_failure_is_atomic():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)
    before = env["store"].get_user_permissions(CHILD_ID).to_dict()
    env["adapter"].async_sync_managed_user_permissions.side_effect = RuntimeError(
        "HA policy error"
    )
    connection = _connection(env, env["users"][FATHER_ID])

    await ws_bridge_permissions_update(
        env["hass"],
        connection,
        {
            "id": 53,
            "type": "domolux/bridge/permissions/update",
            "user_id": CHILD_ID,
            "default_access_level": ACCESS_LEVEL_CONTROL,
        },
    )

    connection.send_result.assert_not_called()
    connection.send_error.assert_called_once()
    assert "HA policy error" in connection.send_error.call_args[0][2]
    env["store"]._store.async_save.assert_not_awaited()
    assert env["store"].get_user_permissions(CHILD_ID).to_dict() == before
    assert env["bus"].fired == []


@pytest.mark.asyncio
async def test_bridge_permissions_update_rejects_unmanaged_admin_and_father_targets():
    env = _setup_hass()
    connection = _connection(env, env["users"][FATHER_ID])

    async def call(target_id, msg_id):
        connection.reset_mock()
        await ws_bridge_permissions_update(
            env["hass"],
            connection,
            {
                "id": msg_id,
                "type": "domolux/bridge/permissions/update",
                "user_id": target_id,
                "default_access_level": ACCESS_LEVEL_READ,
            },
        )

    await call(FATHER_ID, 60)
    assert connection.send_error.call_args[0][1] == ERR_CANNOT_TARGET_FATHER

    await call(UNMANAGED_ID, 61)
    assert connection.send_error.call_args[0][1] == ERR_FAMILY_USER_NOT_FOUND

    # A managed record that maps to an HA admin is rejected by target checks.
    env["store"].add_family_member(
        FamilyMemberRecord(
            user_id=ADMIN_ID,
            display_name="Admin Member",
            username="adminmember",
            managed_group_id="domolux-family-admin",
            status=STATUS_ACTIVE,
        )
    )
    await call(ADMIN_ID, 62)
    assert connection.send_error.call_args[0][1] == "cannot_target_admin"

    env["adapter"].async_sync_managed_user_permissions.assert_not_awaited()
    assert env["bus"].fired == []


@pytest.mark.asyncio
async def test_bridge_update_with_orchestrator_single_event_and_syncs_subscriber():
    env = _setup_hass()
    _seed_child_permissions(env, user_id=CHILD_ID)

    # Install a real revocation orchestrator so the update follows the same
    # ordered revocation/event/revision path as the rest of the integration.
    audit = MagicMock()
    audit.record.return_value = {"id": 1}
    orchestrator = DomoluxRevocationOrchestrator(
        env["hass"],
        env["store"],
        registry=env["registry"],
        adapter=env["adapter"],
        audit=audit,
    )
    env["hass"].data[DOMAIN]["entry"]["revocation"] = orchestrator

    child_conn = _connection(env, env["users"][CHILD_ID])
    await ws_bridge_context_subscribe(env["hass"], child_conn, {"id": 70})
    child_conn.send_event.reset_mock()

    father_conn = _connection(env, env["users"][FATHER_ID])
    msg = {
        "id": 71,
        "type": "domolux/bridge/permissions/update",
        "user_id": CHILD_ID,
        "default_access_level": ACCESS_LEVEL_CONTROL,
    }
    await ws_bridge_permissions_update(env["hass"], father_conn, msg)

    father_conn.send_error.assert_not_called()
    result = father_conn.send_result.call_args[0][1]
    assert result["success"] is True
    assert result["permissions"]["default_access_level"] == ACCESS_LEVEL_CONTROL

    # Orchestrator fires exactly one permissions event (the bridge handler
    # must not add a duplicate fallback event when the orchestrator exists).
    permission_events = [
        payload
        for event_type, payload in env["bus"].fired
        if event_type == "domolux_permissions_updated"
    ]
    assert len(permission_events) == 1
    assert permission_events[0]["user_id"] == CHILD_ID

    # The subscribed child's context is refreshed after the event/revision.
    for _ in range(10):
        await asyncio.sleep(0)
    await env["bus"].drain()
    for _ in range(10):
        await asyncio.sleep(0)
    child_conn.send_event.assert_called()
    payload = child_conn.send_event.call_args[0][1]
    assert payload["event"] == "context_changed"
    assert payload["context"]["permissions"]["default_access_level"] == ACCESS_LEVEL_CONTROL

    orchestrator_events = [
        payload
        for event_type, payload in env["bus"].fired
        if event_type == "domolux_permissions_updated"
    ]
    assert len(orchestrator_events) == 1
