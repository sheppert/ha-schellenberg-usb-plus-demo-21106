"""Tests for the premium tube motor pairing route (API steps and subentry flow)."""

from __future__ import annotations

import asyncio
import contextlib
from types import MappingProxyType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.schellenberg_usb.api import SchellenbergUsbApi
from custom_components.schellenberg_usb.config_flow import (
    SchellenbergPairingSubentryFlow,
)
from custom_components.schellenberg_usb.const import (
    CONF_BIDIRECTIONAL,
    CONF_DEVICE_ID,
    CONF_MOTOR_MODEL,
    CONF_MOTOR_TYPE,
    CONF_SERIAL_PORT,
    DOMAIN,
    MOTOR_TYPE_PREMIUM_TUBE,
    SUBENTRY_TYPE_BLIND,
)

MOTOR_ID = "ABC123"


def _connected_api(hass: HomeAssistant) -> SchellenbergUsbApi:
    """Return an API that behaves as if the stick were connected."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    api._transport = MagicMock()
    api._transport.is_closing.return_value = False
    api._is_connected = True
    return api


# ---------------------------------------------------------------------------
# API: enum search, teach, confirm
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_find_free_enum_skips_used_remote_and_known_enums(
    hass: HomeAssistant,
) -> None:
    """Skip registered/excluded enums, x1 enums and enums a motor answers on."""
    api = _connected_api(hass)
    api.register_entity("DEF456", "10")
    answers = {"12": "OLD999"}  # enum 12 still known to a removed motor
    api.ping_device = AsyncMock(side_effect=lambda e: answers.get(e))  # type: ignore[method-assign]

    result = await api.find_free_premium_enum(exclude={"13"})

    assert result == "14"
    pinged = [c.args[0] for c in api.ping_device.await_args_list]  # type: ignore[attr-defined]
    assert pinged == ["12", "14"]  # 10 used, 11 remote enum, 13 excluded


def _acking_api(hass: HomeAssistant, acks: list[str]) -> SchellenbergUsbApi:
    """Return a connected API whose stick answers each send with the next ack."""
    api = _connected_api(hass)
    sent: list[str] = []
    replies = iter(acks)

    async def fake_send(command: str, **_kwargs: Any) -> None:
        sent.append(command)
        hass.loop.call_soon(api._handle_message, next(replies))

    api.send_command = fake_send  # type: ignore[method-assign]
    api.sent = sent  # type: ignore[attr-defined]
    return api


@pytest.mark.asyncio
async def test_premium_teach_sends_allow_then_pings(hass: HomeAssistant) -> None:
    """Teach sends 40, waits for its t0, then pings until the motor answers."""
    api = _acking_api(hass, ["t0"])
    api.ping_device = AsyncMock(side_effect=[None, MOTOR_ID])  # type: ignore[method-assign]

    assert await api.premium_teach("12", settle=0) == MOTOR_ID
    assert api.sent == ["ss129400000"]  # type: ignore[attr-defined]
    assert api.ping_device.await_count == 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_premium_teach_resends_40_when_stick_is_busy(
    hass: HomeAssistant,
) -> None:
    """Live bug: a 40 dropped with tE must be sent again, not skipped."""
    api = _acking_api(hass, ["tE", "t0"])
    api.ping_device = AsyncMock(return_value=MOTOR_ID)  # type: ignore[method-assign]

    assert await api.premium_teach("12", settle=0) == MOTOR_ID
    assert api.sent == ["ss129400000", "ss129400000"]  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_premium_teach_gives_up_without_answer(hass: HomeAssistant) -> None:
    """Teach keeps pinging until max_wait, then returns None."""
    api = _acking_api(hass, ["t0"])

    async def silent_ping(*_args: Any, **_kwargs: Any) -> None:
        await asyncio.sleep(0.02)

    api.ping_device = AsyncMock(side_effect=silent_ping)  # type: ignore[method-assign]

    assert await api.premium_teach("12", settle=0, max_wait=0.1) is None
    assert api.ping_device.await_count >= 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_wait_learn_signal_returns_the_remote(hass: HomeAssistant) -> None:
    """A remote's 40 frame ends the wait; the frame itself is not swallowed."""
    api = _connected_api(hass)
    waiter = asyncio.create_task(api.premium_wait_learn_signal(timeout=1.0))
    await asyncio.sleep(0)
    with patch("custom_components.schellenberg_usb.api.async_dispatcher_send"):
        api._handle_message("ss21DEF4564002200CBB")
    assert await waiter == "DEF456"
    assert api._learn_signal_future is None


