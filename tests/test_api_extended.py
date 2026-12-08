"""Extended tests for API module - covering untested functionality."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.schellenberg_usb.api import (
    SchellenbergProtocol,
    SchellenbergUsbApi,
)
from custom_components.schellenberg_usb.const import (
    CMD_DOWN,
    CMD_STOP,
    CMD_UP,
    HEARTBEAT_TRAFFIC_WINDOW,
)

_API_LOGGER = "custom_components.schellenberg_usb.api"


def _acking_transport(hass: HomeAssistant, api: SchellenbergUsbApi) -> MagicMock:
    """Return a transport whose stick confirms every frame with t0."""
    transport = MagicMock()
    transport.is_closing = MagicMock(return_value=False)
    transport.write.side_effect = lambda _data: hass.loop.call_soon(
        api._handle_message, "t0"
    )
    return transport


_AGE_RE = re.compile(r"last_traffic_age_s=(\d+\.\d)")


@pytest.mark.asyncio
async def test_api_control_blind_up(hass: HomeAssistant) -> None:
    """Test sending up command to blind."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = _acking_transport(hass, api)
    api._transport = mock_transport

    await api.control_blind("10", CMD_UP)

    # Should send command in format: ssXX9AAZZZ
    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"ss10" in call_args
    assert CMD_UP.encode() in call_args


@pytest.mark.asyncio
async def test_api_control_blind_down(hass: HomeAssistant) -> None:
    """Test sending down command to blind."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = _acking_transport(hass, api)
    api._transport = mock_transport

    await api.control_blind("11", CMD_DOWN)

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"ss11" in call_args
    assert CMD_DOWN.encode() in call_args


@pytest.mark.asyncio
async def test_api_control_blind_stop(hass: HomeAssistant) -> None:
    """Test sending stop command to blind."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = _acking_transport(hass, api)
    api._transport = mock_transport

    await api.control_blind("12", CMD_STOP)

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"ss12" in call_args
    assert CMD_STOP.encode() in call_args


@pytest.mark.asyncio
async def test_api_control_blind_invalid_action(hass: HomeAssistant) -> None:
    """Test control blind with invalid action."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = _acking_transport(hass, api)
    api._transport = mock_transport

    await api.control_blind("10", "99")

    # Should not send command for invalid action
    mock_transport.write.assert_not_called()


@pytest.mark.asyncio
async def test_api_led_on(hass: HomeAssistant) -> None:
    """Test turning LED on."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.led_on()

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"so+" in call_args


@pytest.mark.asyncio
async def test_api_led_off(hass: HomeAssistant) -> None:
    """Test turning LED off."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.led_off()

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"so-" in call_args


@pytest.mark.asyncio
async def test_api_led_blink_valid_count(hass: HomeAssistant) -> None:
    """Test blinking LED with valid count."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.led_blink(5)

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"so5" in call_args


@pytest.mark.asyncio
async def test_api_led_blink_invalid_count(hass: HomeAssistant) -> None:
    """Test blinking LED with invalid count."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.led_blink(10)  # Invalid - should be 1-9

    # Should not send command for invalid count
    mock_transport.write.assert_not_called()


@pytest.mark.asyncio
async def test_api_set_upper_endpoint(hass: HomeAssistant) -> None:
    """Test setting upper endpoint for calibration."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.set_upper_endpoint("10")

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"ss10" in call_args


@pytest.mark.asyncio
async def test_api_set_lower_endpoint(hass: HomeAssistant) -> None:
    """Test setting lower endpoint for calibration."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.set_lower_endpoint("10")

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"ss10" in call_args


@pytest.mark.asyncio
async def test_api_manual_up(hass: HomeAssistant) -> None:
    """Test manual up command."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.manual_up("10")

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"ss10" in call_args


@pytest.mark.asyncio
async def test_api_manual_down(hass: HomeAssistant) -> None:
    """Test manual down command."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.manual_down("10")

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"ss10" in call_args


@pytest.mark.asyncio
async def test_api_allow_pairing_on_device(hass: HomeAssistant) -> None:
    """Test allowing pairing on device."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.allow_pairing_on_device("10")

    mock_transport.write.assert_called_once()
    call_args = mock_transport.write.call_args[0][0]
    assert b"ss10" in call_args


