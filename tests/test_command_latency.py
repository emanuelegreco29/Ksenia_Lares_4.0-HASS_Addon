"""Sending must not wait for the listener, which spends its time inside recv()."""

import asyncio
import contextlib
import json
import logging
import time

from custom_components.ksenia_lares import websocketmanager
from custom_components.ksenia_lares.websocketmanager import (
    ConnectionState,
    WebSocketManager,
)


class QuietPanel:
    """Panel that only speaks when asked, refusing concurrent recv() as websockets does."""

    def __init__(self):
        self.inbox: asyncio.Queue[str] = asyncio.Queue()
        self.receiving = False
        self.version_delay = 0.0
        self.command_delay = 0.0

    async def send(self, raw):
        request = json.loads(raw)
        reply = {
            "CMD_USR": "CMD_USR_RES",
            "SYSTEM_VERSION": "SYSTEM_VERSION_RES",
        }[request["CMD"]]
        payload = {"RESULT": "OK", "MODEL": "lares 4.0"}
        answer = json.dumps({"CMD": reply, "ID": request["ID"], "PAYLOAD": payload})
        delay = self.version_delay if reply == "SYSTEM_VERSION_RES" else self.command_delay
        asyncio.get_running_loop().call_later(delay, self.inbox.put_nowait, answer)

    async def close(self):
        pass

    async def recv(self):
        if self.receiving:
            raise RuntimeError("concurrent recv")
        self.receiving = True
        try:
            return await self.inbox.get()
        finally:
            self.receiving = False


async def _running_manager():
    manager = WebSocketManager("192.168.1.50", "123456", 443, logging.getLogger("test"))
    manager._ws = QuietPanel()
    manager._is_ws_closed = lambda: False
    manager._connection_state = ConnectionState.CONNECTED
    manager._running = True
    manager._loginId = 1
    manager._realtime_registered = True
    manager._readData = {}
    tasks = [
        asyncio.create_task(manager.listener()),
        asyncio.create_task(manager.process_command_queue()),
    ]
    # Let the listener reach recv()
    await asyncio.sleep(0.05)
    return manager, tasks


async def _stop(manager, tasks):
    manager._running = False
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def test_command_is_sent_while_the_listener_is_waiting():
    manager, tasks = await _running_manager()
    try:
        start = time.perf_counter()
        assert await manager.turnOnOutput(1, "123456") is True
        assert time.perf_counter() - start < 0.5
    finally:
        await _stop(manager, tasks)


async def test_system_version_never_receives_concurrently_with_the_listener():
    manager, tasks = await _running_manager()
    try:
        info = await manager.getSystemVersion()
        assert info["MODEL"] == "lares 4.0"
    finally:
        await _stop(manager, tasks)


async def test_command_sent_during_the_system_version_request_is_not_lost(monkeypatch):
    # getSystemVersion reads the socket itself and discards anything else
    monkeypatch.setattr(websocketmanager, "RECV_TIMEOUT", 0.05)
    manager, tasks = await _running_manager()
    manager._ws.version_delay = 0.3
    try:
        version = asyncio.create_task(manager.getSystemVersion())
        await asyncio.sleep(0.15)
        command = await asyncio.wait_for(manager.turnOnOutput(1, "123456"), timeout=2)
        assert command is True
        assert (await version)["MODEL"] == "lares 4.0"
    finally:
        await _stop(manager, tasks)


async def test_answer_to_an_earlier_command_survives_a_system_version_request(monkeypatch):
    monkeypatch.setattr(websocketmanager, "RECV_TIMEOUT", 0.05)
    manager, tasks = await _running_manager()
    manager._ws.command_delay = 0.3
    manager._ws.version_delay = 0.5
    try:
        command = asyncio.create_task(manager.turnOnOutput(1, "123456"))
        await asyncio.sleep(0.1)
        version = await manager.getSystemVersion()
        assert version["MODEL"] == "lares 4.0"
        assert await asyncio.wait_for(command, timeout=1) is True
    finally:
        await _stop(manager, tasks)


async def test_system_version_returns_empty_when_the_connection_drops():
    manager, tasks = await _running_manager()
    manager._ws.version_delay = 5
    try:
        version = asyncio.create_task(manager.getSystemVersion())
        await asyncio.sleep(0.1)
        manager._clear_all_pending_requests()
        assert await asyncio.wait_for(version, timeout=1) == {}
    finally:
        await _stop(manager, tasks)


async def test_nothing_is_sent_while_the_login_is_in_progress(monkeypatch):
    manager = WebSocketManager("192.168.1.50", "123456", 443, logging.getLogger("test"))
    held = []

    async def fake_connect(*args, **kwargs):
        return QuietPanel()

    async def fake_login(*args, **kwargs):
        held.append((manager._ws_lock.locked(), manager._recv_lock.locked()))
        return -1, "refused"

    monkeypatch.setattr(websocketmanager, "ws_connect", fake_connect)
    monkeypatch.setattr(websocketmanager, "ws_login", fake_login)
    manager._ws = None
    with contextlib.suppress(Exception):
        await manager.connect()
    assert held == [(True, True)]
