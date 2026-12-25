"""A periodic refresh must never replace a newer REALTIME update (#120)."""

import asyncio
import json
import logging

import pytest

from custom_components.ksenia_lares import websocketmanager
from custom_components.ksenia_lares.websocketmanager import (
    ConnectionState,
    WebSocketManager,
)
from custom_components.ksenia_lares.wscall import OPTIONAL_READ_TYPES


def _partition(arm):
    return {"STATUS_PARTITIONS": [{"ID": "1", "ARM": arm}]}


class FakePanel:
    """Panel that arms itself right after answering one of the READ requests."""

    def __init__(self, arm_after: str):
        self.arm_after = arm_after
        self.arm = "D"
        self.inbox: asyncio.Queue[str] = asyncio.Queue()

    def _push(self, cmd, msg_id, payload):
        self.inbox.put_nowait(json.dumps({"CMD": cmd, "ID": msg_id, "PAYLOAD": payload}))

    async def send(self, raw):
        request = json.loads(raw)
        types = request["PAYLOAD"]["TYPES"]
        if "STATUS_PARTITIONS" in types:
            kind, payload = "status", _partition(self.arm)
        elif types == OPTIONAL_READ_TYPES:
            kind, payload = "optional", {}
        else:
            kind, payload = "config", {}
        self._push("READ_RES", request["ID"], payload)
        if kind == self.arm_after:
            self.arm = "IA"
            self._push("REALTIME", "1", {"HomeAssistant": _partition("IA")})

    async def recv(self):
        return await self.inbox.get()


@pytest.mark.parametrize("arm_after", ["config", "status", "optional"])
async def test_refresh_keeps_the_newest_state(monkeypatch, arm_after):
    monkeypatch.setattr(websocketmanager, "RECV_TIMEOUT", 0.01)
    manager = WebSocketManager("192.168.1.50", "123456", 443, logging.getLogger("test"))
    manager._ws = FakePanel(arm_after)
    manager._is_ws_closed = lambda: False
    manager._connection_state = ConnectionState.CONNECTED
    manager._running = True
    seen = []

    async def on_partitions(data):
        seen.append(data[0]["ARM"])

    manager.register_listener("partitions", on_partitions)
    listener = asyncio.create_task(manager.listener())
    try:
        await manager._refresh_all_state()
        while not manager._ws.inbox.empty():
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.02)
    finally:
        manager._running = False
        listener.cancel()

    assert seen[-1] == "IA", seen
    assert manager._readData["STATUS_PARTITIONS"][0]["ARM"] == "IA"
    # Once armed, the entity never goes back
    assert "D" not in seen[seen.index("IA") :]
