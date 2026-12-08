"""ABBA/HeaterCC level, mode and target writes confirmed from status replies.

AirHeaterCC has no absolute level write. Each A2/A3 step changes the active
setpoint by one, and the controller often reports the new value only in the
second status reply after the step. Every step must be confirmed from a
Level-mode reply before the next one is sent.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater.const import (
    ABBA_STEP_STATUS_POLLS,
    MAX_LEVEL,
    RUNNING_MODE_LEVEL,
    RUNNING_MODE_TEMPERATURE,
)
from tests.test_coordinator import create_mock_coordinator

SLEEP = "custom_components.diesel_heater.coordinator.asyncio.sleep"


def cc_frame(mode_byte: int, value: int) -> bytearray:
    """AB BA 11 CC status reply, running, with the given mode byte and byte 6."""
    frame = bytearray.fromhex("abba11cc01") + bytes((mode_byte, value))
    frame += bytes.fromhex("05000c002400d2000000000000")
    frame.append(sum(frame) & 0xFF)
    assert len(frame) == 21
    return frame


FAULT = 0xFF


class FakeAbbaHeater:
    """Stand-in for ``_send_command`` on an ABBA controller.

    Every write is followed by one status reply (``needs_post_status``), stored
    as the received frame in ``_notification_data``. A step becomes visible
    ``lag`` replies after the step's own reply. From reply number
    ``fault_from_reply`` on, the controller answers with fault frames
    (byte 5 = 0xFF), which leave ``self.data`` unchanged like the parser does.
    """

    def __init__(
        self,
        coordinator,
        *,
        level: int = 3,
        mode: int = RUNNING_MODE_LEVEL,
        lag: int = 0,
        maximum: int = 6,
        responsive: bool = True,
        ack_steps: bool = True,
        level_after_mode_change: int = 3,
        fault_from_reply: int | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.actual = level
        self.reported = level
        self.lag = lag
        self.maximum = maximum
        self.responsive = responsive
        self.ack_steps = ack_steps
        self.level_after_mode_change = level_after_mode_change
        self.pending = 0
        self.replies = 0
        self.fault_from_reply = fault_from_reply
        self.commands: list[tuple[int, int]] = []
        coordinator._protocol_mode = 5
        coordinator.data["running_mode"] = mode
        coordinator.data["set_level"] = level
        coordinator._send_command = AsyncMock(side_effect=self.send)
        coordinator.async_request_refresh = AsyncMock()

    def _status_reply(self) -> None:
        if self.pending:
            self.pending -= 1
        if not self.pending:
            self.reported = self.actual
        reply = self.replies
        self.replies += 1
        if self.fault_from_reply is not None and reply >= self.fault_from_reply:
            self.coordinator._notification_data = cc_frame(FAULT, 0x03)
            return
        mode = self.coordinator.data["running_mode"]
        self.coordinator._notification_data = cc_frame(
            0x00 if mode == RUNNING_MODE_LEVEL else 0x01, self.reported
        )
        self.coordinator.data["set_level"] = self.reported

    async def send(self, command: int, argument: int) -> bool:
        self.commands.append((command, argument))
        if command == 5 and not self.ack_steps:
            return False
        if command == 2:
            self.coordinator.data["running_mode"] = argument
            self.actual = self.reported = self.level_after_mode_change
        elif command == 5 and self.responsive:
            self.actual = max(1, min(self.maximum, self.actual + argument))
            self.pending = self.lag + 1
        self._status_reply()
        return True

    @property
    def steps(self) -> list[tuple[int, int]]:
        return [cmd for cmd in self.commands if cmd[0] == 5]


READ = (1, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(("start", "target", "direction"), [(3, 6, 1), (6, 4, -1), (1, 6, 1), (6, 1, -1)])
async def test_level_reaches_target_with_one_step_per_level(start, target, direction):
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=start)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(target) is True

    assert heater.commands == [READ] + [(5, direction)] * abs(target - start)
    assert coordinator.data["set_level"] == target
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_level_starts_from_fresh_status_not_cached_level():
    """A stale cached level must not decide the step count."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=4)
    coordinator.data["set_level"] = 2  # stale cache

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(5) is True

    assert heater.commands == [READ, (5, 1)]


