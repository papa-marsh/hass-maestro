"""
Tests for WebSocketManager connection handling.
Verifies the state sync runs after subscribing to events and before processing them.
"""

import asyncio
from collections.abc import Callable
from typing import Any, override

from maestro.integrations._home_assistant.types import EntityId
from maestro.integrations._home_assistant.websocket_client import WebSocketClient
from maestro.integrations._home_assistant.websocket_manager import WebSocketManager
from maestro.testing._maestro_test import MaestroTest


def test_state_sync_runs_between_subscribing_and_listening(mt: MaestroTest) -> None:
    """Test that a new connection syncs states once subscribed, before processing any events"""
    entity_id = EntityId("sensor.test_sensor")
    mt.state_manager.hass_client.set_entity(entity_id, "25", {})
    manager = WebSocketManager()
    synced_at_stage: dict[str, bool] = {}

    def synced() -> bool:
        return mt.state_manager.get_cached_state(entity_id) is not None

    class StubWebSocketClient(WebSocketClient):
        @override
        async def connect(self) -> None:
            pass

        @override
        async def subscribe_to_events(self) -> None:
            synced_at_stage["subscribe"] = synced()

        @override
        async def listen_for_events(
            self,
            callback: Callable[[dict[str, Any]], None],
        ) -> None:
            synced_at_stage["listen"] = synced()
            manager.stop()

        @override
        async def close(self) -> None:
            pass

    manager.client = StubWebSocketClient()

    asyncio.run(manager._maintain_connection())

    assert synced_at_stage == {"subscribe": False, "listen": True}
