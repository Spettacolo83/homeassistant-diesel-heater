"""ABBA/HeaterCC level, mode and target writes confirmed from status replies.

AirHeaterCC has no absolute level write. Each A2/A3 step changes the active
setpoint by one, and the controller often reports the new value only in the
second status reply after the step.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater.const import (
    ABBA_STEP_MARGIN,
    MAX_LEVEL,
    RUNNING_MODE_LEVEL,
    RUNNING_MODE_TEMPERATURE,
)
from tests.test_coordinator import create_mock_coordinator

SLEEP = "custom_components.diesel_heater.coordinator.asyncio.sleep"


class FakeAbbaHeater:
    """Stand-in for ``_send_command`` on an ABBA controller.

    Every write is followed by one status reply (``needs_post_status``). A step
    becomes visible ``lag`` replies after the step's own reply.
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
        level_after_mode_change: int = 3,
    ) -> None:
        self.coordinator = coordinator
        self.actual = level
        self.reported = level
        self.lag = lag
        self.maximum = maximum
        self.responsive = responsive
        self.level_after_mode_change = level_after_mode_change
        self.pending = 0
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
        self.coordinator.data["set_level"] = self.reported

    async def send(self, command: int, argument: int) -> bool:
        self.commands.append((command, argument))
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


@pytest.mark.asyncio
@pytest.mark.parametrize(("start", "target", "direction"), [(3, 6, 1), (6, 4, -1), (1, 6, 1), (6, 1, -1)])
async def test_level_reaches_target_with_one_step_per_level(start, target, direction):
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=start)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(target) is True

    assert heater.steps == [(5, direction)] * abs(target - start)
    assert coordinator.data["set_level"] == target
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_level_waits_for_delayed_status_instead_of_overshooting():
    """A value that appears only in the second reply must not trigger extra steps."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, lag=1)

    with patch(SLEEP, AsyncMock()) as sleep_mock:
        assert await coordinator.async_set_level(5) is True

    assert heater.commands == [(5, 1), (1, 0), (5, 1), (1, 0)]
    assert sleep_mock.await_count == 2


@pytest.mark.asyncio
async def test_level_already_reported_sends_nothing():
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=4)

    assert await coordinator.async_set_level(4) is True

    assert heater.commands == []


@pytest.mark.asyncio
async def test_level_request_is_clamped_to_six():
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(MAX_LEVEL) is True

    assert heater.steps == [(5, 1)] * 3


@pytest.mark.asyncio
async def test_level_stops_at_controller_limit_after_margin():
    """A controller that tops out early gets distance + margin steps, no more."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, maximum=4)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(6) is False

    assert len(heater.steps) == 3 + ABBA_STEP_MARGIN
    assert coordinator.data["set_level"] == 4


@pytest.mark.asyncio
async def test_level_gives_up_when_controller_ignores_steps():
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(coordinator, level=3, responsive=False)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(5) is False

    assert len(heater.steps) == 2 + ABBA_STEP_MARGIN
    assert coordinator.data["set_level"] == 3
    assert any("did not reach" in str(c.args[0]) for c in coordinator._logger.warning.call_args_list)
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_level_stops_when_step_is_not_acknowledged():
    coordinator = create_mock_coordinator()
    FakeAbbaHeater(coordinator, level=3)
    coordinator._send_command = AsyncMock(return_value=False)

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(6) is False

    coordinator._send_command.assert_awaited_once_with(5, 1)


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
async def test_level_switches_to_level_mode_and_rereads_before_stepping():
    """Temperature -> Level lets the controller pick a level; it is read, not assumed."""
    coordinator = create_mock_coordinator()
    heater = FakeAbbaHeater(
        coordinator, level=15, mode=RUNNING_MODE_TEMPERATURE, level_after_mode_change=3
    )

    with patch(SLEEP, AsyncMock()):
        assert await coordinator.async_set_level(5) is True

    assert heater.commands == [(2, RUNNING_MODE_LEVEL), (1, 0), (5, 1), (5, 1)]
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
