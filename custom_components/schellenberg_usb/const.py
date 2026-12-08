"""Constants for the Schellenberg USB integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .api import SchellenbergUsbApi

# The domain of your integration. Should be unique.
DOMAIN = "schellenberg_usb"

# Type alias for config entry with runtime data
type SchellenbergConfigEntry = ConfigEntry[SchellenbergUsbApi]

# Platform setup order matters for ref-count correctness: cover MUST precede
# event so that cover entity register_remote (ref_count→1) runs before
# event entity register_remote (ref_count→2). If event loaded first and
# then failed during setup, ref_count would drop back to 0 on removal
# before cover ever registered, stranding the cover dispatcher subscription.
PLATFORMS = ["cover", "event", "sensor", "switch"]

# Subentry types
SUBENTRY_TYPE_LED = "led"
SUBENTRY_TYPE_HUB = "hub"
SUBENTRY_TYPE_BLIND = "blind"

# Configuration keys
CONF_SERIAL_PORT = "serial_port"
CONF_DEVICE_NAME = "device_name"
CONF_IGNORE_UNKNOWN = "ignore_unknown"

# Data keys
DATA_API_INSTANCE = "api_instance"
DATA_UNSUB_DISPATCHER = "unsub_dispatcher"

# Device commands (Schellenberg protocol) - for controlling devices
CMD_STOP = "00"  # 0x00 - Stop
CMD_UP = "01"  # 0x01 - Up
CMD_DOWN = "02"  # 0x02 - Down
CMD_ALLOW_PAIRING = "40"  # 0x40 - Allow Pairing (make device listen to new remote)
CMD_MANUAL_UP = "41"  # 0x41 - Manual Up (as long as button held)
CMD_MANUAL_DOWN = "42"  # 0x42 - Manual Down (as long as button held)
CMD_PAIR = "60"  # 0x60 - Pair with device / Change rotation direction

# NOTE: There is no separate handheld-remote command space. A bound physical
# remote's RF frames carry the command at message[10:12] in the SAME stick
# scheme as above (00=stop, 01=up, 02=down); the earlier v1.2.3 "82/83/84"
# codes were consecutive values of the rolling message counter at
# message[12:16] mis-sliced as the command
# (debug/resolved/remote-incrementing-cmd-codes.md).

CMD_SET_UPPER_ENDPOINT = "61"  # 0x61 - Set upper endpoint
CMD_SET_LOWER_ENDPOINT = "62"  # 0x62 - Set lower endpoint

# Sensor status codes
SENSOR_WINDOW_HANDLE_0 = "1A"  # 0x1A - Window handle at 0°
SENSOR_WINDOW_HANDLE_90 = "1B"  # 0x1B - Window handle at 90°
SENSOR_WINDOW_HANDLE_180 = "3B"  # 0x3B - Window handle at 180°

# Motor events from stick (same as some commands)
EVENT_STARTED_MOVING_UP = "01"
EVENT_STARTED_MOVING_DOWN = "02"
EVENT_STOPPED = "00"

# USB Stick system commands (prefixed with !)
CMD_VERIFY = "!?"  # Get version and current mode
CMD_ENTER_BOOTLOADER = "!B"  # Enter B:0 bootloader mode
CMD_ENTER_INITIAL = "!G"  # Enter B:1 initial mode
CMD_GET_TRANSCEIVER = "!F"  # Get transceiver info (Si446x)
CMD_REBOOT = "!R"  # Reboot device (only in B:0)
CMD_ECHO_ON = "!E1"  # Enable local echo
CMD_ECHO_OFF = "!E0"  # Disable local echo

# USB Stick lowercase commands (for various functions)
CMD_LED_ON = "so+"  # Turn LED on
CMD_LED_OFF = "so-"  # Turn LED off
CMD_LED_BLINK_1 = "so1"  # Blink LED 1 time
CMD_LED_BLINK_2 = "so2"  # Blink LED 2 times
CMD_LED_BLINK_3 = "so3"  # Blink LED 3 times
CMD_LED_BLINK_4 = "so4"  # Blink LED 4 times
CMD_LED_BLINK_5 = "so5"  # Blink LED 5 times
CMD_LED_BLINK_6 = "so6"  # Blink LED 6 times
CMD_LED_BLINK_7 = "so7"  # Blink LED 7 times
CMD_LED_BLINK_8 = "so8"  # Blink LED 8 times
CMD_LED_BLINK_9 = "so9"  # Blink LED 9 times
CMD_GET_DEVICE_ID = "sr"  # Get device ID
CMD_GET_PARAM_P = "sp"  # Get parameters P
CMD_GET_PARAM_Q = "sq"  # Get parameters Q
CMD_GET_PARAM_V = "sv"  # Get parameters V
CMD_GET_PARAM_W = "sw"  # Get parameters W
CMD_GET_SG = "sg"  # Unknown function

# Command prefixes
CMD_TRANSMIT = "ss"  # Schellenberg transmit prefix for device commands

# Dispatcher signals
SIGNAL_DEVICE_EVENT = f"{DOMAIN}_device_event"
SIGNAL_DEVICE_PAIRED = f"{DOMAIN}_device_paired"
SIGNAL_PAIRING_STARTED = f"{DOMAIN}_pairing_started"
SIGNAL_PAIRING_TIMEOUT = f"{DOMAIN}_pairing_timeout"
SIGNAL_STICK_STATUS_UPDATED = f"{DOMAIN}_stick_status_updated"
SIGNAL_CALIBRATION_COMPLETED = f"{DOMAIN}_calibration_completed"
SIGNAL_REMOTE_EVENT = f"{DOMAIN}_remote_event"
# Used as: f"{SIGNAL_REMOTE_EVENT}_{motor_id}"

# Device verification
VERIFY_TIMEOUT = 5  # seconds to wait for verification response
# Expected response format: RFTU_V20 F:20180510_DFBD B:1

# Delegation pairing constants (Phase 14)
# Deadline for the CMD_PAIR + CMD_ALLOW_PAIRING handshake: the user is already
# present and ready, so a short timeout surfaces wedged-handshake errors quickly
# instead of making the operator wait through the full pairing window (A3).
DELEGATION_TIMEOUT = 30  # seconds — asyncio.wait_for handshake deadline
# Visual feedback blink count during the delegation handshake window;
# 3 blinks are enough to signal activity without overwhelming the user.
DELEGATION_BLINK_COUNT = 3  # blinks (valid range 1..9 for led_blink)

# Pairing constants
PAIRING_TIMEOUT = 120  # seconds to wait for pairing response
PAIRING_DEVICE_ENUM_START = 0x10  # Start from 0x10 for new devices
# Usable device enum slots: PAIRING_DEVICE_ENUM_START (0x10) through
# MAX_DEVICE_ENUM (0xFF) inclusive = 240 concurrent device slots.
MAX_DEVICE_ENUM = 0xFF  # Inclusive upper bound for device enumerators
DEVICE_ID_TIMEOUT = 5  # seconds to wait for device-id response

# Calibration constants
CALIBRATION_TIMEOUT = 300  # Maximum 5 minutes (300 seconds) for calibration
CONF_OPEN_TIME = "open_time"  # Time it takes to open (up) in seconds
CONF_CLOSE_TIME = "close_time"  # Time it takes to close (down) in seconds
CONF_DEVICE_ID = "device_id"  # Device ID for calibration

# Timed calibration guards (D-08 / D-09)
CAL_MAX_TRAVEL_TIME = 120  # seconds — reject "walked away" runs (D-08)
CAL_MIN_TRAVEL_TIME = 2  # seconds — reject double-press/misfire (D-09)

# Calibration storage contract (cover platform) — Phase 9: moved from
# cover.py. These are the persisted-format contract; values must never
# change (a different key/version loses or migrates stored data).
_CAL_STORE_VERSION = 1
_CAL_STORE_KEY = f"{DOMAIN}_calibration"
_HASS_DATA_KEY = f"{DOMAIN}_cal_persistence"
_DATA_STORE = "store"
_DATA_CACHE = "cache"

# Manual-add device mode flag (stored in subentry.data)
CONF_BIDIRECTIONAL = "bidirectional"  # bool; False = timed/non-bidirectional

# Premium tube motors (Funk-Rollladenmotor PREMIUM, tested: 21106).
# Subentries of these motors carry CONF_MOTOR_TYPE = MOTOR_TYPE_PREMIUM_TUBE;
# all premium-specific frame handling is gated on that marker so other motor
# types are never affected. Frame layout (after the "ss" prefix):
#   enum(2) id(6) "1F" kind(2) value(2) "00" rssi(2)
#   kind "82": status, value 00 = stopped, 01 = moving up, 02 = moving down
#   kind "FE": reply to a ping (value = signal strength seen by the motor)
CONF_MOTOR_TYPE = "motor_type"
MOTOR_TYPE_PREMIUM_TUBE = "premium_tube"
PREMIUM_TUBE_MODELS = ("21106",)  # models verified on real hardware
CMD_PREMIUM = "1F"  # command family used by premium motors
PREMIUM_KIND_STATUS = "82"
PREMIUM_KIND_PING_REPLY = "FE"
# Ping frame ss{enum}91F0200: answered only by motors that learned the enum.
PREMIUM_PING_PAYLOAD = "0200"
PREMIUM_PING_TIMEOUT = 5.0  # seconds; real replies arrive within ~1 s
# Teach-in follows the remote: the handheld's learn pin + Stop sends "40" on
# its channel, the motor then accepts a new sender for roughly 10 seconds.
# Home Assistant waits for that frame and sends its own "40" right after.
PREMIUM_REMOTE_WAIT = 180.0  # seconds to wait for the remote's learn signal
PREMIUM_LEARN_SIGNAL_SETTLE = 1.5  # seconds after the remote's signal before "40"
# (the Smart Friends Box sends its "40" 1.4 s after the remote's)
PREMIUM_LEARN_SIGNAL_RECENT = 7.0  # an earlier learn signal still counts if younger
PREMIUM_TX_ATTEMPTS = 3  # tries for "40" when the stick reports busy (tE)
PREMIUM_TEACH_MAX_WAIT = 60.0  # seconds of pinging after "40" until an answer
# Learn mode: the motor repeats its status every 4-8 s for ~30 s after "40".
# Confirmation waits for this much silence (capped) before the final ping.
PREMIUM_LEARN_QUIET = 12.0  # seconds without a frame from the motor
PREMIUM_LEARN_MAX_WAIT = 90.0  # seconds cap for the quiet wait
CONF_MOTOR_MODEL = "motor_model"  # article number chosen at pairing, e.g. "21106"
CONF_INITIAL_POSITION = "initial_position"  # int 0-100; timed motors only

# Phase 8: Async robustness

# Retry queue (replaces single-slot _pending_retry_command)
RETRY_QUEUE_CAP = 16  # D-01: bounded backlog cap (commands)
RETRY_DELAY = 0.1  # seconds — same as old 100ms retry delay

# One radio frame at a time: the stick answers a frame written while it is
# still transmitting with tE and drops it, so motor commands wait for t0.
TX_ACK_TIMEOUT = 3.0  # seconds to wait for t0/tE (a frame takes ~1.2 s)
TX_ATTEMPTS = 3  # sends of one frame while the stick reports busy (tE)
TX_BUSY_DELAY = 0.5  # seconds between sends after tE

# Frozen-stick heartbeat
HEARTBEAT_INTERVAL = 120  # seconds — D-06
HEARTBEAT_TRAFFIC_WINDOW = 120  # seconds skip window — D-06/D-08
HEARTBEAT_MISS_THRESHOLD = 2  # consecutive misses before disconnect — D-07

# Reconnect backoff
RECONNECT_BACKOFF_BASE = 5  # seconds — D-09 (same as old fixed delay)
RECONNECT_BACKOFF_CAP = 300  # seconds — D-09 (~5 minutes max)

# Remote coexistence (v1.3)
# str | None; 6-char hex device id of the bound remote (subentry data key)
CONF_REMOTE_ID = "remote_id"
# str | None; 2-char hex channel enum of the bound remote (subentry data key).
# Absent on legacy single-channel binds persisted before this field existed —
# consumers MUST tolerate None (wildcard fallback), not require it.
CONF_REMOTE_ENUM = "remote_enum"

# seconds — quiet period for incrementor dedup (D-01/D-02)
REMOTE_DEDUP_WINDOW = 1.0

# seconds — learn-window default timeout (not UI-exposed)
LEARN_REMOTE_TIMEOUT = 30.0
# seconds — capture window for each press in the Phase 15 learn-by-press flow
# (each of the two double-press presses uses this timeout independently)
LEARN_REMOTE_CAPTURE_TIMEOUT = 15.0

# Remote button press → HA event type (Phase 13, D-01)
# Stick-transmit codes: 01=up, 02=down, 00=stop, 41=hold_up, 42=hold_down.
# A bound handheld remote's frames decode to these SAME codes (command at
# message[10:12]); there is no separate handheld code space (the v1.2.3
# 82/83/84 mapping was a mis-sliced rolling counter — see
# debug/resolved/remote-incrementing-cmd-codes.md).
# NOTE: the event entity does NOT fold 41/42 into up/down.
# Contrast Phase 12 cover, which normalises them for position tracking.
REMOTE_EVENT_MAP: dict[str, str] = {
    CMD_UP: "up",  # "01"
    CMD_DOWN: "down",  # "02"
    CMD_STOP: "stop",  # "00"
    CMD_MANUAL_UP: "hold_up",  # "41"
    CMD_MANUAL_DOWN: "hold_down",  # "42"
}
