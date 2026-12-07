import json
from contextlib import suppress
from dataclasses import asdict
from datetime import datetime

from maestro._config import get_config
from maestro.exceptions import AttributeDoesNotExistError, EntityDoesNotExistError
from maestro.integrations._home_assistant.client import HomeAssistantClient
from maestro.integrations._home_assistant.types import (
    AttributeId,
    EntityData,
    EntityId,
    EntityNames,
    StateId,
)
from maestro.integrations._redis import CachedValue, CachedValueT, CachePrefix, RedisClient
from maestro.registry._registry_manager import RegistryManager
from maestro.utils._dates import IntervalSeconds, local_now, resolve_timestamp
from maestro.utils._internal import test_mode_active
from maestro.utils._logging import log


class StateManager:
    """
    Middleware that sits between Home Assistant and the main logic engine.
    Orchestrates entity data handoffs to & from HASS and the cache layer.
    """

    hass_client: HomeAssistantClient
    redis_client: RedisClient

    def __init__(
        self,
        hass_client: HomeAssistantClient | None = None,
        redis_client: RedisClient | None = None,
    ) -> None:
        self.hass_client = hass_client or HomeAssistantClient()
        self.redis_client = redis_client or RedisClient()

        if test_mode_active():
            self._initialize_as_mock()

    def _initialize_as_mock(self) -> None:
        """Override clients with existing mock clients if they exist"""
        from maestro.testing._context import get_test_state_manager
        from maestro.testing._mocks import MockHomeAssistantClient, MockRedisClient

        hass_client_mocked = isinstance(self.hass_client, MockHomeAssistantClient)
        redis_client_mocked = isinstance(self.redis_client, MockRedisClient)
        if hass_client_mocked and redis_client_mocked:
            return

        test_state_manager = get_test_state_manager()
        self.hass_client = test_state_manager.hass_client
        self.redis_client = test_state_manager.redis_client

    def get_entity_state(self, entity_id: EntityId) -> str:
        """Retrieve an entity's cached state or fetch from HASS on cache miss"""
        state = self.get_cached_state(entity_id)

        if state is None:
            entity_data = self.fetch_hass_entity(entity_id)
            state = entity_data.state

        if not isinstance(state, str):
            raise TypeError(f"Cached state for {entity_id} is {type(state).__name__}, not string")

        return state

    def get_attribute_state(
        self,
        attribute_id: AttributeId,
        expected_type: type[CachedValueT],
    ) -> CachedValueT:
        """Retrieve an attribute's cached state or fetch from HASS on cache miss"""
        attribute_state = self.get_cached_state(attribute_id)

        if attribute_state is None:
            entity_data = self.fetch_hass_entity(entity_id=attribute_id.entity_id)
            attribute_state = entity_data.attributes.get(attribute_id.attribute)

        if attribute_state is None:
            raise AttributeDoesNotExistError(f"Attribute {attribute_id} not found")

        if not isinstance(attribute_state, expected_type):
            raise TypeError(
                f"Type mismatch for attribute {attribute_id}. "
                f"Expected {expected_type.__name__} but got {type(attribute_state).__name__}"
            )

        return attribute_state

    @staticmethod
    def names_cache_key(entity_id: EntityId) -> str:
        return RedisClient.build_key(CachePrefix.NAMES, entity_id.domain, entity_id.entity)

    def get_entity_names(self, entity_id: EntityId) -> EntityNames:
        """Retrieve an entity's cached names or resolve them via HASS on cache miss"""
        cache_key = self.names_cache_key(entity_id)

        if (cached := self.redis_client.get(key=cache_key)) is not None:
            return EntityNames(**json.loads(cached))

        names = self.hass_client.get_entity_names(entity_id)
        self.redis_client.set(
            key=cache_key,
            value=json.dumps(asdict(names)),
            ttl_seconds=IntervalSeconds.ONE_DAY,
        )

        return names

    def delete_all_cached_entity_names(self) -> int:
        """Remove every cached entity name. Returns the count of keys deleted."""
        pattern = RedisClient.build_key(CachePrefix.NAMES, "*")
        keys = self.redis_client.get_keys(pattern=pattern)
        if not keys:
            return 0

        return self.redis_client.delete(*keys)

    def get_cached_state(self, id: StateId) -> CachedValueT | None:
        """Retrieve an entity's state or attribute value from Redis"""
        encoded_value = self.redis_client.get(key=id.cache_key)
        if encoded_value is None:
            return None

        data = json.loads(encoded_value)
        cached_state = CachedValue(value=data["value"], type=data["type"])

        return self.redis_client.decode_cached_state(cached_state)

    def set_cached_state(self, id: StateId, value: CachedValueT) -> CachedValueT | None:
        """Caches an entity's type-encoded state or attribute value. Returns the previous value"""
        if id.is_entity and not isinstance(value, str):
            raise TypeError("State value must be a string")

        if id.is_attribute and isinstance(value, str):
            with suppress(ValueError):
                value = resolve_timestamp(value)

        encoded_value = self.redis_client.encode_cached_state(value)
        old_encoded_value = self.redis_client.set(
            key=id.cache_key,
            value=encoded_value,
            ttl_seconds=IntervalSeconds.ONE_WEEK,
        )

        if old_encoded_value is None:
            return None

        old_data = json.loads(old_encoded_value)
        old_cached_state = CachedValue(value=old_data["value"], type=old_data["type"])

        return self.redis_client.decode_cached_state(old_cached_state)

    def patch_hass_entity(
        self,
        entity_id: EntityId,
        state: str | None = None,
        attributes: dict[str, CachedValueT] | None = None,
    ) -> EntityData:
        """Fetch a Home Assistant entity and update any provided state/attribute params"""
        attributes = attributes or {}
        data_updated = False

        with self.redis_client.lock(key=entity_id, timeout_seconds=60):
            entity_data = self.fetch_hass_entity(entity_id)

            if state is not None and state != entity_data.state:
                entity_data.state = state
                data_updated = True

            for attribute, value in attributes.items():
                if value != entity_data.attributes.get(attribute):
                    entity_data.attributes[attribute] = value
                    data_updated = True

            if data_updated:
                entity_data, _ = self.hass_client.set_entity(
                    entity_id=entity_id,
                    state=entity_data.state,
                    attributes=entity_data.attributes,
                )
            self.cache_entity(entity_data)

        return entity_data

    def post_hass_entity(
        self,
        entity_id: EntityId,
        state: str,
        attributes: dict[str, CachedValueT],
    ) -> EntityData:
        """Directly write a Home Assistant entity, replacing it with the provided params"""
        with self.redis_client.lock(key=entity_id, timeout_seconds=40):
            entity_data, _ = self.hass_client.set_entity(
                entity_id=entity_id,
                state=state,
                attributes=attributes,
            )
            self.cache_entity(entity_data)

        return entity_data

    def initialize_hass_entity(
        self,
        entity_id: EntityId,
        state: str,
        attributes: dict[str, CachedValueT],
        restore_cached: bool = False,
    ) -> tuple[EntityData, bool]:
        """
        Create and cache a home assistant entity only if it doesn't already exist.
        Returns the EntityData and a `created` boolean.

        Optionally restore the entity from cache if it exists. Useful for custom
        entities that aren't persisted across Home Assistant restarts. Restoring from
        cache will prioritize cached data over any values passed as arguments.
        """
        with suppress(EntityDoesNotExistError):
            # If entity already exists in hass, don't do anything
            entity_data = self.fetch_hass_entity(entity_id)
            log.info("Entity already exists. Skipping initialization", entity_id=entity_id)
            return entity_data, False

        if restore_cached and (cached_entity := self.fetch_cached_entity(entity_id)):
            log.info(
                "Restoring initialized entity from cache",
                entity_id=entity_id,
                cached_state=cached_entity.state,
                cached_attributes=cached_entity.attributes,
            )
            state = cached_entity.state
            for cached_attribute, value in cached_entity.attributes.items():
                attributes[cached_attribute] = value

        entity_data = self.post_hass_entity(entity_id, state, attributes)

        return entity_data, True

    def get_all_entity_keys(self, entity_id: EntityId) -> list[str]:
        """Returns a list of all cached state and attribute keys for a given entity ID"""
        attribute_pattern = self.redis_client.build_key(
            CachePrefix.STATE,
            entity_id.domain,
            entity_id.entity,
            "*",
        )

        keys = [entity_id.cache_key]
        keys.extend(self.redis_client.get_keys(pattern=attribute_pattern))

        return keys

    def cache_entity(self, entity_data: EntityData) -> None:
        """Overwrite an entity's state and attributes, removing any stale attributes"""

        keys_to_delete = set(self.get_all_entity_keys(entity_data.entity_id))
        keys_to_delete.remove(entity_data.entity_id.cache_key)

        self.set_cached_state(id=entity_data.entity_id, value=entity_data.state)

        for attribute, value in entity_data.attributes.items():
            if value is None:
                log.debug(
                    "Cache skipped for attribute with value of None",
                    entity_id=entity_data.entity_id,
                    attribute=attribute,
                )
                continue

            try:
                attribute_id = AttributeId(f"{entity_data.entity_id}.{attribute}")
            except ValueError:
                log.info(
                    "Attribute name failed validation while caching entity. Skipping attribute.",
                    entity_id=entity_data.entity_id,
                    attribute_name=attribute,
                )
                continue

            self.set_cached_state(id=attribute_id, value=value)
            keys_to_delete.discard(attribute_id.cache_key)

        if keys_to_delete:
            self.redis_client.delete(*keys_to_delete)

        if get_config().autopopulate_registry and not test_mode_active():
            RegistryManager.upsert_entity(entity_data)

    def fetch_cached_entity(self, entity_id: EntityId) -> EntityData | None:
        attributes = {}
        if (state := self.get_cached_state(entity_id)) is None:
            return None
        if not isinstance(state, str):
            raise TypeError

        for key in self.get_all_entity_keys(entity_id):
            if key == entity_id.cache_key:
                continue

            attribute_name = key.removeprefix(f"{entity_id.cache_key}:")
            attribute_id = AttributeId(f"{entity_id}.{attribute_name}")
            attributes[attribute_id.attribute] = self.get_cached_state(attribute_id)

        return EntityData(entity_id=entity_id, state=state, attributes=attributes)

    def delete_cached_entities(self, *entity_ids: EntityId) -> int:
        """
        Remove entities' states, attributes, names, and registration markers from the cache.
        Returns the count of keys deleted.
        """
        keys_to_delete: list[str] = []
        for entity_id in entity_ids:
            keys_to_delete.append(RedisClient.build_key(CachePrefix.REGISTERED, entity_id))
            keys_to_delete.append(self.names_cache_key(entity_id))
            keys_to_delete.extend(self.get_all_entity_keys(entity_id))
        if not keys_to_delete:
            return 0

        return self.redis_client.delete(*keys_to_delete)

    def fetch_hass_entity(
        self,
        entity_id: EntityId,
        force_registry_update: bool = False,
    ) -> EntityData:
        """Fetch and cache up-to-date data for a Home Assistant entity"""
        entity_data = self.hass_client.get_entity(entity_id)

        if force_registry_update:
            cache_key = RedisClient.build_key(CachePrefix.REGISTERED, entity_id)
            self.redis_client.delete(cache_key)

        self.cache_entity(entity_data)

        return entity_data

    def fetch_all_hass_entities(self, force_registry_update: bool = False) -> int:
        """Fetch and cache all hass entities, respecting the domain ignore list."""
        start_time = local_now()
        all_entities = self.hass_client.get_all_entities()
        cached_count = 0

        if force_registry_update:
            registered_pattern = f"{RedisClient.build_key(CachePrefix.REGISTERED)}*"
            keys_to_delete = self.redis_client.get_keys(pattern=registered_pattern)
            self.redis_client.delete(*keys_to_delete)

        for entity_data in all_entities:
            self.cache_entity(entity_data)
            cached_count += 1

        log.info(
            "Fetched and cached all Home Assistant entities",
            duration_seconds=(local_now() - start_time).total_seconds(),
            entity_count=cached_count,
        )

        return cached_count

    def sync_hass_entities(self) -> int:
        """
        Cache every hass entity that is uncached or was updated more recently than its
        cached copy, respecting the domain ignore list. Returns the count of entities cached.
        """
        start_time = local_now()
        all_entities = self.hass_client.get_all_entities()
        updated_count = 0

        for entity_data in all_entities:
            if self._cached_entity_is_current(entity_data):
                continue
            self.cache_entity(entity_data)
            updated_count += 1

        log.info(
            "State sync completed",
            entity_count=len(all_entities),
            updated_count=updated_count,
            duration_seconds=(local_now() - start_time).total_seconds(),
        )

        return updated_count

    def _cached_entity_is_current(self, entity_data: EntityData) -> bool:
        """
        Whether an entity's cached copy is at least as recent as the provided data.
        A cached copy newer than the data was written after the data was fetched.
        """
        last_updated = entity_data.attributes.get("last_updated")
        cached_last_updated = self.get_cached_state(
            AttributeId(f"{entity_data.entity_id}.last_updated")
        )
        if not isinstance(last_updated, datetime) or not isinstance(cached_last_updated, datetime):
            return False

        return cached_last_updated >= last_updated
