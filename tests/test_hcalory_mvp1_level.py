"""Hcalory MVP1 relative levels and MVP2 absolute-level isolation."""

from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater import coordinator as source
from tests.test_coordinator import create_mock_coordinator
from tests.test_pr_readiness_review import hcalory_status


@pytest.mark.parametrize(
    ("target", "levels", "steps", "success"),
    [
        (3, [1, 1, 2, 3], [3, 3], True),
        (2, [4, 3, 2], [4, 4], True),
        (10, [5, 6], [3], True),
        (4, [3, 3, 3, 3], [3], False),
        (4, [0], [], False),
        (4, [255], [], False),
    ],
)
async def test_mvp1_confirms_relative_steps(target, levels, steps, success):
    heater = create_mock_coordinator()
    heater._protocol_mode = 7
    heater._protocol = source.ProtocolHcalory()
    heater._protocol.set_mvp_version(False)
    heater.data["set_level"] = 6  # Starting feedback must come from the new frame.
    heater._write_gatt = AsyncMock()
    heater.async_request_refresh = AsyncMock()
    reports = iter(levels)

    async def read(command, argument):
        assert (command, argument) == (1, 0)
        frame = hcalory_status(0x85, 0)
        frame[21:23] = bytes((2, next(reports)))
        frame[-1] = sum(frame[8:-1]) & 255
        heater._notification_data = frame
        return True

    heater._send_command = AsyncMock(side_effect=read)
    with patch.object(source.asyncio, "sleep", AsyncMock()):
        assert await heater.async_set_level(target) is success

    packets = {3: "000200010001000e0400000900000000000000000310",
               4: "000200010001000e0400000900000000000000000411"}
    assert [c.args[0].hex() for c in heater._write_gatt.await_args_list] == [packets[s] for s in steps]


async def test_mvp2_keeps_absolute_level_command():
    heater = create_mock_coordinator()
    heater._protocol_mode = 7
    heater._protocol = source.ProtocolHcalory()
    heater._protocol.set_mvp_version(True)
    heater._send_command = AsyncMock(return_value=True)
    heater.async_request_refresh = AsyncMock()

    assert await heater.async_set_level(10)
    heater._send_command.assert_awaited_once_with(5, 10)
    assert heater._protocol.build_command(5, 10, 0)[7:9] == b"\x06\x07"