@pytest.mark.asyncio
async def test_wait_learn_signal_ignores_other_commands(hass: HomeAssistant) -> None:
    """Up/stop/down presses do not count as a learn signal."""
    api = _connected_api(hass)
    with patch("custom_components.schellenberg_usb.api.async_dispatcher_send"):
        waiter = asyncio.create_task(api.premium_wait_learn_signal(timeout=0.1))
        await asyncio.sleep(0)
        api._handle_message("ss21DEF4560102200CBB")
        assert await waiter is None


@pytest.mark.asyncio
async def test_wait_learn_signal_accepts_a_press_just_before(
    hass: HomeAssistant,
) -> None:
    """Live test: the remote was pressed 4 s before Next; that must still count."""
    api = _connected_api(hass)
    with patch("custom_components.schellenberg_usb.api.async_dispatcher_send"):
        api._handle_message("ss21DEF4564002200CBB")
    assert await api.premium_wait_learn_signal(timeout=0.1) == "DEF456"


@pytest.mark.asyncio
async def test_wait_learn_signal_ignores_an_old_press(hass: HomeAssistant) -> None:
    """A learn signal older than the motor's learn window is not reused."""
    api = _connected_api(hass)
    api._last_learn_signal = (hass.loop.time() - 30.0, "DEF456")
    assert await api.premium_wait_learn_signal(timeout=0.05) is None


@pytest.mark.asyncio
async def test_wait_learn_signal_counts_presses_since_pairing_was_chosen(
    hass: HomeAssistant,
) -> None:
    """A press after `since` counts even when older than the recent window."""
    api = _connected_api(hass)
    now = hass.loop.time()
    api._last_learn_signal = (now - 20.0, "DEF456")
    assert await api.premium_wait_learn_signal(timeout=0.05, since=now - 25.0) == (
        "DEF456"
    )
    # A press before pairing was chosen does not count.
    assert await api.premium_wait_learn_signal(timeout=0.05, since=now - 10.0) is None


@pytest.mark.asyncio
async def test_learn_signal_burst_keeps_its_first_frame_time(
    hass: HomeAssistant,
) -> None:
    """The ~9 repeats of one press do not move the signal time forward."""
    api = _connected_api(hass)
    with patch("custom_components.schellenberg_usb.api.async_dispatcher_send"):
        api._handle_message("ss21DEF4564002200CBB")
        first = api._last_learn_signal
        await asyncio.sleep(0.05)
        api._handle_message("ss21DEF45640022004BB")
    assert api._last_learn_signal == first


@pytest.mark.asyncio
async def test_premium_teach_times_40_from_the_remote_signal(
    hass: HomeAssistant,
) -> None:
    """When the remote's signal is already older than settle, 40 goes out at once."""
    api = _acking_api(hass, ["t0"])
    api.ping_device = AsyncMock(return_value=MOTOR_ID)  # type: ignore[method-assign]
    api._last_learn_signal = (hass.loop.time() - 5.0, "DEF456")
    start = hass.loop.time()
    assert await api.premium_teach("12", settle=1.5) == MOTOR_ID
    assert hass.loop.time() - start < 1.0