@pytest.mark.asyncio
async def test_api_echo_on(hass: HomeAssistant) -> None:
    """Test enabling echo."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.echo_on()

    mock_transport.write.assert_called_once()


@pytest.mark.asyncio
async def test_api_echo_off(hass: HomeAssistant) -> None:
    """Test disabling echo."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.echo_off()

    mock_transport.write.assert_called_once()


@pytest.mark.asyncio
async def test_api_enter_bootloader_mode(hass: HomeAssistant) -> None:
    """Test entering bootloader mode."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.enter_bootloader_mode()

    mock_transport.write.assert_called_once()


@pytest.mark.asyncio
async def test_api_enter_initial_mode(hass: HomeAssistant) -> None:
    """Test entering initial mode."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.enter_initial_mode()

    mock_transport.write.assert_called_once()


@pytest.mark.asyncio
async def test_api_reboot_stick(hass: HomeAssistant) -> None:
    """Test rebooting the stick."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    await api.reboot_stick()

    mock_transport.write.assert_called_once()


@pytest.mark.asyncio
async def test_api_register_entity(hass: HomeAssistant) -> None:
    """Test registering an entity."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    api.register_entity("device_123", "15")

    assert api._registered_devices["device_123"] == "15"


@pytest.mark.asyncio
async def test_api_properties(hass: HomeAssistant) -> None:
    """Test API properties."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    # Test initial values
    assert api.is_connected is False
    assert api.device_version is None
    assert api.device_mode is None
    assert api.hub_id is None

    # Set some values
    api._is_connected = True
    api._device_version = "RFTU_V20"
    api._device_mode = "listening"
    api._hub_id = "ABC123"

    # Test properties return correct values
    assert api.is_connected is True
    assert api.device_version == "RFTU_V20"
    assert api.device_mode == "listening"
    assert api.hub_id == "ABC123"


@pytest.mark.asyncio
async def test_api_verify_device_success(hass: HomeAssistant) -> None:
    """Test successful device verification."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    with patch("asyncio.wait_for", new_callable=AsyncMock) as mock_wait:
        mock_wait.return_value = True
        result = await api.verify_device()

    assert result is True


@pytest.mark.asyncio
async def test_api_verify_device_timeout(hass: HomeAssistant) -> None:
    """Test device verification timeout."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    with patch("asyncio.wait_for", new_callable=AsyncMock) as mock_wait:
        mock_wait.side_effect = TimeoutError()
        result = await api.verify_device()

    assert result is False


@pytest.mark.asyncio
async def test_api_verify_device_already_in_progress(hass: HomeAssistant) -> None:
    """Test device verification when already in progress."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    # Set a future that's not done
    api._verify_future = hass.loop.create_future()

    result = await api.verify_device()

    assert result is False


@pytest.mark.asyncio
async def test_api_get_device_id_success(hass: HomeAssistant) -> None:
    """Test getting device ID successfully."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    with patch("asyncio.wait_for", new_callable=AsyncMock) as mock_wait:
        mock_wait.return_value = "ABC123DEF"
        result = await api.get_device_id()

    assert result == "ABC123DEF"


@pytest.mark.asyncio
async def test_api_get_device_id_timeout(hass: HomeAssistant) -> None:
    """Test getting device ID with timeout."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    with patch("asyncio.wait_for", new_callable=AsyncMock) as mock_wait:
        mock_wait.side_effect = TimeoutError()
        result = await api.get_device_id()

    assert result is None


