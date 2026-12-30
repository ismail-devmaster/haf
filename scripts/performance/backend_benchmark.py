#!/usr/bin/env python3
"""Synthetic backend micro-benchmark for Domolux View API hot paths.

This runs without a live Home Assistant instance by loading the repository's
minimal Home Assistant stubs from tests/conftest.py. It measures real
Domolux Python code, but it is a synthetic workload (not target hardware).

Usage:
    python3 scripts/performance/backend_benchmark.py --json /tmp/opencode/perf/backend.json
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import platform
import statistics
import sys
import time
import uuid
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]
IF_ROOT = ROOT / "custom_components" / "domolux_roles"
sys.path.insert(0, str(ROOT))


def _load_ha_stubs() -> None:
    """Load tests/conftest.py so homeassistant is stubbed in this process."""
    if "homeassistant" in sys.modules:
        return
    spec = importlib.util.spec_from_file_location(
        "_domolux_test_conftest", ROOT / "tests" / "conftest.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)


_load_ha_stubs()

from custom_components.domolux_roles.const import (
    ACCESS_LEVEL_CONTROL,
    ACCESS_LEVEL_READ,
    DOMAIN,
    EFFECT_ALLOW,
)
from custom_components.domolux_roles.models import (
    UserPermissionSet,
    ViewPermissionRule,
)
from custom_components.domolux_roles.permission_evaluator import (
    DomoluxPermissionEvaluator,
)
from custom_components.domolux_roles.store import DomoluxRoleStore
from custom_components.domolux_roles.view_api import (
    ws_view_get,
    ws_view_list,
)
from custom_components.domolux_roles.view_manager import DomoluxViewManager
from custom_components.domolux_roles.view_models import (
    DomoluxCardConfig,
    DomoluxCardType,
    DomoluxEntityBinding,
    DomoluxLayoutType,
    DomoluxView,
)
from custom_components.domolux_roles.view_store import DomoluxViewStore

FATHER_ID = "11111111-1111-4111-8111-111111111111"
CHILD_ID = "22222222-2222-4222-8222-222222222222"
VIEW_COUNT = 20
CARDS_PER_VIEW = 3
ENTITIES_PER_CARD = 6


def _uuid(index: int) -> str:
    return str(uuid.UUID(int=index + 1))


def _build_environment():
    hass = MagicMock()
    hass.data = {DOMAIN: {}}

    user = MagicMock(id=CHILD_ID, is_admin=False, is_owner=False)

    async def _async_get_user(user_id: str):
        if user_id == CHILD_ID:
            return user
        return None

    hass.auth.async_get_user = _async_get_user

    role_store = DomoluxRoleStore(hass)
    permissions = UserPermissionSet(
        user_id=CHILD_ID,
        default_access_level=ACCESS_LEVEL_READ,
        view_rules={
            "living-room": ViewPermissionRule(
                view_path="living-room", effect=EFFECT_ALLOW
            ),
            "bedroom": ViewPermissionRule(
                view_path="bedroom", effect=EFFECT_ALLOW
            ),
        },
    )
    role_store.set_user_permissions(permissions)

    view_store = DomoluxViewStore(hass)
    manager = DomoluxViewManager(hass, view_store, MagicMock())
    evaluator = DomoluxPermissionEvaluator(hass, role_store)

    # Deterministic registry resolution without touching real HA registries.
    def _entity_device_area(entity_id: str):
        return (f"dev_{entity_id}", f"area_{entity_id}")

    evaluator._get_entity_device_and_area = _entity_device_area  # type: ignore[method-assign]

    for v_idx in range(VIEW_COUNT):
        cards = []
        for c_idx in range(CARDS_PER_VIEW):
            bindings = [
                DomoluxEntityBinding(
                    entity_id=f"light.room_{v_idx}_{c_idx}_{e_idx}",
                    required_access=(
                        ACCESS_LEVEL_CONTROL if e_idx % 3 == 0 else ACCESS_LEVEL_READ
                    ),
                )
                for e_idx in range(ENTITIES_PER_CARD)
            ]
            cards.append(
                DomoluxCardConfig(
                    card_id=_uuid(v_idx * 100 + c_idx),
                    card_type=DomoluxCardType.ENTITIES.value,
                    title=f"Card {c_idx}",
                    entities=bindings,
                )
            )
        view_rec = DomoluxView(
            view_id=_uuid(100000 + v_idx),
            view_path="living-room" if v_idx == 0 else f"view-{v_idx}",
            title=f"View {v_idx}",
            created_by=FATHER_ID,
            layout=DomoluxLayoutType.GRID.value,
            cards=cards,
        )
        view_store.add_view(view_rec)

    hass.data[DOMAIN]["entry"] = {
        "store": role_store,
        "evaluator": evaluator,
        "view_store": view_store,
        "view_manager": manager,
    }

    connection = MagicMock()
    connection.user.id = CHILD_ID
    connection.send_result = MagicMock()
    connection.send_error = MagicMock()

    return hass, connection, evaluator, role_store, view_store, manager


async def _measure(coro_factory, *, rounds: int, iterations: int) -> dict:
    samples = []
    checksums = []
    for _ in range(rounds):
        start = time.perf_counter()
        checksum = 0
        for _ in range(iterations):
            result = await coro_factory()
            checksum += result
        samples.append((time.perf_counter() - start) * 1000)
        checksums.append(checksum)
    samples.sort()
    return {
        "iterations": iterations,
        "rounds": rounds,
        "median_ms": round(statistics.median(samples), 3),
        "min_ms": round(samples[0], 3),
        "max_ms": round(samples[-1], 3),
        "per_iteration_ms": round(statistics.median(samples) / iterations, 4),
        "checksum": checksums[-1],
    }


async def run_benchmark(rounds: int = 5) -> dict:
    hass, connection, evaluator, role_store, _view_store, _manager = (
        _build_environment()
    )

    # Warmup (also validates the workload really evaluates entities).
    msg_get = {"id": 1, "type": "domolux/view/get", "view_path": "living-room"}
    await ws_view_get(hass, connection, msg_get)
    assert connection.send_result.call_count == 1

    async def ws_get_once():
        connection.send_result.reset_mock()
        await ws_view_get(hass, connection, msg_get)
        result = connection.send_result.call_args[0][1]
        return len(result["view"]["cards"][0]["entities"])

    async def ws_list_once():
        connection.send_result.reset_mock()
        msg = {"id": 2, "type": "domolux/view/list"}
        await ws_view_list(hass, connection, msg)
        result = connection.send_result.call_args[0][1]
        return len(result["views"])

    entity_id = "light.room_0_0_0"

    async def entity_once():
        res = await evaluator.evaluate_entity_access(
            CHILD_ID, entity_id, required_level=ACCESS_LEVEL_CONTROL
        )
        return 1 if res.granted else 0

    async def view_once():
        res = await evaluator.evaluate_view_access(CHILD_ID, "living-room")
        return 1 if res.allowed else 0

    results = {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "workload": {
                "views": VIEW_COUNT,
                "cards_per_view": CARDS_PER_VIEW,
                "entities_per_card": ENTITIES_PER_CARD,
                "requested_view_bindings": CARDS_PER_VIEW * ENTITIES_PER_CARD,
            },
            "note": "Synthetic dev-host workload using repository HA stubs; not target hardware.",
        },
        "cases": {
            "ws_view_get_redaction": await _measure(
                ws_get_once, rounds=rounds, iterations=25
            ),
            "ws_view_list": await _measure(ws_list_once, rounds=rounds, iterations=25),
            "evaluate_entity_access": await _measure(
                entity_once, rounds=rounds, iterations=1000
            ),
            "evaluate_view_access": await _measure(
                view_once, rounds=rounds, iterations=1000
            ),
        },
        "correctness": {
            "living_room_card_entities_returned": CARDS_PER_VIEW * ENTITIES_PER_CARD,
            "views_listed": VIEW_COUNT,
            "store_revisions": role_store.revisions,
        },
    }
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", dest="json_path", default=None)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()

    report = asyncio.run(run_benchmark(rounds=args.rounds))
    output = json.dumps(report, indent=2)
    print(output)
    if args.json_path:
        path = Path(args.json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(output + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
