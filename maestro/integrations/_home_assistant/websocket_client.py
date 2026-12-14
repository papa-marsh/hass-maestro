import json
from collections.abc import Callable
from typing import Any

from aiohttp import ClientSession, ClientWebSocketResponse, ClientWSTimeout, WSMsgType

from maestro._config import get_config
from maestro.exceptions import WebSocketConnectionError
from maestro.utils._logging import log


class WebSocketClient:
    """
    Async WebSocket client for Home Assistant API.
    Handles authentication and event subscription.
    """

    def __init__(self) -> None:
        hass_url = get_config().hass_url
        self.ws_url = (
            hass_url.replace("http://", "ws://").replace("https://", "wss://") + "/api/websocket"
        )
        self.session: ClientSession | None = None
        self.websocket: ClientWebSocketResponse | None = None
        self.message_id = 0
        self.authenticated = False
        self.subscription_id: int | None = None

    async def connect(self) -> None:
        """Establish WebSocket connection to Home Assistant"""
        self.session = self.session or ClientSession()

        log.info("Connecting to Home Assistant WebSocket", url=self.ws_url)

        try:
            self.websocket = await self.session.ws_connect(
                url=self.ws_url,
                timeout=ClientWSTimeout(ws_close=10),  # ty: ignore[unknown-argument]
                heartbeat=10,
            )
        except Exception as e:
            raise WebSocketConnectionError(f"WebSocket connection failed: {e}") from e

        msg = await self._receive_message()
        if msg.get("type") != "auth_required":
            raise WebSocketConnectionError(f"Expected auth_required, got {msg.get('type')}")
        log.debug("Received auth_required message")

        await self._send_message({"type": "auth", "access_token": get_config().hass_token})

        auth_response = await self._receive_message()
        if auth_response.get("type") == "auth_ok":
            self.authenticated = True
            log.info("WebSocket authenticated successfully")
        elif auth_response.get("type") == "auth_invalid":
            raise WebSocketConnectionError(f"Authentication failed: {auth_response.get('message')}")
        else:
            raise WebSocketConnectionError(f"Unexpected auth response: {auth_response.get('type')}")

    async def subscribe_to_events(self) -> None:
        """
        Subscribe to all Home Assistant events.
        Events arriving before `listen_for_events` is called are buffered, not dropped.
        """
        if not self.authenticated:
            raise WebSocketConnectionError("Must authenticate before subscribing")

        subscription_id = self._next_id()
        await self._send_message({"id": subscription_id, "type": "subscribe_events"})

        result = await self._receive_message()
        if result.get("id") != subscription_id or not result.get("success"):
            raise WebSocketConnectionError(f"Subscription failed: {result}")

        self.subscription_id = subscription_id
        log.info("Subscribed to all Home Assistant events", subscription_id=subscription_id)

    async def listen_for_events(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Call the callback function for each subscribed event until the connection ends"""
        if self.websocket is None:
            raise WebSocketConnectionError("WebSocket not connected")
        if self.subscription_id is None:
            raise WebSocketConnectionError("Must subscribe before listening")

        async for msg in self.websocket:
            if msg.type == WSMsgType.TEXT:
                data = json.loads(msg.data)

                if data.get("id") == self.subscription_id and data.get("type") == "event":
                    event = data.get("event", {})
                    callback(event)

            elif msg.type == WSMsgType.CLOSED:
                log.warning("WebSocket connection closed by server")
                break
            elif msg.type == WSMsgType.ERROR:
                log.error("WebSocket error", error=self.websocket.exception())
                break

    async def close(self) -> None:
        """Close WebSocket connection"""
        if self.websocket:
            await self.websocket.close()
            self.websocket = None

        if self.session:
            await self.session.close()
            self.session = None

        self.authenticated = False
        self.subscription_id = None
        log.info("WebSocket connection closed")

    async def _send_message(self, message: dict[str, Any]) -> None:
        """Send a message to Home Assistant"""
        if self.websocket is None:
            raise WebSocketConnectionError("WebSocket not connected")

        await self.websocket.send_json(message)
        log.debug("Sent WebSocket message", message_type=message.get("type"))

    async def _receive_message(self) -> dict[str, Any]:
        """Receive a message from Home Assistant"""
        if self.websocket is None:
            raise WebSocketConnectionError("WebSocket not connected")

        msg = await self.websocket.receive()

        if msg.type == WSMsgType.TEXT:
            if not isinstance(msg.data, str):
                raise TypeError
            data = json.loads(msg.data)
            if not isinstance(data, dict):
                raise TypeError
            return data
        elif msg.type == WSMsgType.CLOSED:
            raise WebSocketConnectionError("WebSocket closed during receive")
        elif msg.type == WSMsgType.ERROR:
            raise WebSocketConnectionError(f"WebSocket error: {self.websocket.exception()}")
        else:
            raise WebSocketConnectionError(f"Unexpected message type: {msg.type}")

    def _next_id(self) -> int:
        """Generate next message ID"""
        self.message_id += 1
        return self.message_id
