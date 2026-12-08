"""API for Schellenberg USB Stick."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from typing import Any

import serial_asyncio_fast as serial_asyncio
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import (
    CMD_ALLOW_PAIRING,
    CMD_DOWN,
    CMD_ECHO_OFF,
    CMD_ECHO_ON,
    CMD_ENTER_BOOTLOADER,
    CMD_ENTER_INITIAL,
    CMD_GET_DEVICE_ID,
    CMD_GET_PARAM_P,
    CMD_LED_BLINK_1,
    CMD_LED_BLINK_2,
    CMD_LED_BLINK_3,
    CMD_LED_BLINK_4,
    CMD_LED_BLINK_5,
    CMD_LED_BLINK_6,
    CMD_LED_BLINK_7,
    CMD_LED_BLINK_8,
    CMD_LED_BLINK_9,
    CMD_LED_OFF,
    CMD_LED_ON,
    CMD_MANUAL_DOWN,
    CMD_MANUAL_UP,
    CMD_PAIR,
    CMD_PREMIUM,
    CMD_REBOOT,
    CMD_SET_LOWER_ENDPOINT,
    CMD_SET_UPPER_ENDPOINT,
    CMD_STOP,
    CMD_TRANSMIT,
    CMD_UP,
    CMD_VERIFY,
    DELEGATION_BLINK_COUNT,
    DELEGATION_TIMEOUT,
    DEVICE_ID_TIMEOUT,
    HEARTBEAT_INTERVAL,
    HEARTBEAT_MISS_THRESHOLD,
    HEARTBEAT_TRAFFIC_WINDOW,
    LEARN_REMOTE_CAPTURE_TIMEOUT,
    LEARN_REMOTE_TIMEOUT,
    MAX_DEVICE_ENUM,
    PAIRING_DEVICE_ENUM_START,
    PAIRING_TIMEOUT,
    PREMIUM_KIND_PING_REPLY,
    PREMIUM_KIND_STATUS,
    PREMIUM_LEARN_MAX_WAIT,
    PREMIUM_LEARN_QUIET,
    PREMIUM_PING_PAYLOAD,
    PREMIUM_PING_TIMEOUT,
    PREMIUM_LEARN_SIGNAL_RECENT,
    PREMIUM_LEARN_SIGNAL_SETTLE,
    PREMIUM_REMOTE_WAIT,
    PREMIUM_TEACH_MAX_WAIT,
    PREMIUM_TX_ATTEMPTS,
    RECONNECT_BACKOFF_BASE,
    RECONNECT_BACKOFF_CAP,
    REMOTE_DEDUP_WINDOW,
    RETRY_DELAY,
    TX_ACK_TIMEOUT,
    TX_ATTEMPTS,
    TX_BUSY_DELAY,
    RETRY_QUEUE_CAP,
    SIGNAL_DEVICE_EVENT,
    SIGNAL_REMOTE_EVENT,
    SIGNAL_STICK_STATUS_UPDATED,
    VERIFY_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)


class DeviceLimitReached(Exception):
    """Raised when all device enum slots (0x10–0xFF) are occupied."""


class SchellenbergUsbApi:
    """Manages all communication with the Schellenberg USB stick."""

    def __init__(self, hass: HomeAssistant, port: str) -> None:
        """Initialize the Schellenberg USB API."""
        self.hass = hass
        self.port = port
        self._transport: asyncio.Transport | None = None
        self._protocol: SchellenbergProtocol | None = None
        # Channel-AGNOSTIC "known hardware id" set consumed by Gate 1 (pairing
        # guard), Gate 1.5/Gate 4 (known checks) and unknown-device warning
        # suppression — all of which key on the inbound plain device_id.
        # Deliberately NOT re-keyed to tuples: inbound frames carry a bare
        # device_id at parse time; using tuple keys here would break the
        # `device_id not in _registered_devices` pairing guard and the
        # unknown-device warning suppression (resolves review finding #3).
        # Remote entries are removed only when ALL channels of that hardware id
        # are unbound — see _is_bound_remote_id / unregister_remote.
        self._registered_devices: dict[
            str, str
        ] = {}  # Dict[device_id, device_enum] for registered entities
        # Device ids of premium tube motors. Only frames from these ids get the
        # premium "1F" decoding; every other device keeps the generic path.
        self._premium_devices: set[str] = set()
        # Pending premium ping: (reply enum high nibble, future -> motor id).
        self._ping_future: tuple[str, asyncio.Future[str]] | None = None
        self._ping_lock = asyncio.Lock()
        # Radio frames go out one at a time (see _transmit).
        self._tx_lock = asyncio.Lock()
        # Loop time of the last "1F" frame per device id (learn-mode detection).
        self._premium_last_frame: dict[str, float] = {}
        # Pending wait for a handheld remote's learn signal ("40") -> sender id.
        self._learn_signal_future: asyncio.Future[str] | None = None
        # Last learn signal seen: (loop time of its first frame, sender id).
        # Lets a pairing accept a remote that was pressed just before the
        # wait started, and times the stick's "40" from the remote's signal.
        self._last_learn_signal: tuple[float, str] | None = None
        # Pending wait for the end of one transmission: "t0" (sent) or "tE".
        self._tx_ack_future: asyncio.Future[str] | None = None
        self._is_connecting = False
        self._pairing_future: asyncio.Future[str] | None = None
        self._stop_pairing_task: asyncio.Task[None] | None = (
            None  # Track task to stop pairing
        )

        # USB stick status
        self._is_connected = False
        self._device_version: str | None = None
        self._device_mode: str | None = None  # boot, initial, or listening
        self._verify_future: asyncio.Future[bool] | None = None
        self._device_id_future: asyncio.Future[str] | None = None
        self._hub_id: str | None = None

        # Retry queue for commands that failed with "stick busy"
        self._in_flight_command: str | None = None
        self._retry_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=RETRY_QUEUE_CAP)
        self._retry_worker_task: asyncio.Task[None] | None = None

        # Heartbeat for frozen-stick detection
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._last_traffic_time: float = 0.0  # 0.0 sentinel; set on connect
        # Issue #50 diagnostics: cause of the most recent close that this
        # integration itself initiated. None means any connection_lost is
        # transport-initiated (unplug, I/O error, driver drop).
        self._local_close_reason: str | None = None

        # Reconnect backoff
        self._reconnect_attempts: int = 0
        # Stored TimerHandle so teardown can cancel a pending reconnect (CR-01).
        self._reconnect_handle: asyncio.TimerHandle | None = None
        # Teardown latch: set by disconnect(); connect() is a no-op when True (CR-01).
        self._closed: bool = False

        # Hub options (live-applied from entry.options by __init__.py)
        self._ignore_unknown: bool = False

        # Delegation pairing (Phase 14) — dedicated future for the CMD_PAIR +
        # CMD_ALLOW_PAIRING handshake; NEVER reuses _pairing_future.
        self._delegation_future: asyncio.Future[tuple[str, str]] | None = None

        # Remote coexistence (v1.3/v1.4)
        # reverse-lookup: (remote_enum, remote_id) → motor_device_id
        # Keyed on (remote_enum, remote_id) where remote_enum is the 2-char
        # channel selector from frame[2:4]. Legacy single-channel binds
        # persisted before CONF_REMOTE_ENUM existed use the slot (None, remote_id)
        # — see bound_motor_for / Gate 3 for the wildcard fallback.
        self._remote_to_motor: dict[tuple[str | None, str], str] = {}
        self._learn_remote_future: asyncio.Future[str] | None = None
        # Phase 15: raw-capture future — resolves on ANY device press regardless of
        # registration status; used by learn_remote_raw_and_wait() (D-07).
        # Returns (device_enum, device_id) tuple so callers can key on the
        # channel-distinguishing pair (v1.4 return-type ripple).
        self._learn_remote_raw_future: asyncio.Future[tuple[str, str]] | None = None
        # Phase 15 CR-01: burst-tail guard for raw learn-capture. A single
        # physical press emits a ~9-frame RF burst that all share ONE
        # incrementor. Without this guard, leftover frames of the first press
        # would resolve the SECOND capture future and falsely satisfy the D-06
        # double-press safeguard. Records the (device_enum, device_id, incrementor)
        # and loop.time() of the frame that last resolved a raw-capture future; a
        # same-key frame within REMOTE_DEDUP_WINDOW is treated as burst tail and
        # ignored. A genuine second press carries a NEW incrementor and passes.
        self._learn_remote_raw_last_key: tuple[str, str, str] | None = None
        self._learn_remote_raw_last_time: float = 0.0
        # Incrementor dedup cache: (device_enum, device_id, incrementor) → loop.time() of last seen
        self._dedup_cache: dict[tuple[str, str, str], float] = {}
        # TimerHandles for dedup quiet-period resets (keyed by (device_enum, device_id, incrementor))
        self._dedup_handles: dict[tuple[str, str, str], asyncio.TimerHandle] = {}
        # Ref-count for multi-entity registration safety (Phase 13 D-04):
        # both cover_entity (timed+bound) and event_entity call register_remote
        # for the same (remote_enum, remote_id, motor_id) tuple; unregister_remote
        # only removes the mapping when the last holder unregisters.
        # Keyed on (remote_enum, remote_id) matching _remote_to_motor.
        self._remote_ref_counts: dict[tuple[str | None, str], int] = {}

    def _is_bound_remote_id(self, device_id: str) -> bool:
        """Return True if device_id is bound as ANY remote channel.

        Scans _remote_to_motor tuple keys by the id component so that
        is_registered_motor and unregister_remote can correctly tell apart a
        plain-id motor from a device_id that is a remote channel — even when
        the legacy (None, device_id) slot is in use.
        """
        return any(rid == device_id for (_enum, rid) in self._remote_to_motor)

    def _compute_reconnect_delay(self) -> float:
        """Return next reconnect delay: truncated exponential backoff, equal jitter.

        Sequence (attempt 0..N): 5, 10, 20, 40, 80, 160, 300, 300, ...
        Each value is half fixed + half random (equal jitter).
        Caller increments _reconnect_attempts; reset to 0 on successful connect.
        """
        raw = min(
            RECONNECT_BACKOFF_BASE * (2**self._reconnect_attempts),
            RECONNECT_BACKOFF_CAP,
        )
        jitter = random.uniform(0, raw / 2)
        return raw / 2 + jitter

    def _reconnect_fire(self) -> None:
        """Fired by the TimerHandle callback; clear the handle and start connect()."""
        self._reconnect_handle = None
        self.hass.async_create_task(self.connect())

    def _connection_loss_context(self) -> str:
        """Return diagnostic key=value context for a lost serial connection.

        Diagnostic-only (issue #50): says whether this integration closed the
        port itself (``initiator=local`` plus the recorded cause) or the
        transport/OS did (``initiator=transport``), and how long it had been
        since the last serial traffic. The age comes from
        ``_last_traffic_time``, which is stamped by inbound frames and by
        tracked outbound sends, hence the key name ``last_traffic_age_s``.
        Side-effect free: it does not clear the recorded cause.
        """
        reason = self._local_close_reason
        initiator = "local" if reason is not None else "transport"
        cause = reason if reason is not None else "unknown"
        if self._last_traffic_time > 0.0:
            age = f"{self.hass.loop.time() - self._last_traffic_time:.1f}"
        else:
            age = "unknown"
        return f"initiator={initiator} cause={cause} last_traffic_age_s={age}"

    def _schedule_reconnect(self) -> None:
        """Schedule a reconnect attempt via the shared backoff helper.

        This is the single reconnect chokepoint — all reconnect sites
        (connect() failure, connection_lost, heartbeat frozen-stick branch)
        must route through here.

        No-op when:
        - _closed is True (teardown has latched; never reschedule after unload).
        - _is_connecting is True (a connect() is already in flight).
        - _reconnect_handle is not None (a reconnect is already armed; prevents
          _reconnect_attempts double-increment and fan-out — folds WR-04).

        Uses hass.loop (not asyncio.get_running_loop()) so it is safe to call
        from transport callbacks where no running loop is guaranteed.
        """
        if self._closed:
            return
        if self._is_connecting:
            return
        if self._reconnect_handle is not None:
            return
        delay = self._compute_reconnect_delay()
        self._reconnect_attempts += 1
        self._reconnect_handle = self.hass.loop.call_later(delay, self._reconnect_fire)

    async def connect(self) -> None:
        """Establish a connection to the serial port."""
        # Guard: once disconnect() has latched _closed, a reconnect callback that
        # fires in the same tick must not reopen the port (CR-01).
        if self._closed:
            return
        if self._is_connecting or (
            self._transport and not self._transport.is_closing()
        ):
            _LOGGER.debug("Connection attempt already in progress or established")
            return

        self._is_connecting = True
        _LOGGER.info("Connecting to Schellenberg USB stick at %s", self.port)
        try:
            (
                self._transport,
                self._protocol,
            ) = await serial_asyncio.create_serial_connection(  # type: ignore[assignment]
                asyncio.get_running_loop(),
                lambda: SchellenbergProtocol(self._handle_message, self),
                self.port,
                baudrate=112500,
            )
            # Issue #50 diagnostics: a NEW transport now exists, so any later
            # connection_lost belongs to it and must not inherit a stale local
            # cause. Safe to clear here: the previous transport's
            # connection_lost has already run (asyncio delivers it on the next
            # loop tick after close(); every local close is followed by the
            # _closed teardown latch or a reconnect delay of >= 2.5 s).
            self._local_close_reason = None
            _LOGGER.info("Successfully connected to Schellenberg USB stick")

            # Verify this is a Schellenberg device
            if not await self.verify_device():
                _LOGGER.error(
                    "Device verification failed - not a Schellenberg USB stick"
                )
                if self._transport:
                    # Issue #50 diagnostics: read by connection_lost.
                    self._local_close_reason = "verify_failed"
                    self._transport.close()
                self._transport = None
                self._is_connected = False
                return

            self._is_connected = True
            self._update_status()

            # Enter listening mode if not already in it
            if self._device_mode != "listening":
                _LOGGER.info(
                    "Device is in %s mode, entering listening mode", self._device_mode
                )
                # Send any lowercase command to enter listening mode (B:2)
                await self.send_command("hello")
                # Give the device a moment to switch modes
                await asyncio.sleep(0.5)
                # Update the mode to listening after sending the command
                self._device_mode = "listening"
                self._update_status()
                _LOGGER.info("Device now in listening mode")
            else:
                _LOGGER.info("Device already in listening mode")

            # Get the hub device ID after listening mode
            hub_id = await self.get_device_id()
            if hub_id:
                self._hub_id = hub_id
                _LOGGER.info("Hub device ID retrieved: %s", self._hub_id)
            else:
                _LOGGER.warning("Failed to retrieve hub device ID")

            if self._reconnect_attempts:
                _LOGGER.info(
                    "Reconnected to the USB stick after %d failed attempts",
                    self._reconnect_attempts,
                )
            # Reset backoff on successful connect
            self._reconnect_attempts = 0
            self._reconnect_handle = (
                None  # clear any armed handle (belt-and-suspenders)
            )
            self._last_traffic_time = self.hass.loop.time()

            # Start the retry worker and heartbeat tasks.
            # These are infinite-loop workers that never complete on their own.
            # They MUST be created as BACKGROUND tasks: hass.async_create_task
            # registers the task in HA's setup-tracked set, and bootstrap waits
            # for setup-created tasks to COMPLETE before finishing startup —
            # so long-running loops there cause the
            # "Setup timed out for bootstrap waiting on {...}" warning.
            # hass.async_create_background_task is excluded from that wait set
            # (the config entry is not reachable here — the constructor stores
            # only hass/port — so we use the hass variant rather than
            # entry.async_create_background_task).
            self._retry_worker_task = self.hass.async_create_background_task(
                self._retry_worker(),
                name="schellenberg_retry_worker",
            )
            self._heartbeat_task = self.hass.async_create_background_task(
                self._heartbeat_worker(),
                name="schellenberg_heartbeat",
            )
        except (serial_asyncio.serial.SerialException, OSError) as err:
            # Reconnecting never gives up (the delay caps at 5 minutes), so
            # only the first failure of a series is logged as an error; the
            # retries go to the debug log to keep the log readable while the
            # stick is unplugged.
            _LOGGER.log(
                logging.ERROR if self._reconnect_attempts == 0 else logging.DEBUG,
                "Failed to connect to %s: %s. Retrying with backoff (attempt %d)",
                self.port,
                err,
                self._reconnect_attempts + 1,
            )
            # Route through the shared single-flight helper: increments
            # _reconnect_attempts once and stores the TimerHandle (CR-01).
            # Clear the in-flight flag first: _schedule_reconnect() is a no-op
            # while _is_connecting is set, so calling it with the flag still
            # True never armed a retry and one failed attempt (e.g. the port
            # missing for a few seconds after a replug) ended reconnecting
            # for good, until Home Assistant was restarted.
            self._is_connecting = False
            self._schedule_reconnect()
        finally:
            self._is_connecting = False

    @callback
    def _handle_message(self, message: str) -> None:
        """Handle incoming messages from the protocol."""
        _LOGGER.debug("Received raw message: %s", message)

        # Update inbound traffic timestamp — all inbound frames are real traffic
        self._last_traffic_time = self.hass.loop.time()

        # Handle device verification response (format: RFTU_V20 F:20180510_DFBD B:1)
        # RFTU_V20 = device type and version
        # F: = firmware date
        # B: = boot mode (0 = bootloader, 1 = initial/normal)
        # Note: Listening mode (B:2) is entered by sending a lowercase command in B:1
        if message.startswith("RFTU_"):
            parts = message.split()
            if parts:
                self._device_version = parts[0]  # RFTU_V20
                # Extract boot mode if present
                for part in parts:
                    if part.startswith("B:"):
                        boot_mode = part[2:]
                        if boot_mode == "0":
                            self._device_mode = "bootloader"
                        elif boot_mode == "1":
                            self._device_mode = "initial"
                        else:
                            self._device_mode = "unknown"
                        break
                else:
                    self._device_mode = "initial"

                _LOGGER.info(
                    "Device verified: version=%s, mode=%s",
                    self._device_version,
                    self._device_mode,
                )
                self._safe_resolve_future(self._verify_future, True)
                self._update_status()
            return

        # Handle acknowledgments
        if message in ("t1", "t0"):
            _LOGGER.debug("Transmit ACK: %s", message)
            if message == "t0":
                self._resolve_tx_ack("t0")
            # Protocol is half-duplex; a duplicate tE is not expected. Clearing
            # the in-flight slot on ack is a cheap guard against enqueuing an
            # already-acked command if a spurious/late tE ever arrives
            # (review finding 4).
            self._in_flight_command = None
            return

        if message == "tE":
            self._resolve_tx_ack("tE")
            cmd = self._in_flight_command
            self._in_flight_command = None
            if cmd is not None:
                try:
                    self._retry_queue.put_nowait(cmd)
                    _LOGGER.warning(
                        "Stick busy (tE) — command queued for retry: %s", cmd
                    )
                except asyncio.QueueFull:
                    _LOGGER.warning(
                        "Retry backlog full (cap=%d) — dropping command: %s",
                        RETRY_QUEUE_CAP,
                        cmd,
                    )
            return

        # Handle device ID response (format: sr5D3E7C where 5D3E7C is the device ID)
        if message.startswith("sr") and len(message) >= 8:
            device_id = message[2:8]
            _LOGGER.debug("Received device ID response: %s", device_id)
            self._safe_resolve_future(self._device_id_future, device_id)
            return

        # Handle pairing/list responses (format: sl00BEXXXXXX...)
        # sl = list/pairing response prefix
        # 00BE = 2 bytes to ignore (address prefix)
        # XXXXXX = 3 bytes device ID (the actual device ID we want)
        # Rest = can be ignored
        # Guard: slice [6:12] requires len >= 12 (end index = 12). The previous
        # >= 8 guard was a defect (Pattern 2 / T-05-04) — on an 8-11 char frame
        # the slice silently returns a truncated/empty device_id.
        if message.startswith("sl") and len(message) >= 12:
            # Extract the device ID: skip "sl" (2 chars) + "00BE" (4 chars) = 6 chars
            # Then take the next 6 characters (3 bytes as hex) = 6 chars
            device_id = message[6:12]
            _LOGGER.debug(
                "Received pairing/list response: %s, extracted device ID: %s",
                message,
                device_id,
            )
            _LOGGER.debug(
                "Pairing mode active: %s",
                self._pairing_future is not None and not self._pairing_future.done(),
            )

            # If we're in pairing mode, accept ANY device response
            # because the user is explicitly trying to pair RIGHT NOW
            if self._pairing_future and not self._pairing_future.done():
                _LOGGER.info("Pairing successful! New device ID: %s", device_id)
                self._safe_resolve_future(self._pairing_future, device_id)
                # Stop pairing mode after a 2 second delay to ensure device has fully paired
                self._stop_pairing_task = asyncio.create_task(
                    self._stop_pairing_mode(delay=True)
                )
                self._stop_pairing_task.add_done_callback(
                    lambda _: setattr(self, "_stop_pairing_task", None)
                )
                # Don't send dispatcher signal here - let the caller handle persistence
                return
            return

        # Handle Schellenberg device messages
        # Format: ssXXYYYYYYCCNNNNPPRR
        # ss = prefix (2 chars)
        # XX = device enum (2 chars)
        # YYYYYY = device ID (6 chars)
        # CC = command (2 chars) — stick scheme: 00=stop, 01=up, 02=down, 41/42=jog
        # NNNN = 16-bit rolling message counter (4 chars) — +1 per distinct press,
        #        stable within a hold burst; used as the dedup incrementor
        # PP = hold/repeat counter (2 chars, rises during a long press; ignored here)
        # RR = checksum / signal strength (2 chars, ignored)
        # NOTE: command is at [10:12], NOT [14:16]. The earlier layout mis-sliced the
        # counter's low byte as the command (debug/remote-incrementing-cmd-codes.md):
        # a bound remote's frames decode to the same 00/01/02 codes the stick uses,
        # so no separate handheld code space exists — the v1.2.3 82/83/84 "codes" were
        # consecutive values of this rolling counter, not commands.
        if message.startswith("ss") and len(message) >= 18:
            try:
                device_enum = message[2:4]
                device_id = message[4:10]
                command = message[10:12]
                incrementor = message[12:16]
                # Capture frame-decode instant for the remote-event payload.
                # Uses time.monotonic() so the timestamp shares the same epoch
                # as PositionTracker.calculate, enabling accurate elapsed-time
                # computation in the cover entity (Plan 02, D-06).
                receive_timestamp = time.monotonic()

                _LOGGER.debug(
                    "Parsed: enum=%s, id=%s, incr=%s, cmd=%s",
                    device_enum,
                    device_id,
                    incrementor,
                    command,
                )

                # Teach-in: a pending premium pairing waits for the learn
                # signal ("40") of a handheld remote. Observe only; the frame
                # continues through the normal gates unchanged.
                if command == CMD_ALLOW_PAIRING:
                    now = self.hass.loop.time()
                    last = self._last_learn_signal
                    # A burst repeats the frame ~9 times within ~1 s: keep the
                    # time of its first frame.
                    if last is None or last[1] != device_id or now - last[0] > 2.0:
                        self._last_learn_signal = (now, device_id)
                    if (
                        self._learn_signal_future is not None
                        and not self._learn_signal_future.done()
                    ):
                        _LOGGER.debug(
                            "Learn signal from remote %s (enum=%s)",
                            device_id,
                            device_enum,
                        )
                        self._safe_resolve_future(self._learn_signal_future, device_id)

                # [GATE 0] — premium tube motors ("1F" frames). Ping replies are
                # consumed here (the replying motor may not be registered yet,
                # e.g. during pairing). Status frames are translated to the
                # generic 00/01/02 codes, but ONLY for registered premium
                # motors; "1F" frames of any other device pass through unchanged.
                if command == CMD_PREMIUM:
                    self._premium_last_frame[device_id] = self.hass.loop.time()
                    premium_kind = message[12:14]
                    premium_value = message[14:16]
                    if premium_kind == PREMIUM_KIND_PING_REPLY and self._resolve_ping(
                        device_enum, device_id
                    ):
                        return
                    if device_id in self._premium_devices:
                        if premium_kind == PREMIUM_KIND_STATUS and premium_value in (
                            CMD_STOP,
                            CMD_UP,
                            CMD_DOWN,
                        ):
                            command = premium_value
                        else:
                            _LOGGER.debug(
                                "Ignoring premium frame kind=%s value=%s from %s",
                                premium_kind,
                                premium_value,
                                device_id,
                            )
                            return

                # [GATE 1] — pairing-future: unchanged from existing code
                # Gate 1 intentionally PRECEDES Gate 2 (dedup): the pairing
                # path captures a new device ID on the first frame and is
                # therefore NOT dedup-suppressed. This ordering is by design
                # (HA opens one pairing window at a time and the user is
                # deliberately pairing) and is not "corrected" later — do not
                # move dedup ahead of it (WR-04).
                if self._pairing_future and not self._pairing_future.done():
                    if device_id not in self._registered_devices:
                        _LOGGER.info("Pairing successful! New device ID: %s", device_id)
                        self._safe_resolve_future(self._pairing_future, device_id)
                        # Stop pairing mode after a 2 second delay to ensure
                        # device has fully paired
                        self._stop_pairing_task = asyncio.create_task(
                            self._stop_pairing_mode(delay=True)
                        )
                        self._stop_pairing_task.add_done_callback(
                            lambda _: setattr(self, "_stop_pairing_task", None)
                        )
                        # Don't send dispatcher signal — let the caller handle
                        return

                # [GATE 1.5] — raw learn-window: resolve raw-capture future on ANY device
                # press (Phase 15 D-07: captures enrolled motors + already-bound remotes
                # for explicit binding-policy checks. Placed BEFORE dedup so it is never
                # suppressed.)
                # CRITICAL: no `return` here — all existing gates 2/3/4/final dispatch
                # continue byte-for-byte unchanged (RMT-07).
                # CR-01: a frame matching the (device_enum, device_id, incrementor) that
                # last resolved a raw capture, within REMOTE_DEDUP_WINDOW, is a burst-tail
                # repeat of the SAME physical press — ignore it so it cannot resolve the
                # second capture future and defeat the D-06 double-press safeguard. A
                # real second press carries a new incrementor and is never suppressed.
                if (
                    self._learn_remote_raw_future
                    and not self._learn_remote_raw_future.done()
                ):
                    raw_key = (device_enum, device_id, incrementor)
                    raw_now = self.hass.loop.time()
                    if (
                        self._learn_remote_raw_last_key == raw_key
                        and (raw_now - self._learn_remote_raw_last_time)
                        < REMOTE_DEDUP_WINDOW
                    ):
                        _LOGGER.debug(
                            "learn_remote_raw: ignoring burst-tail frame"
                            " enum=%s id=%s incr=%s (same press, %.3fs ago)",
                            device_enum,
                            device_id,
                            incrementor,
                            raw_now - self._learn_remote_raw_last_time,
                        )
                    else:
                        _LOGGER.info(
                            "learn_remote_raw: captured device enum=%s id=%s"
                            " (registered=%s)",
                            device_enum,
                            device_id,
                            device_id in self._registered_devices,
                        )
                        self._learn_remote_raw_last_key = raw_key
                        self._learn_remote_raw_last_time = raw_now
                        self._safe_resolve_future(
                            self._learn_remote_raw_future, (device_enum, device_id)
                        )
                    # Do NOT return — existing routing/dedup/dispatch continues unchanged.

                # Compute-once: remote routing discriminator + dedup-scope flags
                # [GATE 3 lookup] — try (enum, id) first; fall back to legacy
                # (None, id) slot for pre-v1.4 single-channel binds persisted
                # without CONF_REMOTE_ENUM (migration mechanism — review #4).
                motor_id = self._remote_to_motor.get((device_enum, device_id))
                if motor_id is None:
                    # Legacy single-channel bind persisted without CONF_REMOTE_ENUM:
                    # fall back to enum-agnostic slot so pre-v1.4 binds keep routing.
                    motor_id = self._remote_to_motor.get((None, device_id))
                is_remote = motor_id is not None
                is_learning = (
                    self._learn_remote_future is not None
                    and not self._learn_remote_future.done()
                )

                # [GATE 2] — incrementor dedup (RMT-06)
                # Scoped to remote/learning frames only (review finding #1):
                # a registered MOTOR frame skips this gate entirely and is
                # never suppressed, even if it reuses an incrementor.
                # WR-12-02: STOP frames also bypass dedup. STOP is idempotent
                # and rare; suppressing a duplicate STOP is harmless, but
                # suppressing a real STOP that shares an incrementor with a
                # preceding UP/DOWN burst (same press window) would leave HA
                # tracking toward an endstop while the shutter has stopped — a
                # user-visible position divergence. Never gate STOP on dedup.
                if (is_remote or is_learning) and command != CMD_STOP:
                    dedup_key = (device_enum, device_id, incrementor)
                    now = self.hass.loop.time()
                    cached_time = self._dedup_cache.get(dedup_key)
                    # The dedup window is intentionally anchored to the FIRST
                    # frame of a burst (NOT a sliding window): a suppressed
                    # repeat does NOT refresh the timestamp or reschedule the
                    # reset timer below. A same-incrementor repeat that arrives
                    # after REMOTE_DEDUP_WINDOW is treated as a NEW press by
                    # design (covers a normal ~0.5s 9-frame burst). Do not
                    # convert this to a sliding window (WR-02).
                    if (
                        cached_time is not None
                        and (now - cached_time) < REMOTE_DEDUP_WINDOW
                    ):
                        _LOGGER.debug(
                            "Dedup: suppressing RF repeat from enum=%s id=%s"
                            " incr=%s (%.3fs ago)",
                            device_enum,
                            device_id,
                            incrementor,
                            now - cached_time,
                        )
                        return
                    old_handle = self._dedup_handles.pop(dedup_key, None)
                    if old_handle is not None:
                        old_handle.cancel()
                    self._dedup_cache[dedup_key] = now

                    def _reset_dedup_entry(
                        key: tuple[str, str, str] = dedup_key,
                    ) -> None:
                        self._dedup_cache.pop(key, None)
                        self._dedup_handles.pop(key, None)

                    self._dedup_handles[dedup_key] = self.hass.loop.call_later(
                        REMOTE_DEDUP_WINDOW, _reset_dedup_entry
                    )

                # [GATE 3] — remote routing: triple dispatch (RMT-07)
                # Reuses motor_id already computed above (no double lookup).
                if motor_id is not None:
                    _LOGGER.debug(
                        "Remote %s → motor %s (enum=%s): bridging cmd=%s",
                        device_id,
                        motor_id,
                        device_enum,
                        command,
                    )
                    async_dispatcher_send(
                        self.hass,
                        f"{SIGNAL_DEVICE_EVENT}_{device_id}",
                        command,
                    )
                    async_dispatcher_send(
                        self.hass,
                        f"{SIGNAL_DEVICE_EVENT}_{motor_id}",
                        command,
                    )
                    async_dispatcher_send(
                        self.hass,
                        f"{SIGNAL_REMOTE_EVENT}_{motor_id}",
                        command,
                        receive_timestamp,
                    )
                    return  # MANDATORY — does not reach final dispatch

                # [GATE 4] — learn-window: resolve future on first unknown device
                if device_id not in self._registered_devices:
                    if (
                        self._learn_remote_future
                        and not self._learn_remote_future.done()
                    ):
                        _LOGGER.info(
                            "learn_remote_and_wait: captured unknown device %s",
                            device_id,
                        )
                        self._safe_resolve_future(self._learn_remote_future, device_id)
                        return  # suppress warning while in learn window
                    if self._ignore_unknown:
                        # "Ignore unknown signals" hub option on — demote to DEBUG
                        _LOGGER.debug(
                            "Ignoring signal from unknown device %s (enum=%s, cmd=%s)",
                            device_id,
                            device_enum,
                            command,
                        )
                    else:
                        _LOGGER.warning(
                            "Received message for device %s (enum=%s, cmd=%s)"
                            " but no corresponding entity found. The device"
                            " may need to be added to Home Assistant",
                            device_id,
                            device_enum,
                            command,
                        )
                else:
                    # The entity will handle the event via the dispatcher
                    _LOGGER.debug(
                        "Forwarding event to device %s (enum=%s): command=%s",
                        device_id,
                        device_enum,
                        command,
                    )

                # [EXISTING FINAL DISPATCH — unchanged; reached only for registered
                #  motors and unknown devices (non-remote, non-learning).
                #  RMT-07 compliance: remote frames never reach here.]
                async_dispatcher_send(
                    self.hass, f"{SIGNAL_DEVICE_EVENT}_{device_id}", command
                )
            except (IndexError, ValueError) as err:
                _LOGGER.debug("Failed to parse message %s: %s", message, err)

    async def send_command(
        self,
        command: str,
        *,
        track_traffic: bool = True,
        track_retry: bool = True,
    ) -> None:
        """Send a command to the USB stick."""
        if self._transport is None or self._transport.is_closing():
            _LOGGER.warning("Serial port not connected. Command dropped: %s", command)
            return

        # Capture in-flight command BEFORE write — no await between capture and
        # write (single event-loop tick guarantee for tE correlation).
        # track_retry=False callers (handshake frames) skip the capture so a
        # late tE cannot enqueue a re-fire outside the ~10s learn window
        # (REVIEWS finding 1 — Pitfall 2).
        if track_retry:
            self._in_flight_command = command

        full_command = f"{command}\r\n".encode("ascii")
        _LOGGER.debug("Sending to serial device: %s", full_command.strip())
        self._transport.write(full_command)
        if track_traffic:
            # Stamp outbound traffic timestamp. Heartbeat probe passes
            # track_traffic=False so it does not feed its own skip window
            # (review finding 2).
            self._last_traffic_time = self.hass.loop.time()
        _LOGGER.debug("Command sent to serial device: %s", full_command.strip())

    async def _retry_worker(self) -> None:
        """Drain the retry queue, re-sending each command via the normal path."""
        try:
            while True:
                command = await self._retry_queue.get()
                await asyncio.sleep(RETRY_DELAY)
                _LOGGER.debug("Retry worker re-sending: %s", command)
                await self.send_command(command)
                self._retry_queue.task_done()
        except asyncio.CancelledError:
            _LOGGER.debug("Retry worker cancelled")
            raise  # always re-raise so the task exits cleanly

    async def _heartbeat_worker(self) -> None:
        """Periodic frozen-stick detection via CMD_VERIFY."""
        miss_count = 0
        try:
            while True:
                await asyncio.sleep(HEARTBEAT_INTERVAL)
                if self._is_connecting or not self._is_connected:
                    continue
                elapsed = self.hass.loop.time() - self._last_traffic_time
                if elapsed < HEARTBEAT_TRAFFIC_WINDOW:
                    _LOGGER.debug("Heartbeat skip — traffic %.1fs ago", elapsed)
                    miss_count = 0
                    continue
                _LOGGER.debug("Heartbeat probe — sending CMD_VERIFY")
                ok = await self.verify_device(heartbeat_probe=True)
                if ok:
                    miss_count = 0
                else:
                    miss_count += 1
                    _LOGGER.warning(
                        "Heartbeat miss %d/%d — stick unresponsive",
                        miss_count,
                        HEARTBEAT_MISS_THRESHOLD,
                    )
                    if miss_count >= HEARTBEAT_MISS_THRESHOLD:
                        _LOGGER.error(
                            "Frozen stick detected (%d consecutive misses)"
                            " — marking disconnected and scheduling reconnect",
                            HEARTBEAT_MISS_THRESHOLD,
                        )
                        self.update_connection_status(False)
                        # Close the frozen-but-open transport (CR-02): a frozen
                        # stick keeps the OS port open so connection_lost never
                        # fires — we must drive recovery ourselves.  Closing the
                        # transport is synchronous (no await) so the single-tick
                        # self-cancel safety window is preserved (WR-01).
                        if self._transport is not None:
                            # Issue #50 diagnostics: read by connection_lost.
                            self._local_close_reason = "heartbeat_frozen"
                            self._transport.close()
                            self._transport = None
                        # Schedule reconnect through the shared single-flight
                        # chokepoint.  If connection_lost fires later on the
                        # just-closed transport, _schedule_reconnect no-ops
                        # because a handle is already pending (WR-04).
                        self._schedule_reconnect()
                        return  # exits before CancelledError can inject
        except asyncio.CancelledError:
            _LOGGER.debug("Heartbeat worker cancelled")
            raise

    async def pair_device_and_wait(self) -> tuple[str, str] | None:
        """Put the stick into pairing mode and wait for a device to pair.

        Returns a tuple of (device_id, device_enum) if successful, None if timeout.
        """
        if self._pairing_future and not self._pairing_future.done():
            # Architecturally impossible: HA runs one subentry flow at a time, so two
            # concurrent calls cannot happen in practice. The None return here would cause
            # config_flow to abort with "pairing_timeout", which is misleading. Document
            # rather than raise a distinct exception — the guard is a safety net only.
            _LOGGER.warning("Pairing already in progress")
            return None

        # Get the next available device enumerator
        device_enum = self.initialize_next_device_enum()

        # Raise before formatting pair_command (so "ssNone9..." is never built)
        # and before create_future() (so no dangling future is left) — D-02.
        if device_enum is None:
            _LOGGER.warning("Device enum limit reached - cannot pair new device")
            raise DeviceLimitReached

        # Format: ssXX9CCPPPP
        # ss = transmit prefix
        # XX = device enumerator (2 hex chars)
        # 9 = number of messages to send
        # CC = command (60 = pair)
        # PPPP = padding (4 chars)
        pair_command = f"{CMD_TRANSMIT}{device_enum}9{CMD_PAIR}0000"

        _LOGGER.info(
            "Initiating pairing with device enum %s. Command: %s",
            device_enum,
            pair_command,
        )

        # Create a future to wait for device ID first
        self._pairing_future = asyncio.get_running_loop().create_future()

        try:
            # Send sp command to enter pairing/listening mode (like C# does)
            _LOGGER.debug("Entering pairing mode with command: sp")
            await self.send_command(CMD_GET_PARAM_P)

            # Wait for device to send its ID first (with timeout)
            device_id = await asyncio.wait_for(
                self._pairing_future, timeout=PAIRING_TIMEOUT
            )

            # Once we have the device ID, send the pairing command
            _LOGGER.debug(
                "Received device ID %s, sending pairing command: %s",
                device_id,
                pair_command,
            )
            await self.send_command(pair_command)
        except TimeoutError:
            _LOGGER.warning("Pairing timeout - no device responded with ID")
            return None
        except ConnectionError:
            _LOGGER.warning("Pairing aborted - serial port disconnected")
            return None
        else:
            # Pairing successful - return the device ID and enum
            _LOGGER.info(
                "Pairing completed successfully: %s with device enum %s",
                device_id,
                device_enum,
            )
            return (device_id, device_enum)
        finally:
            self._pairing_future = None

    async def _run_delegation_handshake(self, device_enum: str) -> None:
        """Drive the CMD_PAIR → CMD_ALLOW_PAIRING handshake for delegation.

        Called exclusively from delegation_pair() under asyncio.wait_for so
        a wedged handshake is bounded by DELEGATION_TIMEOUT.

        Both frames are sent with track_retry=False so the retry queue never
        captures a handshake command — a late tE cannot re-fire CMD_PAIR or
        CMD_ALLOW_PAIRING after the ~10s motor learn window (REVIEWS finding 1,
        Pitfall 2).
        """
        # Visual feedback: blink before the handshake window opens.
        await self.led_blink(DELEGATION_BLINK_COUNT)

        # Check for disconnect that arrived before or during led_blink —
        # send_command returns silently on a closing transport, so we MUST
        # poll is_connected ourselves (REVIEWS finding 2).
        if not self.is_connected:
            raise ConnectionError("Serial port disconnected before CMD_PAIR")

        # Send CMD_PAIR frame (retry-queue bypassed — track_retry=False).
        pair_command = f"{CMD_TRANSMIT}{device_enum}9{CMD_PAIR}0000"
        _LOGGER.debug(
            "Delegation handshake CMD_PAIR for enum %s: %s",
            device_enum,
            pair_command,
        )
        await self.send_command(pair_command, track_retry=False)

        # Check for disconnect that landed between the two handshake commands —
        # without this guard a mid-handshake disconnect would silently return
        # a false-success (enum, enum) tuple (REVIEWS finding 2, D-09).
        if not self.is_connected:
            raise ConnectionError(
                "Serial port disconnected between CMD_PAIR and CMD_ALLOW_PAIRING"
            )

        # Send CMD_ALLOW_PAIRING via the existing framer (additive track_retry
        # keyword threaded through allow_pairing_on_device — REVIEWS finding 1,
        # blocker 1; the default True preserves all other callers).
        _LOGGER.debug(
            "Delegation handshake CMD_ALLOW_PAIRING for enum %s",
            device_enum,
        )
        await self.allow_pairing_on_device(device_enum, track_retry=False)

        # Final connectivity guard — catches a disconnect arriving after the
        # second frame was queued but before the coroutine returns.
        if not self.is_connected:
            raise ConnectionError("Serial port disconnected after CMD_ALLOW_PAIRING")

    async def delegation_pair(self) -> tuple[str, str]:
        """Drive the delegation-pairing handshake for a silent (timed) motor.

        Sends CMD_PAIR then CMD_ALLOW_PAIRING with retry-queue bypass so
        neither frame can be re-fired by a late tE after the ~10s motor learn
        window. Returns immediately without waiting for any inbound frame — a
        silent motor never sends one (Pitfall 3).

        Returns:
            (device_id, device_enum) where device_id == device_enum (the
            enumerator is used as the stable device identifier for timed motors,
            matching the shape cover.py reads from subentry.data).

        Raises:
            RuntimeError: if another delegation is already in progress.
            DeviceLimitReached: if all 240 enum slots are occupied.
            ConnectionError: if the serial port disconnects during the handshake.
        """
        if self._delegation_future and not self._delegation_future.done():
            _LOGGER.warning(
                "Delegation pairing already in progress — aborting new attempt"
            )
            raise RuntimeError("Delegation pairing already in progress")

        device_enum = self.initialize_next_device_enum()
        if device_enum is None:
            _LOGGER.warning(
                "Device enum limit reached — cannot start delegation pairing"
            )
            raise DeviceLimitReached

        _LOGGER.info("Starting delegation pairing for device enum %s", device_enum)

        # Create the dedicated future (lifecycle: created here, cleared in
        # finally, and drained by update_connection_status on disconnect).
        # It is NEVER awaited for an inbound frame (Pitfall 3 — silent motors
        # send none); it exists purely for the in-progress concurrency guard
        # above and for lifecycle/drain symmetry.
        self._delegation_future = asyncio.get_running_loop().create_future()
        # Because nothing awaits this future, a drain that calls
        # set_exception (disconnect via update_connection_status, or
        # abort_delegation_pair) would otherwise be garbage-collected with an
        # unretrieved exception, which asyncio logs as a spurious
        # "Future exception was never retrieved" warning + traceback in the HA
        # log (WR-01). Retrieve the exception in a done-callback to silence it;
        # recovery itself is driven by the is_connected polls + wait_for
        # deadline, not by this future.
        self._delegation_future.add_done_callback(
            lambda f: f.cancelled() or f.exception()
        )

        try:
            await asyncio.wait_for(
                self._run_delegation_handshake(device_enum),
                timeout=DELEGATION_TIMEOUT,
            )
        except (ConnectionError, OSError):
            # Re-raise so the config-flow retry-in-place branch sees a real
            # disconnect signal rather than a None return (D-09).
            raise
        except TimeoutError as err:
            # Map the wait_for deadline to ConnectionError so the flow's
            # (ConnectionError, OSError) handler covers it uniformly (D-09).
            raise ConnectionError(
                "Delegation handshake timed out after %s s" % DELEGATION_TIMEOUT
            ) from err
        else:
            _LOGGER.info("Delegation pairing completed for enum %s", device_enum)
            # device_id == device_enum: timed motors have no inbound ID frame;
            # using the enum as device_id matches the manual-add subentry shape.
            return (device_enum, device_enum)
        finally:
            # Always clear the future so the next attempt gets a fresh one and
            # abort_delegation_pair() becomes a safe no-op (lifecycle close).
            self._delegation_future = None

    def abort_delegation_pair(self) -> None:
        """Cancel any in-flight delegation pairing and clear the future.

        Safe to call when no pairing is active (no-op). Called by the config
        flow before each retry attempt and on flow abort (D-09, P11).
        """
        err = ConnectionError("Delegation pairing aborted")
        self._safe_resolve_future(self._delegation_future, exception=err)
        self._delegation_future = None

    async def _stop_pairing_mode(self, delay: bool = False) -> None:
        """Stop pairing mode by sending a stop command to the stick.

        Args:
            delay: If True, wait 2 seconds before stopping to ensure device has fully paired.
        """
        try:
            if delay:
                # Wait 2 seconds before stopping pairing mode to ensure device has fully paired
                await asyncio.sleep(2)
            _LOGGER.debug("Stopping pairing mode with command: sp")
            await self.send_command(CMD_GET_PARAM_P)
            _LOGGER.info("Pairing mode stopped")
        except asyncio.CancelledError:
            _LOGGER.debug("Stop-pairing task cancelled during teardown")
            raise  # always re-raise CancelledError so the task terminates cleanly
        except OSError as err:
            # send_command may raise OSError if the transport was closed; this is
            # expected during teardown when disconnect() races with the delay sleep.
            _LOGGER.debug("Error stopping pairing mode (communication error): %s", err)

    def register_premium_device(self, device_id: str) -> None:
        """Mark a registered device as premium tube motor ("1F" decoding)."""
        self._premium_devices.add(device_id)

    def _resolve_ping(self, reply_enum: str, device_id: str) -> bool:
        """Resolve a pending premium ping with the replying motor's id.

        A motor answers a ping on enum XY with enum X<own status nibble>, so
        only the high nibble identifies the ping. Returns True when the frame
        was consumed as the reply to the pending ping.
        """
        if self._ping_future is None:
            return False
        expected_nibble, future = self._ping_future
        if future.done() or reply_enum[:1].upper() != expected_nibble:
            return False
        _LOGGER.debug("Ping reply from device %s (enum=%s)", device_id, reply_enum)
        self._safe_resolve_future(future, device_id)
        return True

    async def ping_device(
        self, device_enum: str, timeout: float = PREMIUM_PING_TIMEOUT
    ) -> str | None:
        """Ping a premium tube motor on the given enum.

        Only a motor that has learned the stick on this enum replies. Returns
        the replying motor's device id, or None when nobody answered in time.

        Raises:
            ConnectionError: if the stick is not connected. A ping that was
                never sent must not look like "no motor on this enum".
        """
        if (
            not self.is_connected
            or self._transport is None
            or self._transport.is_closing()
        ):
            raise ConnectionError("Serial port not connected, ping not sent")
        device_enum = device_enum.upper()
        async with self._ping_lock:
            future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
            self._ping_future = (device_enum[:1], future)
            try:
                # In turn with other frames: a ping dropped with tE would
                # look like "no motor on this enum".
                await self._transmit(
                    f"{CMD_TRANSMIT}{device_enum}9{CMD_PREMIUM}{PREMIUM_PING_PAYLOAD}"
                )
                return await asyncio.wait_for(future, timeout=timeout)
            except TimeoutError:
                _LOGGER.debug("No ping reply on enum %s", device_enum)
                return None
            finally:
                self._ping_future = None

    async def find_free_premium_enum(
        self, exclude: set[str] | None = None
    ) -> str | None:
        """Return an enum no motor knows yet, or None when none is left.

        Skips enums used by registered devices or listed in `exclude`, and
        enums ending in 1 (used by the Schellenberg 5-channel remotes). A
        candidate is only taken if no motor answers a ping on it: a motor
        removed from Home Assistant still remembers its enum.
        """
        used = {e.upper() for e in self._registered_devices.values() if e}
        used |= {e.upper() for e in exclude or set()}
        for slot in range(PAIRING_DEVICE_ENUM_START, MAX_DEVICE_ENUM + 1):
            candidate = f"{slot:02X}"
            if candidate in used or candidate.endswith("1"):
                continue
            if await self.ping_device(candidate) is not None:
                _LOGGER.info(
                    "Enum %s is still known to a motor, skipping it", candidate
                )
                continue
            return candidate
        return None

    def _resolve_tx_ack(self, result: str) -> None:
        """Hand the end of a transmission (t0/tE) to a pending waiter."""
        if self._tx_ack_future is not None:
            self._safe_resolve_future(self._tx_ack_future, result)

    async def _send_and_wait_tx(self, command: str) -> str | None:
        """Send one frame once, in turn, and wait for t0 or tE.

        Returns "t0" (transmitted), "tE" (stick busy, frame dropped) or None
        when the stick is offline or no answer came in time. Callers decide
        themselves whether a busy stick is worth another try.
        """
        async with self._tx_lock:
            return await self._write_and_wait_tx(command)

    async def _transmit(self, command: str) -> str | None:
        """Send one radio frame, in turn, again while the stick is busy.

        The stick transmits one frame at a time (~1.2 s) and drops a frame
        written meanwhile with tE. Writing several frames at once, as one
        Home Assistant call for several covers does, therefore moved only
        the first motor. Frames now wait for the previous one's t0.
        """
        async with self._tx_lock:
            for attempt in range(1, TX_ATTEMPTS + 1):
                result = await self._write_and_wait_tx(command)
                if result != "tE":
                    return result
                _LOGGER.debug(
                    "Stick busy (tE), sending %s again (attempt %d)", command, attempt
                )
                await asyncio.sleep(TX_BUSY_DELAY)
            _LOGGER.warning("Stick stayed busy, command dropped: %s", command)
            return "tE"

    async def _write_and_wait_tx(self, command: str) -> str | None:
        """Write one frame and wait for t0/tE; the caller holds _tx_lock."""
        if self._transport is None or self._transport.is_closing():
            _LOGGER.warning("Serial port not connected. Command dropped: %s", command)
            return None
        future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._tx_ack_future = future
        try:
            await self.send_command(command, track_retry=False)
            return await asyncio.wait_for(future, timeout=TX_ACK_TIMEOUT)
        except TimeoutError:
            _LOGGER.debug("No transmit confirmation for %s", command)
            return None
        finally:
            self._tx_ack_future = None

    async def premium_wait_learn_signal(
        self, timeout: float = PREMIUM_REMOTE_WAIT, since: float | None = None
    ) -> str | None:
        """Wait for a handheld remote's learn signal ("40").

        A learn signal that arrived at or after `since` (event-loop time) also
        counts, so listening effectively starts when the user chose to pair.
        Without `since`, one up to PREMIUM_LEARN_SIGNAL_RECENT seconds old
        counts. Returns the remote's id, or None when no learn signal arrived
        in time.

        Raises:
            ConnectionError: if the stick is not connected (it would never
                hear the remote).
        """
        if not self.is_connected:
            raise ConnectionError("Serial port not connected, cannot listen")
        cutoff = (
            since
            if since is not None
            else self.hass.loop.time() - PREMIUM_LEARN_SIGNAL_RECENT
        )
        last = self._last_learn_signal
        if last is not None and last[0] >= cutoff:
            _LOGGER.debug(
                "Using learn signal from remote %s received just before", last[1]
            )
            return last[1]
        future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._learn_signal_future = future
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError:
            _LOGGER.warning("No learn signal from a handheld remote received")
            return None
        finally:
            self._learn_signal_future = None

    async def premium_teach(
        self,
        device_enum: str,
        settle: float = PREMIUM_LEARN_SIGNAL_SETTLE,
        max_wait: float = PREMIUM_TEACH_MAX_WAIT,
    ) -> str | None:
        """Teach the stick to a premium motor right after the remote's learn signal.

        Call this as soon as premium_wait_learn_signal() returned: the motor
        only accepts a new sender for roughly 10 seconds. Waits until `settle`
        seconds after the remote's learn signal have passed, sends allow-pairing (40) on the
        enum (again if the stick reports busy), then pings until the motor
        answers or `max_wait` seconds have passed. Returns the motor's device
        id, or None if nobody answered.
        """
        # Time the "40" from the remote's signal, not from this call: the
        # motor only accepts a new sender for about 10 seconds after it.
        if self._last_learn_signal is not None:
            elapsed = self.hass.loop.time() - self._last_learn_signal[0]
            _LOGGER.debug("Remote learn signal was %.1f s ago", elapsed)
            settle = max(0.0, settle - elapsed)
        await asyncio.sleep(settle)
        for attempt in range(1, PREMIUM_TX_ATTEMPTS + 1):
            _LOGGER.debug(
                "Allowing pairing on enum %s (attempt %d)", device_enum, attempt
            )
            result = await self._send_and_wait_tx(
                f"{CMD_TRANSMIT}{device_enum}9{CMD_ALLOW_PAIRING}0000"
            )
            if result == "t0":
                break
            await asyncio.sleep(0.5)
        else:
            _LOGGER.warning(
                "Stick could not send allow-pairing on enum %s", device_enum
            )
            return None

        loop = asyncio.get_running_loop()
        start = loop.time()
        while loop.time() - start < max_wait:
            motor_id = await self.ping_device(device_enum)
            if motor_id is not None:
                _LOGGER.info(
                    "Premium motor %s answered on enum %s", motor_id, device_enum
                )
                return motor_id
        _LOGGER.warning("No premium motor answered on enum %s", device_enum)
        return None

    async def premium_confirm(
        self,
        device_enum: str,
        motor_id: str,
        quiet: float = PREMIUM_LEARN_QUIET,
        max_wait: float = PREMIUM_LEARN_MAX_WAIT,
    ) -> bool:
        """Confirm the motor kept the stick after its learn mode ended.

        Waits until the motor has been silent for `quiet` seconds (learn mode
        over, capped at `max_wait`), then checks that it still answers a ping.
        """
        loop = asyncio.get_running_loop()
        start = loop.time()
        while loop.time() - start < max_wait:
            last = self._premium_last_frame.get(motor_id, start)
            if loop.time() - max(last, start) >= quiet:
                break
            await asyncio.sleep(min(1.0, quiet))
        for _ in range(2):
            if await self.ping_device(device_enum) == motor_id:
                return True
        _LOGGER.warning(
            "Premium motor %s did not confirm enum %s after learn mode",
            motor_id,
            device_enum,
        )
        return False

    async def control_blind(self, device_enum: str, action: str) -> None:
        """Send a control command to a specific blind.

        Args:
            device_enum: The device enumerator (hex string like "10")
            action: Command (CMD_UP, CMD_DOWN, CMD_STOP)

        """
        if action not in (CMD_UP, CMD_DOWN, CMD_STOP):
            _LOGGER.error("Invalid blind action: %s", action)
            return

        # Format: ssXX9AAZZZ
        # XX = device enum, 9 = number of messages, AA = command, ZZZ = padding
        command = f"{CMD_TRANSMIT}{device_enum}9{action}0000"
        _LOGGER.debug("Sending blind control: %s", command)
        await self._transmit(command)

    def initialize_next_device_enum(self) -> str | None:
        """Get the next available device enum based on registered devices.

        Returns the lowest free device enumerator as a hex string (e.g., "10"),
        or None when all slots 0x10–0xFF are occupied (no wraparound).

        Reclaims slots freed by removed devices instead of burning enums
        over add/remove cycles (D-01/D-02).
        """
        # Build the set of currently-used enum values (skip malformed entries)
        used: set[int] = set()
        for device_enum in self._registered_devices.values():
            try:
                used.add(int(device_enum, 16))
            except (ValueError, TypeError):
                pass  # malformed enum: skip silently

        # Scan for the lowest free slot in the valid range
        for slot in range(PAIRING_DEVICE_ENUM_START, MAX_DEVICE_ENUM + 1):
            if slot not in used:
                result = f"{slot:02X}"
                # If the chosen slot is below the current high-water mark,
                # it is a reclaimed gap from a previously-removed device.
                # Emit an operator hint so they can factory-reset any still-
                # powered motor on that slot (T-07-05 partial mitigation).
                if used and slot < max(used):
                    _LOGGER.info(
                        "Reclaiming previously-used device enum %s"
                        " - if the old motor on this slot is still powered,"
                        " factory-reset it to avoid stale status frames",
                        result,
                    )
                _LOGGER.debug("Next device enum: %s", result)
                return result

        # All 240 slots are occupied — surface the limit, do not wrap
        _LOGGER.warning(
            "Device enum limit reached: all slots %02X-%02X are occupied",
            PAIRING_DEVICE_ENUM_START,
            MAX_DEVICE_ENUM,
        )
        return None

    def register_existing_devices(self, devices: list[dict]) -> None:
        """Register existing devices from storage.

        Args:
            devices: List of device dicts with 'id' and 'enum' keys
        """
        for device in devices:
            device_id = device.get("id")
            device_enum = device.get("enum")
            if device_id and device_enum:
                self._registered_devices[device_id] = device_enum
                _LOGGER.debug(
                    "Registered existing device %s with enum %s", device_id, device_enum
                )

    def remove_known_device(self, device_id: str) -> None:
        """Remove a device from the registered entities.

        After removal, messages from this device will be treated as unknown.
        """
        self._registered_devices.pop(device_id, None)
        self._premium_devices.discard(device_id)
        _LOGGER.debug("Removed device %s from registered entities", device_id)

    def register_entity(self, device_id: str, device_enum: str) -> None:
        """Register that an entity exists for this device ID with its enum."""
        self._registered_devices[device_id] = device_enum
        _LOGGER.debug(
            "Registered entity for device %s with enum %s", device_id, device_enum
        )

    def register_remote(
        self,
        remote_id: str,
        remote_enum: str | None,
        motor_id: str,
        motor_enum: str,
    ) -> None:
        """Register a remote-to-motor binding (ref-counted for multi-entity safety).

        Called from cover_entity.async_added_to_hass (Phase 12) when subentry
        carries CONF_REMOTE_ID. Adds the remote to _registered_devices so
        inbound frames from it are recognized as known (suppressing the
        unknown-device warning), and populates the reverse-lookup for triple
        dispatch.

        The remote is stored in _registered_devices with the MOTOR's enum —
        this suppresses the "unknown device" warning for the remote's own
        frames without burning a new enum slot (the motor's enum is already
        present; de-duplication in initialize_next_device_enum's set
        eliminates the collision). _remote_to_motor is the authoritative
        discriminator between remote and motor frames; do NOT rely on
        _registered_devices to tell them apart.

        remote_enum is the 2-char channel selector from frame[2:4]. Pass None
        for legacy single-channel binds that predate CONF_REMOTE_ENUM — they
        are stored under the (None, remote_id) slot and the wildcard fallback
        in Gate 3 / bound_motor_for resolves them correctly.
        """
        key = (remote_enum, remote_id)
        # Observability only (WR-03): warn when an existing remote→motor
        # binding is overwritten with a DIFFERENT motor, so a misconfig
        # (re-bind, or a double async_added_to_hass) leaves a log trail.
        # This does NOT reject or alter the binding — binding policy is
        # deliberately deferred to Phase 15 (D-07).
        existing = self._remote_to_motor.get(key)
        if existing is not None and existing != motor_id:
            _LOGGER.warning(
                "Remote %s re-bound from motor %s to %s",
                remote_id,
                existing,
                motor_id,
            )
        self._registered_devices[remote_id] = motor_enum
        self._remote_to_motor[key] = motor_id
        self._remote_ref_counts[key] = self._remote_ref_counts.get(key, 0) + 1
        _LOGGER.debug(
            "Registered remote %s (enum=%s) -> motor %s (enum=%s, ref=%d)",
            remote_id,
            remote_enum,
            motor_id,
            motor_enum,
            self._remote_ref_counts[key],
        )

    def unregister_remote(self, remote_id: str, remote_enum: str | None) -> None:
        """Remove a remote binding (ref-counted; only removes when count reaches 0).

        Called from cover_entity and event_entity async_on_remove (Phase 12/13).
        Unregistering an unknown or zero-count key is a safe no-op.

        remote_enum must match the value passed to register_remote — i.e. the
        channel enum from CONF_REMOTE_ENUM (or None for legacy binds).
        """
        key = (remote_enum, remote_id)
        count = self._remote_ref_counts.get(key, 0)
        if count > 1:
            self._remote_ref_counts[key] = count - 1
            _LOGGER.debug(
                "Unregistered remote %s (enum=%s, ref=%d, still active)",
                remote_id,
                remote_enum,
                count - 1,
            )
            return
        self._remote_to_motor.pop(key, None)
        self._remote_ref_counts.pop(key, None)
        # Only remove from _registered_devices when NO other channel of this
        # hardware id is still bound — a sibling channel of the same physical
        # remote must keep its known-id status in _registered_devices.
        if not self._is_bound_remote_id(remote_id):
            self._registered_devices.pop(remote_id, None)
        _LOGGER.debug(
            "Unregistered remote %s (enum=%s, fully removed)", remote_id, remote_enum
        )

    async def learn_remote_and_wait(
        self, timeout: float = LEARN_REMOTE_TIMEOUT
    ) -> str | None:
        """Open a listening window; return the first unknown device_id seen, or None.

        "Unknown" means NOT in _registered_devices (not an enrolled motor,
        not an already-registered remote). All binding policy (reject
        already-a-motor, already-bound-elsewhere) lives in Phase 15's flow.

        Returns the raw 6-char hex device_id string, or None on timeout or
        disconnect.
        """
        if self._learn_remote_future and not self._learn_remote_future.done():
            _LOGGER.warning("learn_remote_and_wait already in progress")
            return None

        self._learn_remote_future = asyncio.get_running_loop().create_future()
        try:
            return await asyncio.wait_for(self._learn_remote_future, timeout=timeout)
        except TimeoutError:
            _LOGGER.debug("learn_remote_and_wait: timeout after %.1fs", timeout)
            return None
        except ConnectionError:
            _LOGGER.warning("learn_remote_and_wait aborted — serial port disconnected")
            return None
        finally:
            self._learn_remote_future = None

    async def learn_remote_raw_and_wait(
        self, timeout: float = LEARN_REMOTE_CAPTURE_TIMEOUT
    ) -> tuple[str, str] | None:
        """Open a raw-capture listening window; return (device_enum, device_id) or None.

        Unlike learn_remote_and_wait(), resolves on ANY device press — enrolled
        motors and already-bound remotes included. All binding policy lives in
        the caller (Phase 15 flow, D-07). Returns (device_enum, device_id) —
        the channel-distinguishing pair — or None on timeout or disconnect.
        """
        if self._learn_remote_raw_future and not self._learn_remote_raw_future.done():
            _LOGGER.warning("learn_remote_raw_and_wait already in progress")
            return None

        self._learn_remote_raw_future = asyncio.get_running_loop().create_future()
        try:
            return await asyncio.wait_for(
                self._learn_remote_raw_future, timeout=timeout
            )
        except TimeoutError:
            _LOGGER.debug("learn_remote_raw_and_wait: timeout after %.1fs", timeout)
            return None
        except ConnectionError:
            _LOGGER.warning(
                "learn_remote_raw_and_wait aborted — serial port disconnected"
            )
            return None
        finally:
            self._learn_remote_raw_future = None

    def is_registered_motor(self, device_id: str) -> bool:
        """Return True if device_id is an enrolled motor (not a bound remote).

        Public accessor for the config-flow binding policy so the flow does not
        reach into the private registration dicts (WR-05).

        The `device_id not in self._remote_to_motor` half of the old check was
        always True once _remote_to_motor switched to tuple keys (a bare str
        never equals a tuple key). Replaced with _is_bound_remote_id so the
        remote-exclusion guard continues to work correctly (cross-AI review HIGH #1).
        The `device_id in self._registered_devices` membership check MUST remain:
        without it, an unknown id would return True and break the Case-A motor
        rejection at config_flow pairing (never collapse to `not _is_bound_remote_id`).
        """
        return device_id in self._registered_devices and not self._is_bound_remote_id(
            device_id
        )

    def bound_motor_for(self, remote_enum: str | None, remote_id: str) -> str | None:
        """Return the motor a remote channel is bound to, or None if unbound.

        Public accessor over `_remote_to_motor` for the config-flow binding
        policy (WR-05). Tries (remote_enum, remote_id) first; on miss falls
        back to the legacy (None, remote_id) slot for pre-v1.4 single-channel
        binds persisted without CONF_REMOTE_ENUM.
        """
        motor = self._remote_to_motor.get((remote_enum, remote_id))
        if motor is None:
            # Wildcard fallback for legacy binds without a stored enum.
            motor = self._remote_to_motor.get((None, remote_id))
        return motor

    def bound_motor_match(
        self, remote_enum: str | None, remote_id: str
    ) -> tuple[str | None, str]:
        """Return (motor_id, match_kind) for a remote channel, or (None, "none").

        Sibling accessor to `bound_motor_for` used by the config-flow Case-B
        policy (Plan 17-05) to distinguish a genuine exact-channel collision
        (match_kind == "specific") from a legacy-sibling collision via the
        (None, id) wildcard fallback (match_kind == "wildcard").

        `bound_motor_for` is retained unchanged for callers that only need the
        motor id (routing-oriented legacy tests call it and assert a bare motor
        id).  This accessor is the mechanism that lets Case B allow the
        v1.3-upgrade sibling bind instead of rejecting it.

        match_kind values:
          "specific" — the exact (remote_enum, remote_id) key is registered.
          "wildcard" — the specific key missed; the (None, remote_id) legacy
                       slot matched (a pre-v1.4 enum-agnostic bind).
          "none"     — neither key matched; the channel is unbound.
        """
        motor = self._remote_to_motor.get((remote_enum, remote_id))
        if motor is not None:
            return (motor, "specific")
        # Wildcard fallback for legacy binds without a stored enum.
        motor = self._remote_to_motor.get((None, remote_id))
        if motor is not None:
            return (motor, "wildcard")
        return (None, "none")

    async def verify_device(self, *, heartbeat_probe: bool = False) -> bool:
        """Verify this is a Schellenberg USB stick by sending !? command.

        Returns True if verification succeeds, False otherwise.
        """
        if self._verify_future and not self._verify_future.done():
            _LOGGER.warning("Device verification already in progress")
            return False

        _LOGGER.debug("Verifying Schellenberg USB device")
        self._verify_future = asyncio.get_running_loop().create_future()

        try:
            # Heartbeat probe is exempt from the outbound traffic stamp so it
            # does not feed its own skip window (review finding 2).
            await self.send_command(CMD_VERIFY, track_traffic=not heartbeat_probe)

            # Wait for verification response with timeout
            result = await asyncio.wait_for(self._verify_future, timeout=VERIFY_TIMEOUT)
        except TimeoutError:
            _LOGGER.error("Device verification timeout - device did not respond to !?")
            return False
        except ConnectionError:
            _LOGGER.warning("Device verification aborted - serial port disconnected")
            return False
        else:
            _LOGGER.info("Device verification successful")
            return result
        finally:
            self._verify_future = None

    def _safe_resolve_future(
        self,
        future: asyncio.Future[Any] | None,
        result: Any = None,
        *,
        exception: BaseException | None = None,
    ) -> None:
        """Resolve a future safely, ignoring already-done futures.

        Guards against asyncio.InvalidStateError from double-resolution
        (e.g. a late serial frame landing in the same tick as a disconnect).
        """
        if future is None or future.done():
            return
        if exception is not None:
            future.set_exception(exception)
        else:
            future.set_result(result)

    @callback
    def _update_status(self) -> None:
        """Update device status and notify listeners."""
        async_dispatcher_send(self.hass, SIGNAL_STICK_STATUS_UPDATED)

    def update_connection_status(self, connected: bool) -> None:
        """Update connection status (called from protocol)."""
        if not connected:
            # Teardown is naturally idempotent (review finding 1):
            # - cancel on None/done task is skipped by the guard
            # - drain on empty queue: while loop exits immediately
            # - _safe_resolve_future on None/done future: returns early
            # So heartbeat-timeout, connection_lost, and disconnect() can all
            # call this in any order without double-draining or double-cancelling.
            self._is_connected = False
            # Cancel tasks before draining queue (D-05 ordering)
            if self._retry_worker_task and not self._retry_worker_task.done():
                self._retry_worker_task.cancel()
            self._retry_worker_task = None
            if self._heartbeat_task and not self._heartbeat_task.done():
                self._heartbeat_task.cancel()
            self._heartbeat_task = None
            # Cancel any pending reconnect callback so a mid-backoff disconnect
            # does not reopen the port after teardown (CR-01).
            if self._reconnect_handle is not None:
                self._reconnect_handle.cancel()
                self._reconnect_handle = None
            # Drain stale commands so they don't replay on reconnect (SC#2)
            while not self._retry_queue.empty():
                try:
                    self._retry_queue.get_nowait()
                    self._retry_queue.task_done()
                except asyncio.QueueEmpty:
                    break
            # Fail all pending futures immediately so suspended flows return
            # within seconds instead of hanging for the full timeout (D-10).
            err = ConnectionError("Serial port disconnected")
            self._safe_resolve_future(self._pairing_future, exception=err)
            self._safe_resolve_future(self._verify_future, exception=err)
            self._safe_resolve_future(self._device_id_future, exception=err)
            self._safe_resolve_future(self._learn_remote_future, exception=err)
            self._safe_resolve_future(self._learn_remote_raw_future, exception=err)
            self._safe_resolve_future(self._delegation_future, exception=err)
            # Teardown dedup timers (idempotent — clearing an empty dict is a no-op)
            for handle in self._dedup_handles.values():
                handle.cancel()
            self._dedup_handles.clear()
            self._dedup_cache.clear()
        else:
            self._is_connected = True
        self._update_status()

    @property
    def is_connected(self) -> bool:
        """Return whether the USB stick is connected."""
        return self._is_connected

    @property
    def device_version(self) -> str | None:
        """Return the device firmware version."""
        return self._device_version

    @property
    def device_mode(self) -> str | None:
        """Return the device mode (boot, initial, or listening)."""
        return self._device_mode

    @property
    def hub_id(self) -> str | None:
        """Return the hub device ID."""
        return self._hub_id

    @property
    def ignore_unknown(self) -> bool:
        """Return whether unknown-device signals are demoted to DEBUG."""
        return self._ignore_unknown

    @ignore_unknown.setter
    def ignore_unknown(self, value: bool) -> None:
        """Set whether unknown-device signals are demoted to DEBUG."""
        self._ignore_unknown = value

    # LED Control Methods
    async def led_on(self) -> None:
        """Turn the USB stick LED on."""
        _LOGGER.debug("Turning LED on")
        await self.send_command(CMD_LED_ON)

    async def led_off(self) -> None:
        """Turn the USB stick LED off."""
        _LOGGER.debug("Turning LED off")
        await self.send_command(CMD_LED_OFF)

    async def led_blink(self, count: int = 5) -> None:
        """Blink the USB stick LED a specific number of times.

        Args:
            count: Number of times to blink (1-9)

        """
        blink_commands = {
            1: CMD_LED_BLINK_1,
            2: CMD_LED_BLINK_2,
            3: CMD_LED_BLINK_3,
            4: CMD_LED_BLINK_4,
            5: CMD_LED_BLINK_5,
            6: CMD_LED_BLINK_6,
            7: CMD_LED_BLINK_7,
            8: CMD_LED_BLINK_8,
            9: CMD_LED_BLINK_9,
        }

        if count not in blink_commands:
            _LOGGER.error("Invalid blink count %d. Must be 1-9", count)
            return

        _LOGGER.debug("Blinking LED %d times", count)
        await self.send_command(blink_commands[count])

    # Device Calibration Methods
    async def set_upper_endpoint(self, device_enum: str) -> None:
        """Set the upper endpoint for a blind device.

        Args:
            device_enum: The device enumerator (hex string like "10")

        """
        # Format: ssXX9AAZZZ
        # XX = device enum, 9 = number of messages, AA = command, ZZZ = padding
        command = f"{CMD_TRANSMIT}{device_enum}9{CMD_SET_UPPER_ENDPOINT}0000"
        _LOGGER.debug("Setting upper endpoint for device %s: %s", device_enum, command)
        await self.send_command(command)

    async def set_lower_endpoint(self, device_enum: str) -> None:
        """Set the lower endpoint for a blind device.

        Args:
            device_enum: The device enumerator (hex string like "10")

        """
        # Format: ssXX9AAZZZ
        # XX = device enum, 9 = number of messages, AA = command, ZZZ = padding
        command = f"{CMD_TRANSMIT}{device_enum}9{CMD_SET_LOWER_ENDPOINT}0000"
        _LOGGER.debug("Setting lower endpoint for device %s: %s", device_enum, command)
        await self.send_command(command)

    async def allow_pairing_on_device(
        self,
        device_enum: str,
        *,
        track_retry: bool = True,
    ) -> None:
        """Make a device listen to a new remote's ID.

        Args:
            device_enum: The device enumerator (hex string like "10")
            track_retry: When False, the CMD_ALLOW_PAIRING frame bypasses the
                retry-queue capture so a late tE cannot re-fire the handshake
                outside the ~10s learn window (REVIEWS finding 1).

        """
        # Format: ssXX9AAZZZ
        # XX = device enum, 9 = number of messages, AA = command, ZZZ = padding
        command = f"{CMD_TRANSMIT}{device_enum}9{CMD_ALLOW_PAIRING}0000"
        _LOGGER.debug("Allowing pairing on device %s: %s", device_enum, command)
        await self.send_command(command, track_retry=track_retry)

    async def manual_up(self, device_enum: str) -> None:
        """Manually move blind up (simulates holding button).

        Args:
            device_enum: The device enumerator (hex string like "10")

        """
        # Format: ssXX9AAZZZ
        # XX = device enum, 9 = number of messages, AA = command, ZZZ = padding
        command = f"{CMD_TRANSMIT}{device_enum}9{CMD_MANUAL_UP}0000"
        _LOGGER.debug("Manual up for device %s: %s", device_enum, command)
        await self.send_command(command)

    async def manual_down(self, device_enum: str) -> None:
        """Manually move blind down (simulates holding button).

        Args:
            device_enum: The device enumerator (hex string like "10")

        """
        # Format: ssXX9AAZZZ
        # XX = device enum, 9 = number of messages, AA = command, ZZZ = padding
        command = f"{CMD_TRANSMIT}{device_enum}9{CMD_MANUAL_DOWN}0000"
        _LOGGER.debug("Manual down for device %s: %s", device_enum, command)
        await self.send_command(command)

    # USB Stick System Commands
    async def get_device_id(self) -> str | None:
        """Get the USB stick's unique device ID.

        Returns the device ID string or None if request fails.
        """
        if self._device_id_future and not self._device_id_future.done():
            _LOGGER.warning("Device ID request already in progress")
            return None

        _LOGGER.debug("Requesting device ID")
        self._device_id_future = asyncio.get_running_loop().create_future()

        try:
            # Send the request command
            await self.send_command(CMD_GET_DEVICE_ID)

            # Wait for device ID response with timeout
            device_id = await asyncio.wait_for(
                self._device_id_future, timeout=DEVICE_ID_TIMEOUT
            )
        except TimeoutError:
            _LOGGER.error("Device ID request timeout - device did not respond")
            return None
        except ConnectionError:
            _LOGGER.warning("Device ID request aborted - serial port disconnected")
            return None
        else:
            _LOGGER.info("Device ID retrieved successfully: %s", device_id)
            return device_id
        finally:
            self._device_id_future = None

    async def echo_on(self) -> None:
        """Enable local echo on the USB stick."""
        _LOGGER.debug("Enabling local echo")
        await self.send_command(CMD_ECHO_ON)

    async def echo_off(self) -> None:
        """Disable local echo on the USB stick."""
        _LOGGER.debug("Disabling local echo")
        await self.send_command(CMD_ECHO_OFF)

    async def enter_bootloader_mode(self) -> None:
        """Enter bootloader mode (B:0)."""
        _LOGGER.debug("Entering bootloader mode")
        await self.send_command(CMD_ENTER_BOOTLOADER)

    async def enter_initial_mode(self) -> None:
        """Enter initial mode (B:1)."""
        _LOGGER.debug("Entering initial mode")
        await self.send_command(CMD_ENTER_INITIAL)

    async def reboot_stick(self) -> None:
        """Reboot the USB stick (only available in bootloader mode)."""
        _LOGGER.debug("Rebooting USB stick")
        await self.send_command(CMD_REBOOT)

    async def disconnect(self) -> None:
        """Disconnect from the serial port."""
        # Latch _closed FIRST so any reconnect callback that fires in the same
        # tick is gated out by connect()'s early-return (CR-01).
        self._closed = True
        # Route teardown through the single chokepoint: cancels the retry worker +
        # heartbeat AND drains the queue, idempotently (review finding 1).
        # A transport that never fires connection_lost (e.g. a MagicMock in tests)
        # is handled correctly because the drain does not depend on connection_lost.
        self.update_connection_status(False)

        # _stop_pairing_task is not handled by the chokepoint — cancel it here.
        if self._stop_pairing_task and not self._stop_pairing_task.done():
            self._stop_pairing_task.cancel()
            self._stop_pairing_task = None

        if self._transport:
            # Issue #50 diagnostics: read by connection_lost.
            self._local_close_reason = "disconnect"
            self._transport.close()
            self._transport = None
            _LOGGER.info("Disconnected from Schellenberg USB stick")


class SchellenbergProtocol(asyncio.Protocol):
    """Serial protocol for reading newline-terminated messages."""

    def __init__(
        self, message_callback: Callable[[str], None], api: SchellenbergUsbApi
    ) -> None:
        """Initialize the protocol."""
        self.message_callback = message_callback
        self.api = api
        self.buffer = ""
        self.transport: asyncio.Transport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Called when a connection is made."""
        self.transport = transport  # type: ignore[assignment]

    def data_received(self, data: bytes) -> None:
        """Called with new data from the serial port."""
        _LOGGER.debug("Received from serial device: %s", data)
        self.buffer += data.decode("ascii", errors="ignore")
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            if line.strip():
                _LOGGER.debug("Parsed message from serial device: %s", line.strip())
                self.message_callback(line.strip())

    def connection_lost(self, exc: Exception | None) -> None:
        """Called when the connection is lost."""
        _LOGGER.warning(
            "Serial port connection lost: %s (%s)",
            exc,
            self.api._connection_loss_context(),
        )
        self.api.update_connection_status(False)
        # Clear the stale transport reference before scheduling so the
        # connect() re-entrancy guard cannot wedge on a transport that
        # reports is_closing()==False after an abrupt loss (WR-02).
        self.api._transport = None
        # Route through the shared single-flight chokepoint (CR-01/WR-04):
        # increments _reconnect_attempts once and stores the TimerHandle.
        # Uses hass.loop (not asyncio.get_running_loop()) because this
        # transport callback may be invoked synchronously without a running loop.
        self.api._schedule_reconnect()
