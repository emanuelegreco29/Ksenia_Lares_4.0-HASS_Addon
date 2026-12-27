"""How the manager behaves when the panel or the connection misbehaves."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import websockets

from custom_components.ksenia_lares import websocketmanager as wm
from custom_components.ksenia_lares.websocketmanager import ConnectionState, WebSocketManager

MODULE = "custom_components.ksenia_lares.websocketmanager"


def _manager(**kwargs):
    logger = MagicMock()
    logger.getEffectiveLevel.return_value = 10
    return WebSocketManager("192.168.1.50", "1234", 443, logger, **kwargs)


def _socket(closed=False):
    socket = AsyncMock()
    socket.state = websockets.State.CLOSED if closed else websockets.State.OPEN
    return socket


def _closed_error(code=None):
    error = websockets.exceptions.ConnectionClosed(None, None)
    if code:
        error = type("Closed", (websockets.exceptions.ConnectionClosed,), {"code": code})(
            None, None
        )
    return error


def _logged(manager, level):
    return " ".join(str(c.args[0]) for c in getattr(manager._logger, level).call_args_list)


@pytest.fixture
def no_sleep():
    with patch(f"{MODULE}.asyncio.sleep", AsyncMock()) as sleep:
        yield sleep


# ---------------------------------------------------------------- temporary sessions


@pytest.mark.asyncio
async def test_scenario_reply_is_awaited_through_noise():
    manager, socket = _manager(), _socket()
    socket.recv.side_effect = [
        "not json",
        json.dumps({"CMD": "REALTIME"}),
        json.dumps({"CMD": "CMD_USR_RES", "PAYLOAD": {"RESULT": "OK"}}),
    ]

    assert await manager._await_scenario_response(socket, "1")


@pytest.mark.asyncio
async def test_scenario_reply_that_never_comes():
    manager, socket = _manager(), _socket()
    socket.recv.side_effect = TimeoutError

    with pytest.raises(TimeoutError):
        await manager._await_scenario_response(socket, "1")


@pytest.mark.asyncio
@pytest.mark.parametrize("clock", [[0, 0, 9], [0, 9]])
async def test_scenario_deadline(clock):
    manager, socket = _manager(), _socket()

    with patch(f"{MODULE}.time.time", side_effect=clock + [9] * 5), pytest.raises(TimeoutError):
        await manager._await_scenario_response(socket, "1")

    socket.recv.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "login, ran, expected",
    [
        ((5, None), True, True),
        ((-1, "LOGIN_KO"), True, False),
        ((-1, None), True, False),
        ((5, None), TimeoutError(), False),
        ((5, None), RuntimeError("x"), False),
    ],
)
async def test_scenario_with_a_typed_pin(login, ran, expected):
    manager = _manager()
    manager._open_temp_connection = AsyncMock(return_value=_socket())
    manager._cleanup_temp_connection = AsyncMock()
    manager._run_scenario_on = AsyncMock(side_effect=[ran])

    with patch(f"{MODULE}.ws_login", AsyncMock(return_value=login)):
        assert await manager.executeScenario_with_login("1", "9999") is expected

    manager._cleanup_temp_connection.assert_awaited_once()
    if login[0] == -1:
        assert manager.get_last_command_error_detail() == (login[1] or "LOGIN_FAILED")


def _bypass_manager(bypass, scenario=True):
    manager = _manager()
    manager._open_temp_connection = AsyncMock(return_value=_socket())
    manager._cleanup_temp_connection = AsyncMock()
    manager._bypass_zone_on = AsyncMock(side_effect=bypass)
    manager._run_scenario_on = AsyncMock(side_effect=[scenario])
    return manager


@pytest.mark.asyncio
async def test_bypass_arming_with_a_wrong_pin():
    manager = _bypass_manager([True])

    with patch(f"{MODULE}.ws_login", AsyncMock(return_value=(-1, None))):
        assert not await manager.arm_with_bypass("1", "9999", ["1"])

    manager._bypass_zone_on.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bypass, scenario",
    [([False, True], True), ([True, RuntimeError("x")], RuntimeError("y"))],
)
async def test_failed_bypass_arming_restores_the_zones(bypass, scenario):
    manager = _bypass_manager(bypass, scenario)

    with patch(f"{MODULE}.ws_login", AsyncMock(return_value=(5, None))):
        assert not await manager.arm_with_bypass("1", "9999", ["7"])

    assert manager._bypass_zone_on.await_args.args[-1] == "NO"


@pytest.mark.asyncio
async def test_cleanup_survives_a_dead_connection():
    manager, socket = _manager(), _socket()
    socket.close.side_effect = RuntimeError("gone")

    with patch(f"{MODULE}.ws_logout", AsyncMock(side_effect=RuntimeError("gone"))):
        await manager._cleanup_temp_connection(socket, 5)
    await manager._cleanup_temp_connection(None, None)

    assert "Error closing temporary connection" in _logged(manager, "debug")


# ---------------------------------------------------------------- connection


def test_no_socket_counts_as_closed():
    assert _manager()._is_ws_closed()


@pytest.mark.parametrize("message", ["x", {"CMD": "a"}])
def test_invalid_message_is_refused(message):
    with pytest.raises(ValueError):
        _manager()._validate_message(message)


def test_complete_message_is_accepted():
    _manager()._validate_message({"CMD": "a", "ID": "1", "PAYLOAD": {}})


@pytest.mark.asyncio
async def test_failing_availability_listener_is_contained():
    manager = _manager()
    manager._notify_listeners = AsyncMock(side_effect=RuntimeError("x"))

    await manager._notify_connection_state_change()

    assert "Error notifying connection listeners" in _logged(manager, "debug")


@pytest.mark.asyncio
async def test_waiting_for_data_reports_success_once_it_arrives():
    manager = _manager()
    manager._connection_state = ConnectionState.CONNECTING

    async def arrive(_delay):
        manager._readData, manager._realtime_registered = {}, True

    with patch(f"{MODULE}.asyncio.sleep", arrive):
        assert await manager.wait_for_initial_data(timeout=5) is True


@pytest.mark.asyncio
async def test_waiting_for_data_gives_up(no_sleep):
    manager = _manager()
    manager._connection_state = ConnectionState.CONNECTING

    assert await manager.wait_for_initial_data(timeout=0) is False


@pytest.mark.asyncio
async def test_secure_connection_uses_wss():
    manager = _manager()
    manager._connect_with_uri = AsyncMock()

    await manager.connectSecure()

    assert manager._connect_with_uri.await_args.args[0].startswith("wss://")


@pytest.mark.asyncio
@pytest.mark.parametrize("interval, watched", [(60, True), (0, False)])
async def test_polling_tasks_follow_the_interval(interval, watched):
    manager = _manager(periodic_read_interval=interval)
    for name in ("listener", "process_command_queue", "_monitor_connection_health"):
        setattr(manager, name, AsyncMock())
    manager._periodic_read_task = AsyncMock()
    manager._fetch_initial_data = AsyncMock()

    with (
        patch(f"{MODULE}.ws_connect", AsyncMock(return_value=_socket())),
        patch(f"{MODULE}.ws_login", AsyncMock(return_value=(1, None))),
    ):
        await manager.connect()
    await asyncio.sleep(0)

    assert (manager._health_task is not None) is watched
    assert (manager._periodic_task is not None) is watched


@pytest.mark.asyncio
async def test_backoff_doubles(no_sleep):
    manager = _manager()
    first = manager._retry_delay

    await manager._apply_backoff_with_jitter()
    manager._debug_mode = False
    await manager._apply_backoff_with_jitter()

    assert manager._retry_delay == first * 4


# ---------------------------------------------------------------- watchdog and polling


def _one_round(manager, extra=None):
    """Sleep once, then stop the loop."""
    calls = []

    async def sleep(_delay):
        calls.append(1)
        if len(calls) > 1:
            manager._running = False
        if extra:
            extra()

    manager._running = True
    return patch(f"{MODULE}.asyncio.sleep", sleep)


@pytest.mark.asyncio
@pytest.mark.parametrize("closed, idle", [(False, True), (True, True), (False, False)])
async def test_watchdog(closed, idle):
    manager = _manager()
    manager._ws = _socket(closed)
    manager._handle_connection_closed = AsyncMock()
    manager._last_message_time = 0 if idle else 10**12

    with _one_round(manager):
        await manager._monitor_connection_health()

    assert manager._handle_connection_closed.await_count == (2 if idle else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("loop", ["_monitor_connection_health", "_periodic_read_task"])
async def test_background_loops_log_errors_and_stop_on_cancel(loop):
    manager = _manager()
    manager._running = True

    with patch(
        f"{MODULE}.asyncio.sleep",
        AsyncMock(side_effect=[RuntimeError("x"), asyncio.CancelledError()]),
    ):
        await getattr(manager, loop)()

    assert "cancelled due to shutdown" in _logged(manager, "debug")


@pytest.mark.asyncio
@pytest.mark.parametrize("last_read", [0, 10**12])
async def test_periodic_read_waits_for_the_interval(last_read):
    manager = _manager()
    manager._last_periodic_read = last_read
    manager._refresh_all_state = AsyncMock()
    manager.getLastLogs = AsyncMock(side_effect=RuntimeError("x"))

    with _one_round(manager):
        await manager._periodic_read_task()

    assert manager._refresh_all_state.await_count == (1 if last_read == 0 else 0)


def _connected(closed=False):
    manager = _manager()
    manager._ws = _socket(closed)
    manager._connection_state = ConnectionState.CONNECTED
    manager._handle_connection_closed = AsyncMock()
    return manager


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome, level, message",
    [
        (None, "warning", "returned no data"),
        (TimeoutError(), "warning", "timeout"),
        (RuntimeError("x"), "warning", "Error during state refresh"),
        (_closed_error(), "error", "Connection lost during state refresh"),
    ],
)
async def test_state_refresh_problems(outcome, level, message):
    manager = _connected()

    with patch(f"{MODULE}.readData", AsyncMock(side_effect=[outcome])):
        await manager._refresh_all_state()

    assert message in _logged(manager, level)


@pytest.mark.asyncio
async def test_state_refresh_is_skipped_when_not_connected():
    manager = _manager()

    with patch(f"{MODULE}.readData", AsyncMock()) as read:
        await manager._refresh_all_state()

    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_refresh_error_on_a_closed_socket_reconnects():
    manager = _connected()

    async def die(*_args, **_kwargs):
        manager._ws.state = websockets.State.CLOSED
        raise RuntimeError("x")

    with patch(f"{MODULE}.readData", die):
        await manager._refresh_all_state()
    await asyncio.sleep(0)

    manager._handle_connection_closed.assert_awaited_once()


# ---------------------------------------------------------------- initial data


@pytest.mark.asyncio
async def test_initial_data_is_retried_after_an_error(no_sleep):
    manager = _manager()

    with (
        patch(f"{MODULE}.readData", AsyncMock(side_effect=[ValueError("bad"), {"ZONES": []}])),
        patch(f"{MODULE}.realtime", AsyncMock(return_value={})),
    ):
        await manager._fetch_initial_data()

    assert manager._readData == {"ZONES": []}
    no_sleep.assert_awaited_once_with(5)


@pytest.mark.asyncio
async def test_initial_data_gives_up_after_three_errors(no_sleep):
    manager = _manager()
    manager._debug_mode = False

    with (
        patch(f"{MODULE}.readData", AsyncMock(side_effect=ValueError("bad"))),
        pytest.raises(ConnectionError),
    ):
        await manager._fetch_initial_data()


# ---------------------------------------------------------------- listener


@pytest.mark.asyncio
async def test_listener_reconnects_after_a_fatal_error():
    manager = _manager()
    manager._running = True
    manager._receive_message = AsyncMock(side_effect=RuntimeError("x"))
    manager._handle_connection_closed = AsyncMock()

    await manager.listener()

    manager._handle_connection_closed.assert_awaited_once()


@pytest.mark.asyncio
async def test_listener_stops_when_asked():
    manager = _manager()
    await manager.listener()

    assert "listener stopped" in _logged(manager, "info")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error, reconnects",
    [
        (_closed_error(1000), 1),
        (_closed_error(), 1),
        (websockets.exceptions.WebSocketException("x"), 1),
        (RuntimeError("x"), 0),
    ],
)
async def test_receive_errors(error, reconnects):
    manager = _connected()
    manager._ws.recv.side_effect = error

    assert await manager._receive_message() is None
    assert manager._handle_connection_closed.await_count == reconnects


@pytest.mark.asyncio
async def test_unknown_receive_error_on_a_closed_socket_reconnects():
    manager = _connected(closed=True)
    manager._ws.recv.side_effect = RuntimeError("x")

    await manager._receive_message()

    manager._handle_connection_closed.assert_awaited_once()


@pytest.mark.asyncio
async def test_secure_reconnect():
    manager = _manager()
    manager._connSecure = True
    manager.connectSecure = AsyncMock()

    await manager._reconnect_in_background()

    manager.connectSecure.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("callback", [MagicMock(return_value=None), MagicMock(side_effect=OSError)])
async def test_lost_connection_callback(callback):
    manager = _manager(on_prolonged_connection_loss=callback)

    await manager._invoke_prolonged_loss_callback_once()
    await manager._invoke_prolonged_loss_callback_once()

    callback.assert_called_once()


@pytest.mark.asyncio
async def test_task_failing_while_being_cancelled():
    manager = _manager()

    async def stubborn():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            raise RuntimeError("cleanup failed") from None

    manager._listener_task = asyncio.create_task(stubborn())
    await asyncio.sleep(0)

    await manager._cancel_background_tasks()

    assert "Error cancelling listener" in _logged(manager, "debug")


@pytest.mark.asyncio
@pytest.mark.parametrize("debug", [True, False])
async def test_message_that_cannot_be_processed(debug):
    manager = _manager()
    manager._debug_mode = debug
    manager.handle_message = AsyncMock(side_effect=RuntimeError("x"))

    await manager._process_received_message("")
    await manager._process_received_message("{}")

    assert "Message processing error" in _logged(manager, "error")


@pytest.mark.asyncio
async def test_unknown_commands_are_ignored():
    manager = _manager()
    manager._debug_mode = False

    await manager.handle_message({"CMD": "SOMETHING_ELSE"})


# ---------------------------------------------------------------- replies


def _pending(payload_type="", done=False):
    future = asyncio.get_running_loop().create_future()
    if done:
        future.set_result(None)
    return {"future": future, "message": {"PAYLOAD_TYPE": payload_type}, "created_at": 1e18}


def _reply(cmd, payload_type, msg_id="99", **payload):
    return {"CMD": cmd, "ID": msg_id, "PAYLOAD_TYPE": payload_type, "PAYLOAD": payload}


@pytest.mark.asyncio
async def test_replies_without_the_request_id_are_matched_by_type():
    manager = _manager()
    manager._pending_commands = {"1": _pending("WRITE_CFG_X")}
    manager._pending_reads = {"2": _pending("ZONES")}
    manager._pending_log_requests = {"3": _pending("GET_LAST_LOGS")}
    manager._pending_realtime = {"4": _pending("REGISTER")}
    waiting = [
        d[k]["future"]
        for d, k in (
            (manager._pending_commands, "1"),
            (manager._pending_reads, "2"),
            (manager._pending_log_requests, "3"),
            (manager._pending_realtime, "4"),
        )
    ]

    await manager.handle_message(_reply("WRITE_CFG_RES", "WRITE_CFG_X", RESULT="OK"))
    await manager.handle_message(_reply("READ_RES", "ZONES"))
    await manager.handle_message(_reply("LOGS_RES", "LAST_LOGS"))
    await manager.handle_message(_reply("REALTIME_RES", "REGISTER_ACK"))

    assert all(future.done() for future in waiting)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cmd, pending",
    [
        ("CMD_USR_RES", "_pending_commands"),
        ("WRITE_CFG_RES", "_pending_commands"),
        ("READ_RES", "_pending_reads"),
        ("LOGS_RES", "_pending_log_requests"),
        ("REALTIME_RES", "_pending_realtime"),
    ],
)
async def test_reply_matching_nothing_is_dropped(cmd, pending):
    manager = _manager()
    setattr(manager, pending, {"1": _pending("A")})

    await manager.handle_message(_reply(cmd, "B"))

    assert "1" in getattr(manager, pending)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cmd, pending",
    [
        ("CMD_USR_RES", "_pending_commands"),
        ("READ_RES", "_pending_reads"),
        ("LOGS_RES", "_pending_log_requests"),
        ("REALTIME_RES", "_pending_realtime"),
    ],
)
async def test_late_reply_to_a_settled_request(cmd, pending):
    manager = _manager()
    setattr(manager, pending, {"99": _pending("X", done=True)})

    await manager.handle_message(_reply(cmd, "X"))

    assert getattr(manager, pending) == {}


@pytest.mark.asyncio
async def test_two_candidates_are_ambiguous():
    manager = _manager()
    pending = {"1": _pending("A"), "2": _pending("A")}

    assert manager._find_pending_by_fallback(pending, _reply("READ_RES", "A"), "READ") == (
        None,
        None,
    )


@pytest.mark.asyncio
async def test_registration_answered_twice_or_refused():
    manager = _manager()
    manager._pending_realtime = {"1": _pending("REGISTER", done=True)}

    await manager.handle_message(_reply("REALTIME_RES", "REGISTER_NACK", msg_id="1"))

    assert not manager._realtime_registered
    assert "expected 'REGISTER_ACK'" in _logged(manager, "warning")


@pytest.mark.asyncio
async def test_registration_future_cancelled_between_check_and_set():
    manager = _manager()
    future = MagicMock()
    future.done.return_value = False
    future.set_result.side_effect = asyncio.InvalidStateError
    manager._pending_realtime = {"1": {"future": future, "message": {}, "created_at": 1e18}}

    await manager.handle_message(_reply("REALTIME_RES", "REGISTER_ACK", msg_id="1"))

    assert manager._pending_realtime == {}


@pytest.mark.asyncio
async def test_data_updates_that_are_unusable_or_break_a_listener():
    manager = _manager()
    manager._notify_listeners = AsyncMock(side_effect=RuntimeError("x"))

    await manager._handle_data_update("nonsense")
    await manager._handle_data_update({"STATUS_ZONES": [{"ID": "1"}]})

    assert "Error notifying listeners" in _logged(manager, "error")


# ---------------------------------------------------------------- commands


@pytest.mark.asyncio
async def test_command_queue_survives_a_failing_command():
    manager = _manager()
    manager._running = True

    async def fail(_command):
        manager._running = False
        raise RuntimeError("x")

    manager._dispatch_command = fail
    await manager._command_queue.put({})

    await manager.process_command_queue()

    assert "Error processing command" in _logged(manager, "error")


@pytest.mark.asyncio
@pytest.mark.parametrize("command, settled", [("ON", True), (2.5, False)])
async def test_output_command_on_a_lost_connection(command, settled):
    manager = _manager()
    manager._handle_connection_closed = AsyncMock()
    future = asyncio.get_running_loop().create_future()
    if settled:
        future.set_result(False)
    data = {"output_id": "1", "command": command, "future": future}

    with patch(f"{MODULE}.setOutput", AsyncMock(side_effect=_closed_error())):
        await manager._dispatch_output_command(data)

    assert future.done() is settled


@pytest.mark.asyncio
@pytest.mark.parametrize("detail", ["WRONG_PIN", None])
async def test_refused_command_is_logged(detail):
    manager = _manager()
    task = asyncio.create_task(_answer_next(manager, detail=detail))

    assert not await manager.send_command("1", "ON")
    await task

    assert "failed" in _logged(manager, "warning")


async def _answer_next(manager, result=False, detail=None):
    command = await manager._command_queue.get()
    command["result_detail"] = detail
    command["future"].set_result(result)


COMMANDS = [
    ("turnOnOutput", ("1",)),
    ("turnOffOutput", ("1",)),
    ("raiseCover", ("1",)),
    ("lowerCover", ("1",)),
    ("stopCover", ("1",)),
    ("setCoverPosition", ("1", 50)),
    ("executeScenario", ("1",)),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("name, args", COMMANDS)
@pytest.mark.parametrize("outcome", [False, RuntimeError("x")])
async def test_commands_report_failure(name, args, outcome):
    manager = _connected()
    manager.send_command = AsyncMock(side_effect=[outcome])

    assert not await getattr(manager, name)(*args)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda m: m.bypass_zone("1", "NO"),
        lambda m: m.clearFaultsMemory(),
        lambda m: m.write_thermostat_config("1", {"ACT_MODE": "OFF"}),
    ],
)
async def test_queued_requests_refused_by_the_panel(call):
    manager = _manager()
    task = asyncio.create_task(_answer_next(manager))

    assert not await call(manager)
    await task


@pytest.mark.asyncio
async def test_clear_command_that_cannot_be_queued():
    manager = _manager()
    manager._command_queue.put = AsyncMock(side_effect=RuntimeError("x"))

    assert not await manager.clearFaultsMemory()


# ---------------------------------------------------------------- readers


READERS = [
    "getLights",
    "getRolls",
    "getSwitches",
    "getDom",
    "getScenarios",
    "getSystem",
    "getThermostats",
    "getSensor",
]


def _read(manager, name):
    return getattr(manager, name)(*(("ZONES",) if name == "getSensor" else ()))


@pytest.mark.asyncio
@pytest.mark.parametrize("name", READERS)
async def test_readers_are_empty_without_data(name):
    manager = _manager()
    manager.wait_for_initial_data = AsyncMock()

    assert await _read(manager, name) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", READERS)
async def test_readers_are_empty_after_an_error(name):
    manager = _manager()
    manager.wait_for_initial_data = AsyncMock(side_effect=RuntimeError("x"))

    assert await _read(manager, name) == []
    assert "Error retrieving" in _logged(manager, "error")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status, position",
    [({}, None), ({"POS": "40"}, 40), ({"POS": ""}, 255), ({"POS": "NA"}, 255)],
)
async def test_roll_position_that_is_missing_or_unreadable(status, position):
    manager = _manager()
    manager.wait_for_initial_data = AsyncMock()
    manager._readData = {
        "OUTPUTS": [{"ID": "1", "CAT": "ROLL"}],
        "STATUS_OUTPUTS": [{"ID": "1", "STA": "OFF", **status}],
    }

    rolls = await manager.getRolls()

    assert len(rolls) == 1
    assert rolls[0].get("POS") == position


@pytest.mark.asyncio
async def test_system_version_error():
    manager = _connected()

    with patch(f"{MODULE}.{wm.getSystemVersion.__name__}", AsyncMock(side_effect=RuntimeError)):
        assert await manager.getSystemVersion() == {}