@pytest.mark.asyncio
async def test_level_rereads_old_reply_before_next_step():
    """A step that shows up only in the second reply is re-read, not followed by another step."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, lag=1)

    with patch(SLEEP, AsyncMock()) as sleep_mock:
        assert await coordinator.async_set_level(5) is True

    assert heater.commands == [READ, (5, 1), READ, (5, 1), READ]
    assert sleep_mock.await_count == 2


@pytest.mark.asyncio
async def test_level_stops_when_late_step_stays_unconfirmed():
    """No second A2/A3 while the first step is still unconfirmed."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, lag=ABBA_STEP_STATUS_POLLS + 1)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(6) is False

    assert heater.commands == [READ, (5, 1)] + [READ] * ABBA_STEP_STATUS_POLLS
    assert any("not confirmed" in str(c.args[0]) for c in coordinator._logger.warning.call_args_list)
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_level_already_reported_sends_no_step():
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=4)

    assert await coordinator.async_set_level(4) is True

    assert heater.commands == [READ]


@pytest.mark.asyncio
async def test_level_request_is_clamped_to_six():
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(MAX_LEVEL) is True

    assert heater.steps == [(5, 1)] * 3


@pytest.mark.asyncio
async def test_level_stops_at_controller_limit():
    """A controller that tops out early ends the request at the first unconfirmed step."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, maximum=4)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(6) is False

    assert heater.steps == [(5, 1), (5, 1)]
    assert coordinator.data["set_level"] == 4


@pytest.mark.asyncio
async def test_level_stops_when_controller_ignores_step():
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, responsive=False)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(5) is False

    assert heater.steps == [(5, 1)]
    assert coordinator.data["set_level"] == 3


@pytest.mark.asyncio
async def test_level_stops_when_reply_leaves_level_mode():
    """Byte 5 must still report Level mode for a step to count."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3)
    original_send = heater.send

    async def send(command, argument):
        result = await original_send(command, argument)
        if heater.steps:
            coordinator._notification_data = cc_frame(0x01, 4)  # Temperature mode, 4 °C
        return result

    coordinator._send_command = AsyncMock(side_effect=send)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(5) is False

    assert heater.steps == [(5, 1)]


@pytest.mark.asyncio
async def test_fault_reply_does_not_pass_cached_level_as_start():
    """A cached Level-mode value followed by a fault reply must not start stepping."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, fault_from_reply=0)

    assert await coordinator.async_set_level(5) is False

    assert heater.commands == [READ]
    assert coordinator.data["running_mode"] == RUNNING_MODE_LEVEL  # cache still looks valid
    assert coordinator.data["set_level"] == 3


@pytest.mark.asyncio
async def test_fault_reply_after_step_stops_without_another_step():
    """Fault replies after a step cannot confirm it, even if the cache would."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, fault_from_reply=1)
    original_send = heater.send

    async def send(command, argument):
        result = await original_send(command, argument)
        if heater.steps:
            coordinator.data["set_level"] = 4  # cache shows the expected level
        return result

    coordinator._send_command = AsyncMock(side_effect=send)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(6) is False

    assert heater.commands == [READ, (5, 1)] + [READ] * ABBA_STEP_STATUS_POLLS


