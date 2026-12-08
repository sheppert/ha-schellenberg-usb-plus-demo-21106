"""Tests for premium tube motor support ("1F" status frames and ping)."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.schellenberg_usb.api import SchellenbergUsbApi
from custom_components.schellenberg_usb.const import (
    CONF_BIDIRECTIONAL,
    CONF_MOTOR_TYPE,
    MOTOR_TYPE_PREMIUM_TUBE,
    SIGNAL_DEVICE_EVENT,
)
from custom_components.schellenberg_usb.cover import SchellenbergCover

DISPATCH = "custom_components.schellenberg_usb.api.async_dispatcher_send"
MOTOR_ID = "ABC123"


def _connected_api(hass: HomeAssistant) -> SchellenbergUsbApi:
    """Return an API that behaves as if the stick were connected."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    api._transport = MagicMock()
    api._transport.is_closing.return_value = False
    api._is_connected = True
    return api


def _premium_api(hass: HomeAssistant) -> SchellenbergUsbApi:
    """Return an API with one registered premium motor (enum 10)."""
    api = _connected_api(hass)
    api.register_entity(MOTOR_ID, "10")
    api.register_premium_device(MOTOR_ID)
    return api


def _device_events(mock_send: MagicMock, device_id: str) -> list[Any]:
    """Return the commands dispatched to one device."""
    signal = f"{SIGNAL_DEVICE_EVENT}_{device_id}"
    return [c.args[2] for c in mock_send.call_args_list if c.args[1] == signal]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        ("ss0AABC1231F820100B5", "01"),  # moving up
        ("ss0AABC1231F820200B5", "02"),  # moving down
        ("ss0AABC1231F820000B5", "00"),  # stopped
    ],
)
async def test_premium_status_frames_translate_to_generic_codes(
    hass: HomeAssistant, frame: str, expected: str
) -> None:
    """Status frames of a premium motor become the generic 00/01/02 events."""
    api = _premium_api(hass)
    with patch(DISPATCH) as mock_send:
        api._handle_message(frame)
    assert _device_events(mock_send, MOTOR_ID) == [expected]


@pytest.mark.asyncio
async def test_premium_status_frame_matches_on_id_regardless_of_enum(
    hass: HomeAssistant,
) -> None:
    """The motor reports under its own status enum, not the stick's enum."""
    api = _premium_api(hass)
    with patch(DISPATCH) as mock_send:
        api._handle_message("ss08ABC1231F820200B5")
    assert _device_events(mock_send, MOTOR_ID) == ["02"]


@pytest.mark.asyncio
async def test_premium_unknown_kind_is_ignored(hass: HomeAssistant) -> None:
    """Other 1F kinds from a premium motor do not reach the cover."""
    api = _premium_api(hass)
    with patch(DISPATCH) as mock_send:
        api._handle_message("ss0AABC1231F110000B5")
        api._handle_message("ss0AABC1231F820700B5")
    assert _device_events(mock_send, MOTOR_ID) == []


@pytest.mark.asyncio
async def test_1f_frame_of_non_premium_device_is_unchanged(
    hass: HomeAssistant,
) -> None:
    """Isolation: a registered non-premium device keeps the generic path."""
    api = _connected_api(hass)
    api.register_entity(MOTOR_ID, "10")
    with patch(DISPATCH) as mock_send:
        api._handle_message("ss0AABC1231F820100B5")
    assert _device_events(mock_send, MOTOR_ID) == ["1F"]


@pytest.mark.asyncio
async def test_ping_reply_without_pending_ping_is_unchanged(
    hass: HomeAssistant,
) -> None:
    """Isolation: an FE frame is only consumed while a ping is pending."""
    api = _connected_api(hass)
    api.register_entity(MOTOR_ID, "10")
    with patch(DISPATCH) as mock_send:
        api._handle_message("ss1AABC1231FFEBA00B7")
    assert _device_events(mock_send, MOTOR_ID) == ["1F"]


def _reply_after_send(api: SchellenbergUsbApi, reply: str | None) -> AsyncMock:
    """Mock send_command; confirm the transmission and feed `reply` back."""

    async def _send(command: str, **_: Any) -> None:
        loop = asyncio.get_running_loop()
        loop.call_soon(api._handle_message, "t0")
        if reply is not None:
            loop.call_soon(api._handle_message, reply)

    return AsyncMock(side_effect=_send)


