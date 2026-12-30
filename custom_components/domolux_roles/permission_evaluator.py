"""Permission evaluator adapter for Domolux Roles.

Thin I/O adapter around the pure resolver in ``resolver.py``. Public names
(``DomoluxPermissionEvaluator``, ``EvaluationResult``, ``ViewEvaluationResult``)
are preserved for backwards compatibility.
"""

import inspect
import logging
from dataclasses import dataclass
from typing import Any, Optional

from .const import (
    ACCESS_LEVEL_CONTROL,
    ACCESS_LEVEL_NONE,
    ACCESS_LEVEL_READ,
)
from .dependency_discovery import extract_entities_from_card
from .models import UserPermissionSet
from .resolver import (
    EvaluationResult,
    ViewEvaluationResult,
    resolve_entity_access,
    resolve_view_access,
)
from .store import DomoluxRoleStore

_LOGGER = logging.getLogger(__name__)

# Re-export for compatibility
__all__ = ["DomoluxPermissionEvaluator", "EvaluationResult", "ViewEvaluationResult"]


@dataclass(frozen=True)
class EntityEvaluationContext:
    """Per-request snapshot reused across many entity decisions."""

    user_id: str
    is_father: bool
    is_admin: bool
    grants: UserPermissionSet
    view_entity_map: dict[str, set[str]]


