"""ABBA status reports should notify entities without resetting the poll timer (#236)."""

from unittest.mock import MagicMock

from tests.test_coordinator import create_mock_coordinator
from tests.test_protocol import _make_abba_data


def test_abba_status_notifies_without_resetting_refresh_schedule() -> None:
    coordinator = create_mock_coordinator()
    coordinator._is_abba_device = True
    coordinator._protocol_mode = 5
    coordinator._protocol = coordinator._protocols[5]
    coordinator.data["connected"] = True
    coordinator.async_update_listeners = MagicMock()
    coordinator.last_update_success = False

    coordinator._parse_response(_make_abba_data(status_byte=0x01, mode_byte=0x00, gear_byte=4))

    coordinator.async_update_listeners.assert_called_once()
    coordinator.async_set_updated_data.assert_not_called()
    assert coordinator.last_update_success is True
    assert coordinator.data.get("set_level") == 4


def test_invalid_abba_frame_does_not_notify() -> None:
    coordinator = create_mock_coordinator()
    coordinator._is_abba_device = True
    coordinator._protocol_mode = 5
    coordinator._protocol = coordinator._protocols[5]
    coordinator.async_update_listeners = MagicMock()
    frame = _make_abba_data(status_byte=0x01)
    frame[0] = 0x00
    coordinator._parse_response(frame)
    coordinator.async_update_listeners.assert_not_called()