@pytest.mark.asyncio
async def test_api_get_device_id_already_in_progress(hass: HomeAssistant) -> None:
    """Test getting device ID when already in progress."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    # Set a future that's not done
    api._device_id_future = hass.loop.create_future()

    result = await api.get_device_id()

    assert result is None


@pytest.mark.asyncio
async def test_api_disconnect_with_retry_task(hass: HomeAssistant) -> None:
    """Test disconnect cancels retry worker and drains queue."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    api._transport = mock_transport
    api._is_connected = True

    # Populate the retry queue and create a worker task
    api._retry_queue.put_nowait("cmd_to_cancel")
    api._retry_worker_task = hass.async_create_task(api._retry_worker())
    await asyncio.sleep(0)  # let task start

    await api.disconnect()

    # Retry worker task should be cancelled/done and queue should be drained
    assert api._retry_worker_task is None or api._retry_worker_task.done()
    assert api._retry_queue.qsize() == 0
    mock_transport.close.assert_called_once()


@pytest.mark.asyncio
async def test_api_update_connection_status(hass: HomeAssistant) -> None:
    """Test updating connection status."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    # Mock the signal dispatcher
    with patch(
        "custom_components.schellenberg_usb.api.async_dispatcher_send"
    ) as mock_send:
        api.update_connection_status(True)

        assert api._is_connected is True
        mock_send.assert_called_once()


@pytest.mark.asyncio
async def test_api_initialize_next_device_enum_no_wraparound_at_limit(
    hass: HomeAssistant,
) -> None:
    """A high-numbered occupied slot does not force a wrap — lowest free slot wins.

    With only 0xFF registered, slots 0x10–0xFE are still free, so the allocator
    returns "10" (lowest free), NOT a value past 0xFF.  This proves the old
    max+1 logic is gone: no silent reuse of live enums via wraparound.
    """
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    # Register a single device at the highest possible enum
    api.register_entity("device_1", "FF")

    result = api.initialize_next_device_enum()

    # Lowest free slot is 0x10 — not wrapping past 0xFF
    assert result == "10"


@pytest.mark.asyncio
async def test_api_initialize_next_device_enum_with_invalid_enum(
    hass: HomeAssistant,
) -> None:
    """Test enum calculation with invalid enum value."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    # Add a device with invalid enum
    api._registered_devices["device_1"] = "INVALID"

    result = api.initialize_next_device_enum()

    # Should still return starting value
    assert result == "10"


def test_protocol_initialization() -> None:
    """Test protocol initialization."""
    callback = MagicMock()
    api = MagicMock()

    protocol = SchellenbergProtocol(callback, api)

    assert protocol.message_callback == callback
    assert protocol.api == api
    assert protocol.buffer == ""
    assert protocol.transport is None


def test_protocol_connection_made() -> None:
    """Test protocol connection made."""
    callback = MagicMock()
    api = MagicMock()
    protocol = SchellenbergProtocol(callback, api)

    transport = MagicMock()
    protocol.connection_made(transport)

    assert protocol.transport == transport


def test_protocol_data_received_single_message() -> None:
    """Test protocol receives single message."""
    callback = MagicMock()
    api = MagicMock()
    protocol = SchellenbergProtocol(callback, api)

    protocol.data_received(b"test_message\n")

    callback.assert_called_once_with("test_message")


def test_protocol_data_received_multiple_messages() -> None:
    """Test protocol receives multiple messages."""
    callback = MagicMock()
    api = MagicMock()
    protocol = SchellenbergProtocol(callback, api)

    protocol.data_received(b"message1\nmessage2\nmessage3\n")

    assert callback.call_count == 3
    callback.assert_any_call("message1")
    callback.assert_any_call("message2")
    callback.assert_any_call("message3")


def test_protocol_data_received_incomplete_message() -> None:
    """Test protocol buffers incomplete message."""
    callback = MagicMock()
    api = MagicMock()
    protocol = SchellenbergProtocol(callback, api)

    protocol.data_received(b"incomplete")

    # Should not call callback yet
    callback.assert_not_called()
    assert protocol.buffer == "incomplete"

    # Send rest of message
    protocol.data_received(b"_message\n")

    callback.assert_called_once_with("incomplete_message")


def test_protocol_data_received_empty_lines() -> None:
    """Test protocol ignores empty lines."""
    callback = MagicMock()
    api = MagicMock()
    protocol = SchellenbergProtocol(callback, api)

    protocol.data_received(b"\n\nmessage\n\n")

    # Should only call callback for non-empty message
    callback.assert_called_once_with("message")


