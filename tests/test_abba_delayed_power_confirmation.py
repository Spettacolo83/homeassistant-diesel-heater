"""ABBA power toggle: delayed status confirmation without a second toggle (#236)."""

from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from custom_components.diesel_heater.const import RUNNING_STEP_COOLDOWN
from tests.test_coordinator import create_mock_coordinator


def _connected(coordinator) -> None:
    coordinator._client = MagicMock()
    coordinator._client.is_connected = True


@pytest.mark.asyncio
async def test_confirm_abba_power_read_only_succeeds_on_third_poll() -> None:
    coordinator = create_mock_coordinator()
    _connected(coordinator)
    coordinator._protocol_mode = 5
    coordinator.data["running_state"] = 0
    coordinator.data["running_step"] = 0
    poll = 0

    async def status_read(cmd: int, arg: int, timeout: float = 5.0, max_retries: int = 1) -> bool:
        nonlocal poll
        assert cmd == 1 and arg == 0
        poll += 1
        if poll >= 3:
            coordinator.data["running_state"] = 1
        return poll >= 3

    coordinator._send_command_unlocked = AsyncMock(side_effect=status_read)

    with patch("asyncio.sleep", new=AsyncMock()):
        assert await coordinator._confirm_abba_power_read_only(True) is True

    assert poll == 3
    assert coordinator._send_command_unlocked.await_args_list == [call(1, 0, timeout=2.0)] * 3


@pytest.mark.asyncio
async def test_confirm_abba_power_read_only_never_resends_toggle() -> None:
    coordinator = create_mock_coordinator()
    _connected(coordinator)
    coordinator._protocol_mode = 5
    coordinator.data.update({"running_state": 0, "running_step": 0})
    coordinator._send_command_unlocked = AsyncMock(return_value=False)

    with patch("asyncio.sleep", new=AsyncMock()):
        assert await coordinator._confirm_abba_power_read_only(True) is False

    assert all(c.args[0] == 1 for c in coordinator._send_command_unlocked.await_args_list)
    assert len(coordinator._send_command_unlocked.await_args_list) == 4


@pytest.mark.asyncio
async def test_abba_power_confirmed_cooldown_counts_as_off() -> None:
    coordinator = create_mock_coordinator()
    coordinator._protocol_mode = 5
    coordinator.data.update({"running_state": 1, "running_step": RUNNING_STEP_COOLDOWN})
    assert coordinator._abba_power_confirmed(False) is True
    assert coordinator._abba_power_confirmed(True) is False


@pytest.mark.asyncio
async def test_set_abba_power_delayed_on_after_toggle_timeout() -> None:
    coordinator = create_mock_coordinator()
    _connected(coordinator)
    coordinator._protocol_mode = 5
    coordinator.data.update({"running_state": 0, "running_step": 0})
    coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, 0x00))
    calls: list[tuple[int, int]] = []

    async def send(cmd: int, arg: int, timeout: float = 5.0, max_retries: int = 1) -> bool:
        calls.append((cmd, arg))
        if (cmd, arg) == (1, 0) and len(calls) > 2:
            coordinator.data["running_state"] = 1
            coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, 0x01))
            return True
        if (cmd, arg) == (3, 1):
            return False
        return (cmd, arg) == (1, 0)

    coordinator._send_command_unlocked = AsyncMock(side_effect=send)

    with patch("asyncio.sleep", new=AsyncMock()):
        assert await coordinator._set_abba_power(True) is True

    assert (3, 1) in calls
    assert calls.count((3, 1)) == 1


@pytest.mark.asyncio
async def test_set_abba_power_delayed_off_without_second_toggle() -> None:
    coordinator = create_mock_coordinator()
    _connected(coordinator)
    coordinator._protocol_mode = 5
    coordinator.data.update({"running_state": 1, "running_step": 0})
    coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, 0x01))
    calls: list[tuple[int, int]] = []

    async def send(cmd: int, arg: int, timeout: float = 5.0, max_retries: int = 1) -> bool:
        calls.append((cmd, arg))
        if (cmd, arg) == (1, 0) and len([c for c in calls if c == (1, 0)]) >= 2:
            coordinator.data["running_state"] = 0
            coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, 0x00))
            return True
        if (cmd, arg) == (3, 0):
            return False
        return (cmd, arg) == (1, 0)

    coordinator._send_command_unlocked = AsyncMock(side_effect=send)
    coordinator._burnoff.ha_power_off = False

    with patch("asyncio.sleep", new=AsyncMock()):
        assert await coordinator._set_abba_power(False) is True

    assert calls.count((3, 0)) == 1


@pytest.mark.asyncio
async def test_confirm_abba_power_aborts_when_protocol_changes() -> None:
    coordinator = create_mock_coordinator()
    _connected(coordinator)
    coordinator._protocol_mode = 5
    coordinator._send_command_unlocked = AsyncMock(return_value=True)

    async def flip_protocol(*_args: object) -> None:
        coordinator._protocol_mode = 2

    with patch("asyncio.sleep", new=AsyncMock(side_effect=flip_protocol)):
        assert await coordinator._confirm_abba_power_read_only(True) is False
