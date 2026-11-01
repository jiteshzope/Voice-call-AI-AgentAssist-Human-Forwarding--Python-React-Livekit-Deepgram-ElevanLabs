"""Process-local WebSocket registry. Holds live socket objects, which can never be shared through Redis."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


@dataclass
class Connection:
    connection_id: str
    websocket: WebSocket
    user_id: str
    role: str
    business_ids: set[str] = field(default_factory=set)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send(self, payload: dict[str, Any]) -> bool:
        try:
            async with self.send_lock:  # the receive loop and the pub/sub forwarder both write to this socket
                await self.websocket.send_json(payload)
            return True
        except Exception:
            logger.debug("Send to connection %s failed", self.connection_id, exc_info=True)
            return False


class ConnectionRegistry:
    def __init__(self) -> None:
        self._connections: dict[str, Connection] = {}

    def add(self, connection: Connection) -> None:
        self._connections[connection.connection_id] = connection

    def remove(self, connection_id: str) -> Connection | None:
        return self._connections.pop(connection_id, None)

    def get(self, connection_id: str) -> Connection | None:
        return self._connections.get(connection_id)

    def for_business(self, business_id: str) -> list[Connection]:
        return [c for c in self._connections.values() if business_id in c.business_ids]

    def for_user(self, user_id: str) -> list[Connection]:
        return [c for c in self._connections.values() if c.user_id == user_id]

    def __len__(self) -> int:
        return len(self._connections)
