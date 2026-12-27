"""Protocol calls when the panel is slow, silent or the socket breaks."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import websockets

from custom_components.ksenia_lares import wscall

MODULE = "custom_components.ksenia_lares.wscall"


def _socket(*replies):
    socket = AsyncMock()
    socket.recv.side_effect = [r if not isinstance(r, dict) else json.dumps(r) for r in replies]
    return socket


def _logged(logger, level):
    return " ".join(str(c.args[0]) for c in getattr(logger, level).call_args_list)


def test_message_that_is_not_an_object_is_logged_as_is():
    assert wscall._sanitize_logmessage("[1]") == "[1]"


@pytest.mark.asyncio
async def test_logout_skips_broadcasts():
    socket = _socket({"CMD": "REALTIME"}, {"CMD": "LOGOUT_RES", "PAYLOAD": {"RESULT": "OK"}})

    assert await wscall.ws_logout(socket, 1, MagicMock())


@pytest.mark.asyncio
async def test_login_deadline():
    socket, logger = _socket(), MagicMock()

    with patch(f"{MODULE}.time.monotonic", side_effect=[0, 9, 9]), pytest.raises(TimeoutError):
        await wscall.ws_login(socket, "1234", logger)

    assert "LOGIN timeout" in _logged(logger, "error")


@pytest.mark.asyncio
async def test_failed_read_is_reported():
    logger = MagicMock()

    with (
        patch(f"{MODULE}._read_types", AsyncMock(side_effect=RuntimeError("x"))),
        pytest.raises(RuntimeError),
    ):
        await wscall.readData(_socket(), 1, logger, pending_reads={})

    assert "Read data failed" in _logged(logger, "error")


@pytest.mark.asyncio
async def test_direct_read_skips_other_messages():
    handler = AsyncMock()
    socket = _socket(
        {"CMD": "PING"},
        {"CMD": "REALTIME", "PAYLOAD": {"HomeAssistant": {"a": 1}}},
        {"CMD": "REALTIME", "PAYLOAD": {"b": 2}},
        {"CMD": "READ_RES"},
    )

    response = await wscall._wait_for_read_response(
        socket, MagicMock(), realtime_handler=handler, ws_lock=asyncio.Lock()
    )

    assert response == {"CMD": "READ_RES"}
    assert [c.args[0] for c in handler.await_args_list] == [{"a": 1}, {"b": 2}]


@pytest.mark.asyncio
async def test_direct_read_drops_broadcasts_without_a_handler():
    socket = _socket({"CMD": "REALTIME"}, {"CMD": "READ"})

    assert await wscall._wait_for_read_response(socket, MagicMock()) == {"CMD": "READ"}


@pytest.mark.asyncio
async def test_direct_read_gives_up_after_too_much_noise():
    socket = _socket(*[{"CMD": "PING"}] * 20)

    with pytest.raises(TimeoutError):
        await wscall._wait_for_read_response(socket, MagicMock())


@pytest.mark.asyncio
async def test_direct_read_deadline():
    with patch(f"{MODULE}.time.monotonic", side_effect=[0, 99]), pytest.raises(TimeoutError):
        await wscall._wait_for_read_response(_socket(), MagicMock())


COMMANDS = [
    (wscall.setOutput, {"output_id": "1", "command": "ON"}),
    (wscall.exeScenario, {"output_id": "1"}),
    (wscall.bypassZone, {"zone_id": "1", "bypass": "NO"}),
    (wscall.writeThermostatConfig, {"thermo_cfg": {"ID": "1"}}),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("command, data", COMMANDS)
async def test_command_is_queued_and_sent(command, data):
    socket, queue = _socket(), {}
    data = {**data, "future": asyncio.get_running_loop().create_future()}

    await command(socket, 1, "1234", data, queue, MagicMock())

    assert list(queue) == [data["command_id"]]
    socket.send.assert_awaited_once()
    data["future"].set_result(True)


@pytest.mark.asyncio
@pytest.mark.parametrize("command, data", COMMANDS)
@pytest.mark.parametrize("error", [websockets.exceptions.WebSocketException("x"), OSError("x")])
async def test_command_that_cannot_be_sent_is_dropped(command, data, error):
    socket, queue, logger = _socket(), {}, MagicMock()
    socket.send.side_effect = error
    data = {**data, "future": asyncio.get_running_loop().create_future()}

    await command(socket, 1, "1234", data, queue, logger)

    assert queue == {}
    assert "error" in _logged(logger, "error").lower()


@pytest.mark.asyncio
async def test_command_future_that_fails():
    future, logger = asyncio.get_running_loop().create_future(), MagicMock()
    future.set_exception(OSError("lost"))

    await wscall.wait_for_future(future, "1", {}, logger)

    assert "Error waiting for command" in _logged(logger, "error")


@pytest.mark.asyncio
@pytest.mark.parametrize("lock", [asyncio.Lock(), None])
@pytest.mark.parametrize("payload, expected", [({"ZONES": [1]}, [1]), ({}, [])])
async def test_direct_sensor_read(lock, payload, expected):
    socket = _socket({"PAYLOAD": payload})

    assert await wscall.readSensorData(socket, 1, "ZONES", MagicMock(), ws_lock=lock) == expected


@pytest.mark.asyncio
async def test_routed_sensor_read_with_a_lock():
    socket, pending = _socket(), {}

    async def answer(_message):
        next(iter(pending.values()))["future"].set_result({"PAYLOAD": {}})

    socket.send.side_effect = answer

    result = await wscall.readSensorData(
        socket, 1, "ZONES", MagicMock(), ws_lock=asyncio.Lock(), pending_reads=pending
    )

    assert result == []


@pytest.mark.asyncio
async def test_sensor_read_unexpected_error():
    socket, logger = _socket(), MagicMock()
    socket.send.side_effect = RuntimeError("x")

    assert await wscall.readSensorData(socket, 1, "ZONES", logger) == []
    assert "Unexpected error" in _logged(logger, "error")


# ---------------------------------------------------------------- system version


@pytest.mark.asyncio
@pytest.mark.parametrize("lock", [asyncio.Lock(), None])
@pytest.mark.parametrize("result, expected", [("OK", {"RESULT": "OK"}), ("FAIL", {})])
async def test_routed_system_version(lock, result, expected):
    socket, pending = _socket(), {}

    async def answer(_message):
        next(iter(pending.values()))["future"].set_result({"PAYLOAD": {"RESULT": result}})

    socket.send.side_effect = answer

    version = await wscall.getSystemVersion(
        socket, 1, MagicMock(), ws_lock=lock, pending_requests=pending
    )

    assert version == expected


@pytest.mark.asyncio
async def test_direct_system_version_skips_timeouts_and_noise():
    socket = _socket(
        TimeoutError(),
        "not json",
        {"CMD": "REALTIME"},
        {"CMD": "PING"},
        {"CMD": "SYSTEM_VERSION_RES", "ID": "0", "PAYLOAD": {"RESULT": "OK"}},
    )

    assert await wscall.getSystemVersion(socket, 1, MagicMock()) == {"RESULT": "OK"}


@pytest.mark.asyncio
async def test_direct_system_version_unexpected_error():
    assert await wscall.getSystemVersion(_socket(RuntimeError("x")), 1, MagicMock()) == {}


# ---------------------------------------------------------------- logs


def _log_socket(pending, payload):
    socket = _socket()

    async def answer(_message):
        next(iter(pending.values()))["future"].set_result({"PAYLOAD": payload})

    socket.send.side_effect = answer
    return socket


async def _logs(socket, pending, logger, **kwargs):
    return await wscall.getLastLogs(socket, 1, 5, logger, pending_log_requests=pending, **kwargs)


@pytest.mark.asyncio
async def test_logs_success_forgets_earlier_errors():
    pending, reported = {}, {"old"}
    socket = _log_socket(pending, {"RESULT": "OK", "LOGS": [1]})

    result = await _logs(socket, pending, MagicMock(), reported_errors=reported)

    assert result == [1]
    assert reported == set()


@pytest.mark.asyncio
async def test_logs_success_without_error_memory():
    pending = {}
    socket = _log_socket(pending, {"RESULT": "OK", "LOGS": []})

    assert await _logs(socket, pending, MagicMock(), ws_lock=asyncio.Lock()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("forgotten", [False, True])
async def test_logs_without_an_answer(forgotten):
    pending, logger, socket = {}, MagicMock(), _socket()

    async def no_answer(_message):
        if forgotten:
            pending.clear()

    socket.send.side_effect = no_answer

    async def expire(_future, timeout):
        raise TimeoutError

    with patch(f"{MODULE}.asyncio.wait_for", expire):
        assert await _logs(socket, pending, logger) == []

    assert pending == {}
    assert "Timeout waiting for LOGS_RES" in _logged(logger, "error")


@pytest.mark.asyncio
async def test_logs_send_timeout():
    socket = _socket()
    socket.send.side_effect = TimeoutError

    assert await _logs(socket, {}, MagicMock()) == []