@pytest.mark.asyncio
async def test_wait_learn_signal_needs_a_connected_stick(hass: HomeAssistant) -> None:
    """Offline, the stick cannot hear the remote: report it, do not wait."""
    api = SchellenbergUsbApi(hass, "/dev/ttyUSB0")
    with pytest.raises(ConnectionError):
        await api.premium_wait_learn_signal(timeout=0.1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ping_results", "expected"),
    [([MOTOR_ID], True), ([None, None], False), (["OTHER1", "OTHER1"], False)],
)
async def test_premium_confirm_pings_after_quiet_period(
    hass: HomeAssistant, ping_results: list[str | None], expected: bool
) -> None:
    """Confirm succeeds only when the same motor answers after learn mode."""
    api = _connected_api(hass)
    api.ping_device = AsyncMock(side_effect=ping_results)  # type: ignore[method-assign]

    result = await api.premium_confirm("12", MOTOR_ID, quiet=0.01, max_wait=0.5)

    assert result is expected


@pytest.mark.asyncio
async def test_premium_confirm_waits_while_motor_is_in_learn_mode(
    hass: HomeAssistant,
) -> None:
    """Status frames during learn mode delay the confirmation ping."""
    api = _connected_api(hass)
    api.ping_device = AsyncMock(return_value=MOTOR_ID)  # type: ignore[method-assign]

    async def learn_mode_chatter() -> None:
        for _ in range(3):
            api._handle_message(f"ss0C{MOTOR_ID}1F820000B5")
            await asyncio.sleep(0.05)

    loop = asyncio.get_running_loop()
    start = loop.time()
    with patch("custom_components.schellenberg_usb.api.async_dispatcher_send"):
        chatter = asyncio.create_task(learn_mode_chatter())
        assert await api.premium_confirm("12", MOTOR_ID, quiet=0.1, max_wait=2.0)
        await chatter
    # Last frame at ~0.1 s plus 0.1 s quiet: the ping cannot come earlier.
    assert loop.time() - start >= 0.2


# ---------------------------------------------------------------------------
# Subentry flow
# ---------------------------------------------------------------------------


@pytest.fixture
def hub_entry(hass: HomeAssistant) -> ConfigEntry:
    """Create a hub entry with one existing premium blind (enum 10)."""
    entry = ConfigEntry(
        version=1,
        domain=DOMAIN,
        title="Schellenberg USB",
        data={CONF_SERIAL_PORT: "/dev/ttyUSB0"},
        options={},
        entry_id="test_premium_flow_entry",
        state=ConfigEntryState.NOT_LOADED,
        minor_version=1,
        source="test",
        unique_id=None,
        discovery_keys=MappingProxyType({}),
        subentries_data=[
            {
                "data": {CONF_DEVICE_ID: "DEF456", "device_enum": "10"},
                "subentry_type": SUBENTRY_TYPE_BLIND,
                "title": "Existing",
                "unique_id": "DEF456",
            }
        ],
    )
    hass.config_entries._entries[entry.entry_id] = entry
    return entry


@pytest.fixture
def api() -> MagicMock:
    """Return a mock API with the premium pairing operations."""
    mock = MagicMock()
    mock.find_free_premium_enum = AsyncMock(return_value="12")
    mock.premium_wait_learn_signal = AsyncMock(return_value="REMOTE")
    mock.premium_teach = AsyncMock(return_value=MOTOR_ID)
    mock.premium_confirm = AsyncMock(return_value=True)
    mock.ping_device = AsyncMock(return_value=MOTOR_ID)
    return mock


def _flow(
    hass: HomeAssistant, entry: ConfigEntry, api: MagicMock | None
) -> SchellenbergPairingSubentryFlow:
    """Return a subentry flow bound to the hub entry."""
    entry.runtime_data = api
    flow = SchellenbergPairingSubentryFlow()
    flow.hass = hass
    flow.handler = (entry.entry_id, SUBENTRY_TYPE_BLIND)
    flow.context = {"source": "user"}
    return flow


async def _finish(step: Any, result: Any) -> Any:
    """Await a progress task (if still running) and return the done result."""
    if result["type"] == FlowResultType.SHOW_PROGRESS:
        await result["progress_task"]
        result = await step(None)
    assert result["type"] == FlowResultType.SHOW_PROGRESS_DONE
    return result


async def _run_progress(step: Any) -> Any:
    """Drive a progress step from its start to the done result."""
    return await _finish(step, await step(None))


