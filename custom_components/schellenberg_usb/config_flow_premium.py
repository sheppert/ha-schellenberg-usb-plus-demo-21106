"""Pairing route for premium tube motors (Funk-Rollladenmotor PREMIUM).

The motor is put into learn mode with a remote it already knows (learn pin in
the battery compartment, then Stop). The stick listens for that remote's
learn signal from the moment the user chose to pair, and right after it sends
allow-pairing (40) and pings the motor, without waiting for a click: the
motor accepts a new sender only for about 10 seconds, like with the Smart
Friends Box. Only a motor that learned the stick answers, so the ping both
identifies the motor and proves the pairing. A second ping after the learn
mode has ended confirms the motor kept the stick.

All steps live in their own namespace (step ids "premium*") and are only
reachable from the dedicated menu entry, so the other pairing routes are
untouched.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import ConfigSubentryFlow, SubentryFlowResult
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_BIDIRECTIONAL,
    CONF_DEVICE_ID,
    CONF_MOTOR_MODEL,
    CONF_MOTOR_TYPE,
    MOTOR_TYPE_PREMIUM_TUBE,
    PREMIUM_TUBE_MODELS,
    SUBENTRY_TYPE_BLIND,
)

if TYPE_CHECKING:
    from .api import SchellenbergUsbApi

_LOGGER = logging.getLogger(__name__)

CONF_REMOTE_STARTED = "remote_started"


class PremiumTubeSubentryFlow(ConfigSubentryFlow):
    """Subentry flow steps for premium tube motors."""

    def __init__(self) -> None:
        """Initialize the premium pairing state."""
        super().__init__()
        self._premium_model: str = PREMIUM_TUBE_MODELS[0]
        self._premium_enum: str | None = None
        self._premium_motor_id: str | None = None
        self._premium_task: asyncio.Task[Any] | None = None
        self._premium_error: str = "premium_no_answer"
        self._premium_offline: bool = False
        # Background work that must not wait for the user's click.
        self._premium_listen_since: float | None = None
        self._premium_heard: bool = False
        self._premium_teach_task: asyncio.Task[Any] | None = None
        self._premium_confirm_task: asyncio.Task[Any] | None = None

    @callback
    def async_remove(self) -> None:
        """Stop listening and teaching when the dialog is closed."""
        for task in (self._premium_teach_task, self._premium_confirm_task):
            if task is not None and not task.done():
                task.cancel()
        super().async_remove()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _premium_api(self) -> SchellenbergUsbApi | None:
        """Return the hub API, or None while the hub is not loaded."""
        api: SchellenbergUsbApi | None = self._get_entry().runtime_data
        return api

    def _premium_blinds(self) -> list[Any]:
        """Return the blind subentries of this hub."""
        return [
            s
            for s in self._get_entry().subentries.values()
            if s.subentry_type == SUBENTRY_TYPE_BLIND
        ]

    def _premium_used_enums(self) -> set[str]:
        """Return the enums already stored in this hub's blinds."""
        return {
            str(s.data["device_enum"]).upper()
            for s in self._premium_blinds()
            if s.data.get("device_enum")
        }

    def _premium_is_configured(self, motor_id: str) -> bool:
        """Return True when the motor already has a blind in this hub."""
        return any(
            s.data.get(CONF_DEVICE_ID) == motor_id for s in self._premium_blinds()
        )

    async def _premium_listen_and_teach(
        self, api: SchellenbergUsbApi, device_enum: str, since: float
    ) -> str | None:
        """Wait for the remote's learn signal, then teach the stick at once."""
        remote_id = await api.premium_wait_learn_signal(since=since)
        if remote_id is None:
            return None
        self._premium_heard = True
        return await api.premium_teach(device_enum)

    def _premium_after_teach(self) -> str:
        """Evaluate the finished teach task and return the next step id."""
        self._premium_teach_task = None
        motor_id = self._premium_task_result()
        if motor_id is None:
            if self._premium_offline:
                self._premium_error = "premium_stick_offline"
            elif not self._premium_heard:
                self._premium_error = "premium_no_learn_signal"
            else:
                self._premium_error = "premium_no_answer"
            return "premium_failed"
        if self._premium_is_configured(motor_id):
            return "premium_duplicate"
        self._premium_motor_id = motor_id
        return "premium_success"

    def _premium_after_confirm(self) -> str:
        """Evaluate the finished confirm task and return the next step id."""
        self._premium_confirm_task = None
        if self._premium_task_result():
            return "premium_name"
        self._premium_error = (
            "premium_stick_offline"
            if self._premium_offline
            else "premium_not_confirmed"
        )
        return "premium_failed"

    async def _premium_continue(
        self,
        background: asyncio.Task[Any] | None,
        evaluate: Callable[[], str],
        waiting_step: Callable[[], Awaitable[SubentryFlowResult]],
    ) -> SubentryFlowResult:
        """Leave a form for the step after `background`.

        When the background task has already finished, go to the next step
        directly: a progress-done result here would hand the form's input to
        that next step, which would then skip its own page.
        """
        if self._premium_task is None:
            self._premium_task = background
        if self._premium_task is None or not self._premium_task.done():
            return await waiting_step()
        next_step = getattr(self, f"async_step_{evaluate()}")
        result: SubentryFlowResult = await next_step()
        return result

    def _premium_task_result(self) -> Any:
        """Return the finished task's result (None on error) and clear it."""
        task = self._premium_task
        self._premium_task = None
        if task is None:
            return None
        self._premium_offline = False
        try:
            return task.result()
        except (ConnectionError, OSError) as err:
            _LOGGER.warning("Premium pairing step failed: USB stick offline (%s)", err)
            self._premium_offline = True
            return None
        except TimeoutError:
            _LOGGER.warning("Premium pairing step failed", exc_info=True)
            return None

    # ------------------------------------------------------------------
    # Entry: model selection and route
    # ------------------------------------------------------------------

    async def async_step_premium(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose the motor model; only verified models are offered."""
        if user_input is not None:
            self._premium_model = user_input[CONF_MOTOR_MODEL]
            return await self.async_step_premium_route()
        return self.async_show_form(
            step_id="premium",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_MOTOR_MODEL, default=PREMIUM_TUBE_MODELS[0]
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=list(PREMIUM_TUBE_MODELS),
                            translation_key=CONF_MOTOR_MODEL,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
        )

    async def async_step_premium_route(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose between teaching the stick and adopting a known motor."""
        return self.async_show_menu(
            step_id="premium_route",
            menu_options=["premium_teach", "premium_adopt"],
        )

    # ------------------------------------------------------------------
    # Teach route
    # ------------------------------------------------------------------

    async def async_step_premium_teach(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Prepare: find an enum that no motor knows yet.

        Listening for the remote's learn signal starts here already.
        """
        if self._premium_task is None:
            api = self._premium_api()
            if api is None:
                return self.async_abort(reason="pairing_failed")
            self._premium_listen_since = self.hass.loop.time()
            self._premium_task = self.hass.async_create_task(
                api.find_free_premium_enum(self._premium_used_enums()),
                "premium_prepare",
            )
        if not self._premium_task.done():
            return self.async_show_progress(
                step_id="premium_teach",
                progress_action="premium_prepare",
                progress_task=self._premium_task,
            )
        self._premium_enum = self._premium_task_result()
        if self._premium_offline:
            return self.async_show_progress_done(next_step_id="premium_offline")
        if self._premium_enum is None:
            return self.async_show_progress_done(next_step_id="premium_no_enum")
        return self.async_show_progress_done(next_step_id="premium_instructions")

    async def async_step_premium_no_enum(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """No free enum left (or the stick did not respond)."""
        return self.async_abort(reason="premium_no_enum")

    async def async_step_premium_offline(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """The USB stick is not connected."""
        return self.async_abort(reason="premium_stick_offline")

    async def async_step_premium_instructions(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show the remote's steps; the stick teaches itself on the signal."""
        api = self._premium_api()
        if api is None or self._premium_enum is None:
            return self.async_abort(reason="pairing_failed")
        if self._premium_teach_task is None:
            if self._premium_listen_since is None:
                self._premium_listen_since = self.hass.loop.time()
            self._premium_heard = False
            self._premium_teach_task = self.hass.async_create_task(
                self._premium_listen_and_teach(
                    api, self._premium_enum, self._premium_listen_since
                ),
                "premium_listen_and_teach",
            )
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_REMOTE_STARTED):
                return await self._premium_continue(
                    self._premium_teach_task,
                    self._premium_after_teach,
                    self.async_step_premium_connect,
                )
            errors["base"] = "premium_remote_required"
        return self.async_show_form(
            step_id="premium_instructions",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_REMOTE_STARTED, default=False
                    ): selector.BooleanSelector(),
                }
            ),
            errors=errors,
        )

    async def async_step_premium_connect(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Wait for the background teach: learn signal, 40, motor answer."""
        if self._premium_task is None:
            if self._premium_teach_task is None:
                return self.async_abort(reason="pairing_failed")
            self._premium_task = self._premium_teach_task
        if not self._premium_task.done():
            return self.async_show_progress(
                step_id="premium_connect",
                progress_action="premium_connect",
                progress_task=self._premium_task,
            )
        return self.async_show_progress_done(next_step_id=self._premium_after_teach())

    async def async_step_premium_success(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Tell the user it worked; the permanence check already runs."""
        api = self._premium_api()
        if api is None or self._premium_enum is None or not self._premium_motor_id:
            return self.async_abort(reason="pairing_failed")
        if self._premium_confirm_task is None:
            self._premium_confirm_task = self.hass.async_create_task(
                api.premium_confirm(self._premium_enum, self._premium_motor_id),
                "premium_confirm",
            )
        if user_input is not None:
            return await self._premium_continue(
                self._premium_confirm_task,
                self._premium_after_confirm,
                self.async_step_premium_confirm,
            )
        return self.async_show_form(
            step_id="premium_success", data_schema=vol.Schema({})
        )

    async def async_step_premium_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Wait for the learn mode to end and ping again."""
        if self._premium_task is None and self._premium_confirm_task is not None:
            self._premium_task = self._premium_confirm_task
        if self._premium_task is None:
            api = self._premium_api()
            if api is None or self._premium_enum is None or not self._premium_motor_id:
                return self.async_abort(reason="pairing_failed")
            self._premium_task = self.hass.async_create_task(
                api.premium_confirm(self._premium_enum, self._premium_motor_id),
                "premium_confirm",
            )
        if not self._premium_task.done():
            return self.async_show_progress(
                step_id="premium_confirm",
                progress_action="premium_confirm",
                progress_task=self._premium_task,
            )
        return self.async_show_progress_done(next_step_id=self._premium_after_confirm())

    async def async_step_premium_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Explain the failure in plain words and offer a retry."""
        if user_input is not None:
            self._premium_listen_since = self.hass.loop.time()
            self._premium_teach_task = None
            return await self.async_step_premium_instructions()
        return self.async_show_form(
            step_id="premium_failed",
            data_schema=vol.Schema({}),
            errors={"base": self._premium_error},
        )

    async def async_step_premium_duplicate(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """The answering motor already has a blind in Home Assistant."""
        return self.async_abort(reason="premium_already_configured")

    # ------------------------------------------------------------------
    # Adopt route: motor already learned this stick earlier
    # ------------------------------------------------------------------

    async def async_step_premium_adopt(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Find a motor that already knows the stick on a given enum."""
        errors: dict[str, str] = {}
        if user_input is not None:
            device_enum = str(user_input.get("device_enum", "")).strip().upper()
            api = self._premium_api()
            if not re.fullmatch(r"[0-9A-F]{2}", device_enum):
                errors["device_enum"] = "invalid_enum_format"
            elif device_enum in self._premium_used_enums():
                errors["device_enum"] = "duplicate_enum"
            elif api is None:
                errors["base"] = "hub_not_loaded"
            else:
                try:
                    motor_id = await api.ping_device(device_enum)
                except (ConnectionError, OSError) as err:
                    _LOGGER.warning("Adopt ping not sent: USB stick offline (%s)", err)
                    errors["base"] = "premium_stick_offline"
                else:
                    if motor_id is None:
                        errors["base"] = "premium_adopt_no_answer"
                    elif self._premium_is_configured(motor_id):
                        return self.async_abort(reason="premium_already_configured")
                    else:
                        self._premium_enum = device_enum
                        self._premium_motor_id = motor_id
                        return await self.async_step_premium_name()
        return self.async_show_form(
            step_id="premium_adopt",
            data_schema=vol.Schema(
                {vol.Required("device_enum"): selector.TextSelector()}
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Reconfigure: connection check
    # ------------------------------------------------------------------

    async def async_step_premium_check(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ping the motor of this blind and report the result in plain words."""
        subentry = self._get_reconfigure_subentry()
        if self._premium_task is None:
            api = self._premium_api()
            device_enum = subentry.data.get("device_enum")
            if api is None or not device_enum:
                return self.async_abort(reason="premium_unreachable")
            self._premium_task = self.hass.async_create_task(
                api.ping_device(str(device_enum)), "premium_check"
            )
        if not self._premium_task.done():
            return self.async_show_progress(
                step_id="premium_check",
                progress_action="premium_check",
                progress_task=self._premium_task,
                description_placeholders={"device_name": subentry.title or ""},
            )
        motor_id = self._premium_task_result()
        if self._premium_offline:
            self._premium_error = "premium_stick_offline"
        elif motor_id is None:
            self._premium_error = "premium_unreachable"
        elif motor_id != subentry.data.get(CONF_DEVICE_ID):
            self._premium_error = "premium_wrong_motor"
        else:
            self._premium_error = "premium_reachable"
        return self.async_show_progress_done(next_step_id="premium_check_result")

    async def async_step_premium_check_result(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """End the check with the result message."""
        return self.async_abort(
            reason=self._premium_error,
            description_placeholders={
                "device_name": self._get_reconfigure_subentry().title or ""
            },
        )

    # ------------------------------------------------------------------
    # Finish
    # ------------------------------------------------------------------

    async def async_step_premium_name(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Name the blind and create it."""
        if not self._premium_motor_id or not self._premium_enum:
            return self.async_abort(reason="pairing_failed")
        if user_input is None:
            return self.async_show_form(
                step_id="premium_name",
                data_schema=vol.Schema(
                    {vol.Optional("device_name"): selector.TextSelector()}
                ),
                last_step=True,
            )
        device_name = user_input.get("device_name") or f"Blind {self._premium_enum}"
        _LOGGER.info(
            "Creating premium tube motor %s (model %s) on enum %s",
            self._premium_motor_id,
            self._premium_model,
            self._premium_enum,
        )
        return self.async_create_entry(
            title=device_name,
            data={
                CONF_DEVICE_ID: self._premium_motor_id,
                "device_enum": self._premium_enum,
                CONF_BIDIRECTIONAL: True,
                CONF_MOTOR_TYPE: MOTOR_TYPE_PREMIUM_TUBE,
                CONF_MOTOR_MODEL: self._premium_model,
            },
            unique_id=self._premium_motor_id,
        )