@pytest.mark.asyncio
async def test_ping_returns_replying_motor(hass: HomeAssistant) -> None:
    """A ping on enum 10 resolves with the motor replying under enum 1x."""
    api = _connected_api(hass)
    api.send_command = _reply_after_send(api, "ss1AABC1231FFEBA00B7")  # type: ignore[method-assign]
    with patch(DISPATCH) as mock_send:
        result = await api.ping_device("10")
    assert result == MOTOR_ID
    api.send_command.assert_awaited_once_with("ss1091F0200", track_retry=False)  # type: ignore[attr-defined]
    assert _device_events(mock_send, MOTOR_ID) == []  # reply consumed
    assert api._ping_future is None


@pytest.mark.asyncio
async def test_ping_ignores_reply_for_other_enum(hass: HomeAssistant) -> None:
    """A reply whose high nibble does not match the ping enum is not ours."""
    api = _connected_api(hass)
    api.send_command = _reply_after_send(api, "ss2AABC1231FFEBA00B7")  # type: ignore[method-assign]
    with patch(DISPATCH):
        result = await api.ping_device("10", timeout=0.05)
    assert result is None


@pytest.mark.asyncio
async def test_ping_times_out_without_reply(hass: HomeAssistant) -> None:
    """No motor answers on an enum nobody learned."""
    api = _connected_api(hass)
    api.send_command = _reply_after_send(api, None)  # type: ignore[method-assign]
    assert await api.ping_device("20", timeout=0.05) is None
    assert api._ping_future is None


@pytest.mark.asyncio
async def test_ping_raises_when_stick_is_offline(hass: HomeAssistant) -> None:
    """A ping that cannot be sent must not look like "no motor answered"."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    with pytest.raises(ConnectionError):
        await api.ping_device("12", timeout=0.05)
    assert api._ping_future is None


@pytest.mark.asyncio
async def test_find_free_enum_does_not_take_enums_while_offline(
    hass: HomeAssistant,
) -> None:
    """Offline, no enum is reported as free: a silent motor may still know it."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    with pytest.raises(ConnectionError):
        await api.find_free_premium_enum()


@pytest.mark.asyncio
async def test_remove_known_device_clears_premium_marker(
    hass: HomeAssistant,
) -> None:
    """A removed premium motor falls back to the generic path."""
    api = _premium_api(hass)
    api.remove_known_device(MOTOR_ID)
    api.register_entity(MOTOR_ID, "10")
    with patch(DISPATCH) as mock_send:
        api._handle_message("ss0AABC1231F820100B5")
    assert _device_events(mock_send, MOTOR_ID) == ["1F"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("motor_type", "registered"),
    [(MOTOR_TYPE_PREMIUM_TUBE, True), (None, False)],
)
async def test_cover_registers_premium_marker_only_for_premium(
    hass: HomeAssistant, motor_type: str | None, registered: bool
) -> None:
    """Only covers of premium motors register the premium marker."""
    api = MagicMock(spec=SchellenbergUsbApi)
    api.hass = hass
    data: dict[str, Any] = {CONF_BIDIRECTIONAL: True}
    if motor_type is not None:
        data[CONF_MOTOR_TYPE] = motor_type
    cover = SchellenbergCover(
        api=api,
        device_id=MOTOR_ID,
        device_enum="10",
        device_name="Test Cover",
        device_data=data,
    )
    cover.hass = hass
    with (
        patch.object(cover, "async_get_last_state", return_value=None),
        patch("custom_components.schellenberg_usb.cover.async_dispatcher_connect"),
        patch.object(cover, "async_write_ha_state"),
    ):
        await cover.async_added_to_hass()
    assert api.register_premium_device.called is registered


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("motor_type", "position", "is_closed"),
    [(MOTOR_TYPE_PREMIUM_TUBE, None, None), (None, 0, True)],
)
async def test_new_premium_blind_starts_with_unknown_position(
    hass: HomeAssistant,
    motor_type: str | None,
    position: int | None,
    is_closed: bool | None,
) -> None:
    """A new premium blind is not assumed closed; other motors keep the old default.

    Live test: an open blind showed as closed, so HA only offered "open".
    """
    api = MagicMock(spec=SchellenbergUsbApi)
    api.hass = hass
    data: dict[str, Any] = {CONF_BIDIRECTIONAL: True}
    if motor_type is not None:
        data[CONF_MOTOR_TYPE] = motor_type
    cover = SchellenbergCover(
        api=api,
        device_id=MOTOR_ID,
        device_enum="10",
        device_name="Test Cover",
        device_data=data,
    )
    cover.hass = hass
    with (
        patch.object(cover, "async_get_last_state", return_value=None),
        patch("custom_components.schellenberg_usb.cover.async_dispatcher_connect"),
        patch.object(cover, "async_write_ha_state"),
    ):
        await cover.async_added_to_hass()
    assert cover.current_cover_position == position
    assert cover.is_closed is is_closed
