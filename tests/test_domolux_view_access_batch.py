"""Regression tests for batched/cached Domolux view access evaluation.

The optimized read path reuses one permission snapshot and one entity->view
map for all bindings in a WebSocket response. These tests protect correctness
when views mutate and ensure batch results match per-entity evaluation.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.domolux_roles.const import (
    ACCESS_LEVEL_CONTROL,
    ACCESS_LEVEL_NONE,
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
from custom_components.domolux_roles.view_models import (
    DomoluxCardConfig,
    DomoluxCardType,
    DomoluxEntityBinding,
    DomoluxView,
)
from custom_components.domolux_roles.view_store import DomoluxViewStore

CHILD_ID = "22222222-2222-4222-8222-222222222222"
FATHER_ID = "11111111-1111-4111-8111-111111111111"
VIEW_ID = "33333333-3333-4333-8333-333333333333"
CARD_A = "44444444-4444-4444-8444-444444444444"
CARD_B = "55555555-5555-4555-8555-555555555555"


def _card(card_id: str, entity_id: str) -> DomoluxCardConfig:
    return DomoluxCardConfig(
        card_id=card_id,
        card_type=DomoluxCardType.ENTITIES.value,
        title="Entities",
        entities=[
            DomoluxEntityBinding(
                entity_id=entity_id, required_access=ACCESS_LEVEL_READ
            )
        ],
    )


def _setup():
    hass = MagicMock()
    hass.auth.async_get_user = AsyncMock(
        side_effect=lambda uid: MagicMock(id=uid, is_admin=False, is_owner=False)
        if uid == CHILD_ID
        else None
    )
    hass.data = {DOMAIN: {}}
    role_store = DomoluxRoleStore(hass)
    role_store.set_user_permissions(
        UserPermissionSet(
            user_id=CHILD_ID,
            default_access_level=ACCESS_LEVEL_NONE,
            view_rules={
                "living-room": ViewPermissionRule(
                    view_path="living-room", effect=EFFECT_ALLOW
                )
            },
        )
    )
    view_store = DomoluxViewStore(hass)
    hass.data[DOMAIN]["entry"] = {
        "store": role_store,
        "view_store": view_store,
    }
    evaluator = DomoluxPermissionEvaluator(hass, role_store)
    evaluator._get_entity_device_and_area = lambda entity_id: (None, None)  # type: ignore[method-assign]
    return role_store, view_store, evaluator


@pytest.mark.asyncio
async def test_view_entity_map_cache_invalidates_after_view_mutation():
    _, view_store, evaluator = _setup()
    initial = DomoluxView(
        view_id=VIEW_ID,
        view_path="living-room",
        title="Living Room",
        created_by=FATHER_ID,
        cards=[_card(CARD_A, "light.a")],
    )
    view_store.add_view(initial)
    revision_before = view_store.revision

    res_before = await evaluator.evaluate_entity_access(
        CHILD_ID, "light.b", required_level=ACCESS_LEVEL_READ
    )
    assert res_before.granted is False

    updated = DomoluxView(
        view_id=VIEW_ID,
        view_path="living-room",
        title="Living Room",
        created_by=FATHER_ID,
        cards=[_card(CARD_A, "light.a"), _card(CARD_B, "light.b")],
    )
    view_store.add_view(updated)
    assert view_store.revision > revision_before

    res_after = await evaluator.evaluate_entity_access(
        CHILD_ID, "light.b", required_level=ACCESS_LEVEL_READ
    )
    assert res_after.granted is True
    assert res_after.matching_rule_type == "view_inherited"


@pytest.mark.asyncio
async def test_batch_evaluation_matches_individual_results():
    role_store, view_store, evaluator = _setup()
    view_store.add_view(
        DomoluxView(
            view_id=VIEW_ID,
            view_path="living-room",
            title="Living Room",
            created_by=FATHER_ID,
            cards=[
                _card(CARD_A, "light.a"),
                _card(CARD_B, "light.b"),
            ],
        )
    )
    role_store.set_user_permissions(
        UserPermissionSet(
            user_id=CHILD_ID,
            default_access_level=ACCESS_LEVEL_NONE,
            view_rules={
                "living-room": ViewPermissionRule(
                    view_path="living-room", effect=EFFECT_ALLOW
                )
            },
        )
    )

    requirements = [
        ("light.a", ACCESS_LEVEL_READ),
        ("light.b", ACCESS_LEVEL_CONTROL),
        ("light.unknown", ACCESS_LEVEL_READ),
    ]
    batch = await evaluator.evaluate_entities_access(CHILD_ID, requirements)
    individual = [
        await evaluator.evaluate_entity_access(CHILD_ID, entity_id, required_level=level)
        for entity_id, level in requirements
    ]

    assert [(r.granted, r.access_level, r.matching_rule_type) for r in batch] == [
        (r.granted, r.access_level, r.matching_rule_type) for r in individual
    ]
    assert batch[0].granted is True
    assert batch[1].granted is True
    assert batch[2].granted is False
