import asyncio
from collections import defaultdict

from fastapi import WebSocket


class PresenceHub:
    """Per-process connection fanout. Persisted messages remain the source of truth."""

    def __init__(self):
        self._sockets: dict[int, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, user_id: int, socket: WebSocket) -> bool:
        async with self._lock:
            first = not self._sockets[user_id]
            self._sockets[user_id].add(socket)
            return first

    async def disconnect(self, user_id: int, socket: WebSocket) -> bool:
        async with self._lock:
            sockets = self._sockets.get(user_id)
            if sockets is None:
                return False
            sockets.discard(socket)
            if sockets:
                return False
            self._sockets.pop(user_id, None)
            return True

    async def online(self, user_id: int) -> bool:
        async with self._lock:
            return bool(self._sockets.get(user_id))

    async def send_user(self, user_id: int, event: dict) -> bool:
        async with self._lock:
            sockets = tuple(self._sockets.get(user_id, ()))
        delivered = False
        stale = []
        for socket in sockets:
            try:
                await socket.send_json(event)
                delivered = True
            except Exception:
                stale.append(socket)
        for socket in stale:
            await self.disconnect(user_id, socket)
        return delivered

    async def broadcast(self, user_ids: list[int], event: dict, *, exclude: int | None = None) -> list[int]:
        delivered = []
        for user_id in set(user_ids):
            if user_id != exclude and await self.send_user(user_id, event):
                delivered.append(user_id)
        return delivered


presence_hub = PresenceHub()