@pytest.mark.asyncio
async def test_premium_in_menu_real_ha_seam(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """The real subentry flow offers the premium route next to the others."""
    entry = MockConfigEntry(
        domain=DOMAIN, title="Schellenberg USB", data={CONF_SERIAL_PORT: "/dev/x"}
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_BLIND), context={"source": "user"}
    )
    assert result["menu_options"] == ["pair", "manual_add", "delegate", "premium"]


@pytest.mark.asyncio
async def test_model_selection_leads_to_route_menu(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """Choosing the model shows the teach/adopt menu."""
    flow = _flow(hass, hub_entry, api)
    form = await flow.async_step_premium(None)
    assert form["type"] == FlowResultType.FORM
    result = await flow.async_step_premium({CONF_MOTOR_MODEL: "21106"})
    assert result["type"] == FlowResultType.MENU
    assert result["menu_options"] == ["premium_teach", "premium_adopt"]


async def _listen(flow: SchellenbergPairingSubentryFlow) -> Any:
    """Show the remote's steps and let the background teach run to its end."""
    form = await flow.async_step_premium_instructions(None)
    assert form["type"] == FlowResultType.FORM
    assert form["step_id"] == "premium_instructions"
    assert flow._premium_teach_task is not None
    await flow._premium_teach_task
    return form


@pytest.mark.asyncio
async def test_teach_happy_path_creates_premium_blind(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hub_entry: ConfigEntry,
    api: MagicMock,
) -> None:
    """The whole teach route through Home Assistant's own flow manager.

    The mocked stick answers at once, as when the blind answered before the
    user clicked Next: the success page must still be shown.
    """
    hub_entry.runtime_data = api
    manager = hass.config_entries.subentries

    async def advance(result: Any) -> Any:
        while result["type"] == FlowResultType.SHOW_PROGRESS:
            await hass.async_block_till_done()
            result = await manager.async_configure(result["flow_id"])
        return result

    result = await manager.async_init(
        (hub_entry.entry_id, SUBENTRY_TYPE_BLIND), context={"source": "user"}
    )
    flow_id = result["flow_id"]
    result = await manager.async_configure(flow_id, {"next_step_id": "premium"})
    result = await manager.async_configure(flow_id, {CONF_MOTOR_MODEL: "21106"})
    assert result["step_id"] == "premium_route"
    result = await advance(
        await manager.async_configure(flow_id, {"next_step_id": "premium_teach"})
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "premium_instructions"
    api.find_free_premium_enum.assert_awaited_once_with({"10"})
    # Listening started with the pairing choice; the stick taught itself
    # on the remote's signal, before any click.
    await hass.async_block_till_done()
    api.premium_wait_learn_signal.assert_awaited_once()
    assert api.premium_wait_learn_signal.await_args.kwargs["since"] is not None
    api.premium_teach.assert_awaited_once_with("12")

    result = await advance(
        await manager.async_configure(flow_id, {"remote_started": True})
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "premium_success"
    # The permanence check already runs while the success page is shown.
    await hass.async_block_till_done()
    api.premium_confirm.assert_awaited_once_with("12", MOTOR_ID)

    result = await advance(await manager.async_configure(flow_id, {}))
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "premium_name"
    api.premium_confirm.assert_awaited_once()

    result = await manager.async_configure(flow_id, {"device_name": "Flur"})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Flur"
    created = [s for s in hub_entry.subentries.values() if s.data.get(CONF_DEVICE_ID)]
    assert [s.data for s in created if s.title == "Flur"] == [
        {
            CONF_DEVICE_ID: MOTOR_ID,
            "device_enum": "12",
            CONF_BIDIRECTIONAL: True,
            CONF_MOTOR_TYPE: MOTOR_TYPE_PREMIUM_TUBE,
            CONF_MOTOR_MODEL: "21106",
        }
    ]


@pytest.mark.asyncio
async def test_slow_blind_is_waited_for_after_next(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """When the blind has not answered yet, Next shows the waiting page."""
    answer: asyncio.Future[str] = hass.loop.create_future()

    async def _teach(_enum: str) -> str:
        return await answer

    api.premium_teach.side_effect = _teach
    flow = _flow(hass, hub_entry, api)
    flow._premium_enum = "12"
    await flow.async_step_premium_instructions(None)
    waiting = await flow.async_step_premium_instructions({"remote_started": True})
    assert waiting["type"] == FlowResultType.SHOW_PROGRESS
    assert waiting["step_id"] == "premium_connect"
    answer.set_result(MOTOR_ID)
    done = await _finish(flow.async_step_premium_connect, waiting)
    assert done["step_id"] == "premium_success"


@pytest.mark.asyncio
async def test_instructions_need_the_toggle(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """Without the toggle the page stays and asks to start pairing first."""
    flow = _flow(hass, hub_entry, api)
    flow._premium_enum = "12"
    await _listen(flow)
    result = await flow.async_step_premium_instructions({"remote_started": False})
    assert result["step_id"] == "premium_instructions"
    assert result["errors"] == {"base": "premium_remote_required"}
    # Re-showing the page does not start a second listener.
    api.premium_wait_learn_signal.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_learn_signal_offers_a_retry(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """Without the remote's learn signal nothing is sent and a retry is offered."""
    api.premium_wait_learn_signal.return_value = None
    flow = _flow(hass, hub_entry, api)
    flow._premium_enum = "12"
    await _listen(flow)
    done = await _run_progress(flow.async_step_premium_connect)
    assert done["step_id"] == "premium_failed"
    failed = await flow.async_step_premium_failed(None)
    assert failed["errors"] == {"base": "premium_no_learn_signal"}
    api.premium_teach.assert_not_awaited()

    retry = await flow.async_step_premium_failed({})
    assert retry["step_id"] == "premium_instructions"
    await flow._premium_teach_task
    # The retry listens afresh, ignoring presses from the failed attempt.
    assert api.premium_wait_learn_signal.await_count == 2
    assert flow._premium_listen_since is not None


@pytest.mark.asyncio
async def test_no_free_enum_aborts(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """When no enum is free the flow ends with a plain explanation."""
    api.find_free_premium_enum.return_value = None
    flow = _flow(hass, hub_entry, api)
    done = await _run_progress(flow.async_step_premium_teach)
    assert done["step_id"] == "premium_no_enum"
    result = await flow.async_step_premium_no_enum(None)
    assert result["reason"] == "premium_no_enum"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("teach", "confirm", "error"),
    [(None, True, "premium_no_answer"), (MOTOR_ID, False, "premium_not_confirmed")],
)
async def test_failures_offer_a_retry(
    hass: HomeAssistant,
    hub_entry: ConfigEntry,
    api: MagicMock,
    teach: str | None,
    confirm: bool,
    error: str,
) -> None:
    """A missing answer or confirmation shows a plain error and retries."""
    api.premium_teach.return_value = teach
    api.premium_confirm.return_value = confirm
    flow = _flow(hass, hub_entry, api)
    flow._premium_enum = "12"
    await _listen(flow)

    done = await _run_progress(flow.async_step_premium_connect)
    if teach is not None:
        assert done["step_id"] == "premium_success"
        await flow.async_step_premium_success(None)
        assert flow._premium_confirm_task is not None
        await flow._premium_confirm_task
        # Confirm already finished: Next goes straight to the result page.
        done = await flow.async_step_premium_success({})
        assert done["type"] == FlowResultType.FORM
    assert done["step_id"] == "premium_failed"

    failed = await flow.async_step_premium_failed(None)
    assert failed["errors"] == {"base": error}
    retry = await flow.async_step_premium_failed({})
    assert retry["step_id"] == "premium_instructions"


@pytest.mark.asyncio
async def test_connection_error_reports_offline_stick(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """A serial error during teach ends in the retry form naming the stick."""
    api.premium_teach.side_effect = ConnectionError
    flow = _flow(hass, hub_entry, api)
    flow._premium_enum = "12"
    with contextlib.suppress(ConnectionError):
        await _listen(flow)
    done = await _run_progress(flow.async_step_premium_connect)
    assert done["step_id"] == "premium_failed"
    failed = await flow.async_step_premium_failed(None)
    assert failed["errors"] == {"base": "premium_stick_offline"}


@pytest.mark.asyncio
async def test_closing_the_dialog_stops_listening(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """Nothing is sent after the user closed the pairing dialog."""

    async def _never(**_: Any) -> None:
        await asyncio.Event().wait()

    api.premium_wait_learn_signal.side_effect = _never
    flow = _flow(hass, hub_entry, api)
    flow._premium_enum = "12"
    await flow.async_step_premium_instructions(None)
    task = flow._premium_teach_task
    assert task is not None
    assert not task.done()
    flow.async_remove()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert task.cancelled()
    api.premium_teach.assert_not_awaited()


@pytest.mark.asyncio
async def test_offline_stick_during_prepare_aborts_with_offline_reason(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """An offline stick must not be reported as "no free address"."""
    api.find_free_premium_enum.side_effect = ConnectionError
    flow = _flow(hass, hub_entry, api)
    done = await _run_progress(flow.async_step_premium_teach)
    assert done["step_id"] == "premium_offline"
    result = await flow.async_step_premium_offline(None)
    assert result["reason"] == "premium_stick_offline"


@pytest.mark.asyncio
async def test_adopt_with_offline_stick_says_so(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """Live bug: a dropped ping showed "no blind answered" instead of offline."""
    api.ping_device.side_effect = ConnectionError
    flow = _flow(hass, hub_entry, api)
    result = await flow.async_step_premium_adopt({"device_enum": "12"})
    assert result["errors"] == {"base": "premium_stick_offline"}


@pytest.mark.asyncio
async def test_answer_from_configured_motor_aborts(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """A motor that already has a blind is not added twice."""
    api.premium_teach.return_value = "DEF456"
    flow = _flow(hass, hub_entry, api)
    flow._premium_enum = "12"
    await _listen(flow)
    done = await _run_progress(flow.async_step_premium_connect)
    assert done["step_id"] == "premium_duplicate"
    result = await flow.async_step_premium_duplicate(None)
    assert result["reason"] == "premium_already_configured"


@pytest.mark.asyncio
async def test_hub_not_loaded_aborts(
    hass: HomeAssistant, hub_entry: ConfigEntry
) -> None:
    """Without a loaded hub the route aborts instead of crashing."""
    flow = _flow(hass, hub_entry, None)
    result = await flow.async_step_premium_teach(None)
    assert result["reason"] == "pairing_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("user_enum", "ping", "error"),
    [
        ("1", MOTOR_ID, {"device_enum": "invalid_enum_format"}),
        ("10", MOTOR_ID, {"device_enum": "duplicate_enum"}),
        ("12", None, {"base": "premium_adopt_no_answer"}),
    ],
)
async def test_adopt_validation(
    hass: HomeAssistant,
    hub_entry: ConfigEntry,
    api: MagicMock,
    user_enum: str,
    ping: str | None,
    error: dict[str, str],
) -> None:
    """Adopt rejects bad, used and silent enums."""
    api.ping_device.return_value = ping
    flow = _flow(hass, hub_entry, api)
    result = await flow.async_step_premium_adopt({"device_enum": user_enum})
    assert result["errors"] == error


@pytest.mark.asyncio
async def test_adopt_success_creates_blind(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """A motor answering on the given enum is added without teaching."""
    flow = _flow(hass, hub_entry, api)
    form = await flow.async_step_premium_adopt({"device_enum": "1c"})
    assert form["step_id"] == "premium_name"
    api.ping_device.assert_awaited_once_with("1C")
    api.premium_teach.assert_not_awaited()
    result = await flow.async_step_premium_name({})
    assert result["data"]["device_enum"] == "1C"
    assert result["title"] == "Blind 1C"


@pytest.mark.asyncio
async def test_adopt_of_configured_motor_aborts(
    hass: HomeAssistant, hub_entry: ConfigEntry, api: MagicMock
) -> None:
    """Adopting a motor that already has a blind aborts."""
    api.ping_device.return_value = "DEF456"
    flow = _flow(hass, hub_entry, api)
    result = await flow.async_step_premium_adopt({"device_enum": "12"})
    assert result["reason"] == "premium_already_configured"


# ---------------------------------------------------------------------------
# Reconfigure: menu and connection check
# ---------------------------------------------------------------------------


def _reconfigure_flow(
    hass: HomeAssistant, api: MagicMock | None, motor_type: str | None
) -> SchellenbergPairingSubentryFlow:
    """Return a reconfigure flow for a single blind (premium or not)."""
    data: dict[str, Any] = {CONF_DEVICE_ID: MOTOR_ID, "device_enum": "12"}
    if motor_type is not None:
        data[CONF_MOTOR_TYPE] = motor_type
    entry = ConfigEntry(
        version=1,
        domain=DOMAIN,
        title="Schellenberg USB",
        data={CONF_SERIAL_PORT: "/dev/ttyUSB0"},
        options={},
        entry_id="test_premium_reconfigure_entry",
        state=ConfigEntryState.NOT_LOADED,
        minor_version=1,
        source="test",
        unique_id=None,
        discovery_keys=MappingProxyType({}),
        subentries_data=[
            {
                "data": data,
                "subentry_type": SUBENTRY_TYPE_BLIND,
                "title": "Flur",
                "unique_id": MOTOR_ID,
            }
        ],
    )
    hass.config_entries._entries[entry.entry_id] = entry
    entry.runtime_data = api
    flow = SchellenbergPairingSubentryFlow()
    flow.hass = hass
    flow.handler = (entry.entry_id, SUBENTRY_TYPE_BLIND)
    flow.context = {
        "source": "reconfigure",
        "subentry_id": next(iter(entry.subentries)),
    }
    return flow


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("motor_type", "options"),
    [
        (MOTOR_TYPE_PREMIUM_TUBE, ["calibrate", "premium_check"]),
        (None, ["calibrate", "bind_remote"]),
    ],
)
async def test_reconfigure_menu_per_motor_type(
    hass: HomeAssistant, api: MagicMock, motor_type: str | None, options: list[str]
) -> None:
    """Premium blinds get the connection check; others keep remote binding."""
    flow = _reconfigure_flow(hass, api, motor_type)
    result = await flow.async_step_reconfigure(None)
    assert result["menu_options"] == options


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ping", "reason"),
    [
        (MOTOR_ID, "premium_reachable"),
        (None, "premium_unreachable"),
        ("OTHER1", "premium_wrong_motor"),
    ],
)
async def test_connection_check_reports_plain_result(
    hass: HomeAssistant, api: MagicMock, ping: str | None, reason: str
) -> None:
    """The check pings the blind's enum and ends with a plain message."""
    api.ping_device.return_value = ping
    flow = _reconfigure_flow(hass, api, MOTOR_TYPE_PREMIUM_TUBE)
    done = await _run_progress(flow.async_step_premium_check)
    assert done["step_id"] == "premium_check_result"
    api.ping_device.assert_awaited_once_with("12")
    result = await flow.async_step_premium_check_result(None)
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == reason
    assert result["description_placeholders"] == {"device_name": "Flur"}


@pytest.mark.asyncio
async def test_connection_check_with_offline_stick(
    hass: HomeAssistant, api: MagicMock
) -> None:
    """The check blames the offline stick, not the blind."""
    api.ping_device.side_effect = ConnectionError
    flow = _reconfigure_flow(hass, api, MOTOR_TYPE_PREMIUM_TUBE)
    await _run_progress(flow.async_step_premium_check)
    result = await flow.async_step_premium_check_result(None)
    assert result["reason"] == "premium_stick_offline"


@pytest.mark.asyncio
async def test_connection_check_without_hub(hass: HomeAssistant) -> None:
    """Without a loaded hub the check reports the blind as unreachable."""
    flow = _reconfigure_flow(hass, None, MOTOR_TYPE_PREMIUM_TUBE)
    result = await flow.async_step_premium_check(None)
    assert result["reason"] == "premium_unreachable"