class DomoluxPermissionEvaluator:
    """Evaluates Domolux entity and view permissions (I/O adapter)."""

    def __init__(self, hass: Any, store: DomoluxRoleStore) -> None:
        self.hass = hass
        self.store = store
        self._view_entity_map_cache: Optional[dict[str, set[str]]] = None
        self._view_entity_map_cache_key: Optional[tuple] = None

    def _is_father(self, user_id: str) -> bool:
        father = self.store.get_father()
        return father is not None and father.user_id == user_id

    async def _is_admin_or_owner(self, user_id: str) -> bool:
        if not hasattr(self.hass, "auth") or self.hass.auth is None:
            return False
        try:
            res = self.hass.auth.async_get_user(user_id)
            if inspect.isawaitable(res):
                user = await res
            else:
                user = res
        except Exception:
            return False
        if user is None:
            return False
        is_admin = getattr(user, "is_admin", False)
        is_owner = getattr(user, "is_owner", False)
        return bool((is_admin is True) or (is_owner is True))

    def _get_entity_device_and_area(self, entity_id: str):
        device_id = None
        area_id = None
        try:
            from homeassistant.helpers import area_registry as ar
            from homeassistant.helpers import device_registry as dr
            from homeassistant.helpers import entity_registry as er

            ent_reg = er.async_get(self.hass)
            entity_entry = ent_reg.async_get(entity_id)
            if entity_entry:
                area_id = entity_entry.area_id
                device_id = entity_entry.device_id
                if device_id and not area_id:
                    dev_reg = dr.async_get(self.hass)
                    device_entry = dev_reg.async_get(device_id)
                    if device_entry:
                        area_id = device_entry.area_id
        except Exception as err:
            _LOGGER.debug("Error resolving HA registries for entity %s: %s", entity_id, err)
        return device_id, area_id

    def invalidate_view_entity_map_cache(self) -> None:
        """Drop the derived entity->view map cache."""
        self._view_entity_map_cache = None
        self._view_entity_map_cache_key = None

    def _get_view_entity_map(self) -> dict[str, set[str]]:
        """Return view_path -> set of referenced entity IDs mapping.

        Building this map requires serializing every card/binding of every
        view. Callers may evaluate dozens of bindings for a single WebSocket
        request, so the result is cached until the view store revision or the
        cached dashboard mapping changes.
        """
        domain_data = getattr(self.hass, "data", {}).get("domolux_roles", {})
        if not isinstance(domain_data, dict):
            return {}

        view_store = None
        if "view_store" in domain_data:
            view_store = domain_data["view_store"]
        else:
            for val in domain_data.values():
                if isinstance(val, dict) and "view_store" in val:
                    view_store = val["view_store"]
                    break

        cached_dashboard = domain_data.get("dashboard_view_entities")
        dashboard_signature = None
        if isinstance(cached_dashboard, dict):
            dashboard_signature = (
                id(cached_dashboard),
                tuple(
                    sorted(
                        (
                            str(path),
                            id(ents),
                            len(ents) if hasattr(ents, "__len__") else -1,
                        )
                        for path, ents in cached_dashboard.items()
                    )
                ),
            )

        store_revision = getattr(view_store, "revision", None) if view_store is not None else None
        can_cache = view_store is None or isinstance(store_revision, int)
        cache_key = (
            id(view_store),
            store_revision,
            dashboard_signature,
        )
        if (
            can_cache
            and self._view_entity_map_cache is not None
            and self._view_entity_map_cache_key == cache_key
        ):
            return self._view_entity_map_cache

        mapping: dict[str, set[str]] = {}
        try:
            # 1. From DomoluxViewStore if loaded
            if view_store is not None:
                for v in view_store.list_views():
                    entities = set()
                    for card in getattr(v, "cards", []):
                        card_dict = card.to_dict() if hasattr(card, "to_dict") else (card if isinstance(card, dict) else {})
                        entities.update(extract_entities_from_card(card_dict))
                        for b in getattr(card, "entities", []):
                            if hasattr(b, "entity_id") and b.entity_id:
                                entities.add(b.entity_id.strip().lower())
                    if entities:
                        mapping[v.view_path.strip().lower()] = entities

            # 2. From cached dashboard view entities
            if isinstance(cached_dashboard, dict):
                for path, ents in cached_dashboard.items():
                    norm_p = str(path).strip().lower()
                    if norm_p not in mapping:
                        mapping[norm_p] = set(ents)
                    else:
                        mapping[norm_p].update(ents)
        except Exception as err:
            _LOGGER.debug("Error loading view entities for evaluator: %s", err)
            return mapping

        if can_cache:
            self._view_entity_map_cache = mapping
            self._view_entity_map_cache_key = cache_key
        return mapping

    async def build_entity_evaluation_context(
        self, user_id: str
    ) -> EntityEvaluationContext:
        """Collect per-user I/O once for a batch of entity decisions."""
        return EntityEvaluationContext(
            user_id=user_id,
            is_father=self._is_father(user_id),
            is_admin=await self._is_admin_or_owner(user_id),
            grants=self.store.get_user_permissions(user_id),
            view_entity_map=self._get_view_entity_map(),
        )

    def evaluate_entity_access_with_context(
        self,
        context: EntityEvaluationContext,
        entity_id: str,
        required_level: str = ACCESS_LEVEL_READ,
    ) -> EvaluationResult:
        """Evaluate one entity using a pre-built request snapshot."""
        device_id, area_id = self._get_entity_device_and_area(entity_id)
        registry_snapshot = {entity_id: (device_id, area_id)}
        return resolve_entity_access(
            context.grants,
            registry_snapshot,
            context.user_id,
            entity_id,
            required_level,
            is_father=context.is_father,
            is_admin=context.is_admin,
            view_entity_map=context.view_entity_map,
        )

    async def evaluate_entities_access(
        self,
        user_id: str,
        requirements: list[tuple[str, str]],
    ) -> list[EvaluationResult]:
        """Evaluate many (entity_id, required_level) pairs with one snapshot."""
        context = await self.build_entity_evaluation_context(user_id)
        return [
            self.evaluate_entity_access_with_context(context, entity_id, required_level)
            for entity_id, required_level in requirements
        ]

    async def evaluate_entity_access(self, user_id, entity_id, required_level=ACCESS_LEVEL_READ):
        context = await self.build_entity_evaluation_context(user_id)
        return self.evaluate_entity_access_with_context(
            context, entity_id, required_level
        )

    async def evaluate_view_access(self, user_id, view_path):
        is_father = self._is_father(user_id)
        is_admin = await self._is_admin_or_owner(user_id)
        grants = self.store.get_user_permissions(user_id)
        return resolve_view_access(
            grants,
            user_id,
            view_path,
            is_father=is_father,
            is_admin=is_admin,
        )