@pytest.mark.asyncio
@pytest.mark.parametrize("reported", [0, 7, 255])
async def test_out_of_range_starting_level_sends_no_step(reported):
    """A Level-mode reply outside 1..6 must not be used to calculate a step."""
    coordinator = create_mock_coordinator()
    FakeAbbaHeater(coordinator, level=3)

    async def send(command, argument):
        coordinator._notification_data = cc_frame(0x00, reported)
        return True

    coordinator._send_command = AsyncMock(side_effect=send)

    assert await coordinator.async_set_level(5) is False

    coordinator._send_command.assert_awaited_once_with(1, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("reported", [0, 255])
async def test_out_of_range_reply_after_step_stops_without_another_step(reported):
    """An out-of-range level never confirms a step."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3)
    original_send = heater.send

    async def send(command, argument):
        result = await original_send(command, argument)
        if heater.steps:
            coordinator._notification_data = cc_frame(0x00, reported)
        return result

    coordinator._send_command = AsyncMock(side_effect=send)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(6) is False

    assert heater.steps == [(5, 1)]


@pytest.mark.asyncio
async def test_status_reply_without_cc_header_is_not_used():
    coordinator = create_mock_coordinator()
    FakeAbbaHeater(coordinator, level=3)

    async def send(command, argument):
        coordinator._notification_data = bytearray.fromhex("abba24ec0f2a0400")  # clock record
        return True

    coordinator._send_command = AsyncMock(side_effect=send)

    assert await coordinator.async_set_level(5) is False

    coordinator._send_command.assert_awaited_once_with(1, 0)


@pytest.mark.asyncio
async def test_level_stops_when_step_is_not_acknowledged():
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, ack_steps=False)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(6) is False

    assert heater.commands == [READ, (5, 1)]


@pytest.mark.asyncio
async def test_level_without_reported_value_sends_no_step():
    """The current level is read from status, never assumed."""
    coordinator = create_mock_coordinator()
    coordinator._protocol_mode = 5
    coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
    coordinator.data["set_level"] = None
    coordinator._send_command = AsyncMock(return_value=True)
    coordinator.async_request_refresh = AsyncMock()

    assert await coordinator.async_set_level(4) is False

    coordinator._send_command.assert_awaited_once_with(1, 0)


@pytest.mark.asyncio
async def test_level_without_fresh_status_sends_no_step():
    coordinator = create_mock_coordinator()
    FakeAbbaHeater(coordinator, level=3)
    coordinator._send_command = AsyncMock(return_value=False)

    assert await coordinator.async_set_level(5) is False

    coordinator._send_command.assert_awaited_once_with(1, 0)


@pytest.mark.asyncio
async def test_level_switches_to_level_mode_and_rereads_before_stepping():
    """Temperature -> Level lets the controller pick a level; it is read, not assumed."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(
        coordinator, level=15, mode=RUNNING_MODE_TEMPERATURE, level_after_mode_change=3
    )

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(5) is True

    assert heater.commands == [(2, RUNNING_MODE_LEVEL), READ, (5, 1), (5, 1)]
    assert coordinator.data["running_mode"] == RUNNING_MODE_LEVEL


@pytest.mark.asyncio
async def test_level_is_not_stepped_when_mode_change_is_not_confirmed():
    coordinator = create_mock_coordinator()
    FakeAbbaHeater(coordinator, mode=RUNNING_MODE_TEMPERATURE)
    coordinator._send_command = AsyncMock(return_value=False)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(5) is False

    coordinator._send_command.assert_awaited_once_with(2, RUNNING_MODE_LEVEL)
    assert any(
        "did not confirm running mode" in str(c.args[0]) for c in coordinator._logger.warning.call_args_list
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("requested", "sent"), [(45, 40), (40, 40), (5, 5), (4, 5), (0, 5), (21, 21)])
async def test_abba_target_temperature_uses_five_to_forty_celsius(requested, sent):
    coordinator = create_mock_coordinator()
    coordinator._protocol_mode = 5
    coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
    coordinator.data["set_temp"] = 15
    coordinator._send_command = AsyncMock(return_value=True)
    coordinator.async_request_refresh = AsyncMock()

    await coordinator.async_set_temperature(requested)

    coordinator._send_command.assert_awaited_once_with(4, sent)


@pytest.mark.asyncio
async def test_abba_target_temperature_already_reported_sends_nothing():
    coordinator = create_mock_coordinator()
    coordinator._protocol_mode = 5
    coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
    coordinator.data["set_temp"] = 21
    coordinator._send_command = AsyncMock(return_value=True)

    assert await coordinator.async_set_temperature(21) is True

    coordinator._send_command.assert_not_awaited()