def test_protocol_connection_lost() -> None:
    """Test protocol connection lost."""
    callback = MagicMock()
    api = MagicMock()
    protocol = SchellenbergProtocol(callback, api)

    protocol.connection_lost(None)

    api.update_connection_status.assert_called_once_with(False)


def test_protocol_connection_lost_with_exception() -> None:
    """Test protocol connection lost with exception."""
    callback = MagicMock()
    api = MagicMock()
    protocol = SchellenbergProtocol(callback, api)

    exc = Exception("Connection error")
    protocol.connection_lost(exc)

    api.update_connection_status.assert_called_once_with(False)


def _loss_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the 'connection lost' WARNING records from the api logger."""
    return [
        r
        for r in caplog.records
        if r.name == _API_LOGGER and "Serial port connection lost" in r.getMessage()
    ]


def _parsed_age(message: str) -> float:
    """Extract the last_traffic_age_s value from a connection-lost message."""
    match = _AGE_RE.search(message)
    assert match is not None, message
    return float(match.group(1))


_PINNED_LOOP_TIME = 100_000.0


@pytest.fixture
def pinned_loop_clock(hass: HomeAssistant) -> Iterator[None]:
    """Pin hass.loop.time() so clock-relative offsets stay positive.

    hass.loop.time() is monotonic uptime; on a freshly booted machine a
    "now minus N seconds" stamp can go negative, which the age helper reads
    as the 'no traffic yet' sentinel (issue #50 test flake).
    """
    with patch.object(hass.loop, "time", return_value=_PINNED_LOOP_TIME):
        yield


@pytest.mark.asyncio
async def test_connection_lost_after_heartbeat_close_is_local(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    pinned_loop_clock: None,
) -> None:
    """Frozen-stick heartbeat close is reported as initiator=local (issue #50)."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport
    api._is_connected = True
    # Clock-relative: monotonic time can be tiny on a fresh CI runner.
    api._last_traffic_time = hass.loop.time() - HEARTBEAT_TRAFFIC_WINDOW - 10
    api._schedule_reconnect = MagicMock()  # type: ignore[method-assign]

    with (
        patch(
            "custom_components.schellenberg_usb.api.asyncio.sleep",
            new=AsyncMock(return_value=None),
        ),
        patch.object(api, "verify_device", new=AsyncMock(return_value=False)),
    ):
        await asyncio.wait_for(api._heartbeat_worker(), timeout=1.0)

    mock_transport.close.assert_called_once()
    assert api._local_close_reason == "heartbeat_frozen"

    protocol = SchellenbergProtocol(api._handle_message, api)
    with caplog.at_level(logging.WARNING, logger=_API_LOGGER):
        protocol.connection_lost(None)

    records = _loss_records(caplog)
    assert len(records) == 1
    message = records[0].getMessage()
    assert message.startswith("Serial port connection lost: None")
    assert "initiator=local" in message
    assert "cause=heartbeat_frozen" in message
    assert _parsed_age(message) >= HEARTBEAT_TRAFFIC_WINDOW + 9


@pytest.mark.asyncio
async def test_connection_lost_unexpected_is_transport(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    pinned_loop_clock: None,
) -> None:
    """A close with no local cause recorded is initiator=transport (issue #50)."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport
    api._is_connected = True
    api._last_traffic_time = hass.loop.time() - 42.0
    schedule = MagicMock()
    api._schedule_reconnect = schedule  # type: ignore[method-assign]

    protocol = SchellenbergProtocol(api._handle_message, api)
    with caplog.at_level(logging.WARNING, logger=_API_LOGGER):
        protocol.connection_lost(OSError("device disconnected"))

    records = _loss_records(caplog)
    assert len(records) == 1
    message = records[0].getMessage()
    assert message.startswith("Serial port connection lost: device disconnected (")
    assert "initiator=transport" in message
    assert "cause=unknown" in message
    assert 41.9 <= _parsed_age(message) <= 43.0

    # Recovery is unchanged by the diagnostics.
    assert api._transport is None
    assert api._is_connected is False
    schedule.assert_called_once()


@pytest.mark.asyncio
async def test_connection_lost_unknown_age_sentinel(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """With no traffic ever stamped, the age is reported as 'unknown'."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    assert api._last_traffic_time == 0.0
    api._schedule_reconnect = MagicMock()  # type: ignore[method-assign]

    protocol = SchellenbergProtocol(api._handle_message, api)
    with caplog.at_level(logging.WARNING, logger=_API_LOGGER):
        protocol.connection_lost(None)

    records = _loss_records(caplog)
    assert len(records) == 1
    message = records[0].getMessage()
    assert "last_traffic_age_s=unknown" in message
    assert "initiator=transport" in message


@pytest.mark.asyncio
async def test_connection_lost_after_disconnect_is_local(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    pinned_loop_clock: None,
) -> None:
    """disconnect() close is reported as initiator=local cause=disconnect."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    mock_transport = MagicMock()
    api._transport = mock_transport
    api._is_connected = True
    api._last_traffic_time = hass.loop.time() - 12.0

    await api.disconnect()

    mock_transport.close.assert_called_once()
    assert api._local_close_reason == "disconnect"

    protocol = SchellenbergProtocol(api._handle_message, api)
    with caplog.at_level(logging.WARNING, logger=_API_LOGGER):
        protocol.connection_lost(None)

    records = _loss_records(caplog)
    assert len(records) == 1
    message = records[0].getMessage()
    assert "initiator=local" in message
    assert "cause=disconnect" in message
    assert 11.9 <= _parsed_age(message) <= 13.0
    # disconnect() latched _closed, so no reconnect timer is armed.
    assert api._reconnect_handle is None


@pytest.mark.asyncio
async def test_connect_verify_failed_is_local_and_clears_stale_cause(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    pinned_loop_clock: None,
) -> None:
    """Stale cause is cleared on a new transport; verify-failed close is local."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    # Leftover from an earlier connection.
    api._local_close_reason = "heartbeat_frozen"
    api._last_traffic_time = hass.loop.time() - 5.0

    protocol = SchellenbergProtocol(api._handle_message, api)
    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    seen: list[str | None] = []

    async def fake_verify(*_args: object, **_kwargs: object) -> bool:
        seen.append(api._local_close_reason)
        return False

    with (
        patch(
            "serial_asyncio_fast.create_serial_connection",
            new_callable=AsyncMock,
        ) as mock_create,
        patch.object(api, "verify_device", new=fake_verify),
    ):
        mock_create.return_value = (mock_transport, protocol)
        await api.connect()

    assert seen == [None]
    mock_transport.close.assert_called_once()
    assert api._local_close_reason == "verify_failed"
    assert api._transport is None

    schedule = MagicMock()
    api._schedule_reconnect = schedule  # type: ignore[method-assign]
    with caplog.at_level(logging.WARNING, logger=_API_LOGGER):
        protocol.connection_lost(None)

    records = _loss_records(caplog)
    assert len(records) == 1
    message = records[0].getMessage()
    assert "initiator=local" in message
    assert "cause=verify_failed" in message
    schedule.assert_called_once()


@pytest.mark.asyncio
async def test_api_pair_device_already_pairing(hass: HomeAssistant) -> None:
    """Test pairing when already in progress."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    # Set a pairing future that's not done
    api._pairing_future = hass.loop.create_future()

    result = await api.pair_device_and_wait()

    assert result is None


@pytest.mark.asyncio
async def test_api_pair_device_success(hass: HomeAssistant) -> None:
    """Test successful device pairing."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")

    mock_transport = MagicMock()
    mock_transport.is_closing = MagicMock(return_value=False)
    api._transport = mock_transport

    with patch("asyncio.wait_for", new_callable=AsyncMock) as mock_wait:
        mock_wait.return_value = "device_abc123"
        result = await api.pair_device_and_wait()

    assert result == ("device_abc123", "10")
    mock_transport.write.assert_called()


@pytest.mark.asyncio
async def test_failed_connect_arms_the_next_reconnect(hass: HomeAssistant) -> None:
    """A failed open must schedule another attempt, not end reconnecting.

    Regression: _schedule_reconnect() ran while _is_connecting was still set
    and returned without arming a timer, so after one failed attempt (port
    briefly missing after a replug) the stick stayed disconnected for good.
    """
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    with patch(
        "serial_asyncio_fast.create_serial_connection",
        new_callable=AsyncMock,
        side_effect=OSError(2, "No such file or directory"),
    ):
        await api.connect()

    assert api._is_connecting is False
    assert api._reconnect_handle is not None
    assert api._reconnect_attempts == 1
    api._reconnect_handle.cancel()


@pytest.mark.asyncio
async def test_only_the_first_failed_connect_is_an_error(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Endless retries must not flood the log: one error, then debug only."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    with (
        patch(
            "serial_asyncio_fast.create_serial_connection",
            new_callable=AsyncMock,
            side_effect=OSError(2, "No such file or directory"),
        ),
        caplog.at_level(logging.DEBUG, logger=_API_LOGGER),
    ):
        for _ in range(3):
            await api.connect()
            assert api._reconnect_handle is not None
            api._reconnect_handle.cancel()
            api._reconnect_handle = None

    failures = [r for r in caplog.records if "Failed to connect" in r.getMessage()]
    assert [r.levelno for r in failures] == [
        logging.ERROR,
        logging.DEBUG,
        logging.DEBUG,
    ]
    assert api._reconnect_attempts == 3


@pytest.mark.asyncio
async def test_commands_for_several_covers_go_out_one_after_another(
    hass: HomeAssistant,
) -> None:
    """One call for four covers moved only the first one.

    The stick drops a frame written while it still transmits the previous
    one (tE). Frames now wait for the previous frame's t0.
    """
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    transport = MagicMock()
    transport.is_closing = MagicMock(return_value=False)
    api._transport = transport

    def written() -> list[str]:
        return [c.args[0].decode().strip() for c in transport.write.call_args_list]

    tasks = [
        hass.async_create_task(api.control_blind(enum, CMD_UP))
        for enum in ("14", "15", "16", "17")
    ]
    await asyncio.sleep(0)
    assert written() == [f"ss149{CMD_UP}0000"]  # only the first frame so far
    for count in range(2, 5):
        api._handle_message("t0")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert len(written()) == count
    api._handle_message("t0")
    await asyncio.gather(*tasks)
    assert written() == [f"ss{e}9{CMD_UP}0000" for e in ("14", "15", "16", "17")]


@pytest.mark.asyncio
async def test_command_is_sent_again_while_the_stick_is_busy(
    hass: HomeAssistant,
) -> None:
    """A frame the stick dropped with tE goes out again."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    acks = iter(["tE", "t0"])
    transport = MagicMock()
    transport.is_closing = MagicMock(return_value=False)
    transport.write.side_effect = lambda _data: hass.loop.call_soon(
        api._handle_message, next(acks)
    )
    api._transport = transport
    with patch("custom_components.schellenberg_usb.api.TX_BUSY_DELAY", 0):
        await api.control_blind("14", CMD_DOWN)
    assert transport.write.call_count == 2
    assert api._retry_queue.empty()  # not also re-fired by the retry queue


@pytest.mark.asyncio
async def test_command_is_dropped_when_the_stick_stays_busy(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """After TX_ATTEMPTS busy answers the command is given up and logged."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    transport = MagicMock()
    transport.is_closing = MagicMock(return_value=False)
    transport.write.side_effect = lambda _data: hass.loop.call_soon(
        api._handle_message, "tE"
    )
    api._transport = transport
    with (
        patch("custom_components.schellenberg_usb.api.TX_BUSY_DELAY", 0),
        caplog.at_level(logging.WARNING, logger=_API_LOGGER),
    ):
        await api.control_blind("14", CMD_STOP)
    assert transport.write.call_count == 3
    assert f"Stick stayed busy, command dropped: ss149{CMD_STOP}0000" in caplog.text
