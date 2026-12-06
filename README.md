<!-- generated-by: gsd-doc-writer -->
# Schellenberg USB+

A Home Assistant custom integration that controls Schellenberg roller-shutter motors through a Schellenberg USB Funk-Stick. Exposes each paired motor as a standard HA cover entity with time-based position tracking, plus USB stick status sensors and an LED switch.

[![HACS Custom Repository](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hrabbach/ha-schellenberg-usb-plus)
[![GitHub Release](https://img.shields.io/github/v/release/hrabbach/ha-schellenberg-usb-plus)](https://github.com/hrabbach/ha-schellenberg-usb-plus/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> Based on the original work by [Scott Downing (GimpArm)](https://github.com/GimpArm/schellenberg_usb),
> with calibration persistence introduced by
> [ohlmannmichael-ai](https://github.com/ohlmannmichael-ai/schellenberg_usb).

> **Warning:** This integration is not affiliated with Schellenberg. The developers take no responsibility for anything that happens to your devices as a result of using this software.

---

## What It Does

- Controls Schellenberg roller-shutter motors over RF via the Schellenberg USB Funk-Stick
- Supports **bidirectional motors** (ROLLODRIVE PREMIUM and similar) that send movement events back to the stick — position tracking is event-driven
- Supports **timed (non-bidirectional) motors** that never confirm movement — position tracking is purely time-based using pre-measured travel times
- **Time-based position tracking** — open/close times measured via a built-in calibration flow; drive-to-percentage works on any calibrated motor
- **Auto-pairing** — put the stick into pairing mode from the HA UI; press the pairing button on the motor within 2 minutes
- **Manual add** — add motors already paired by other remotes, or non-bidirectional motors, by entering a two-character hex enumerator: a user-chosen id that the stick uses to address that motor
- **Delegation pairing from the UI** — a motor that is paired only to a physical remote can be enrolled for the stick entirely from Home Assistant: put the motor in learn mode with the remote, and the integration sends the pairing handshake and assigns a free enumerator automatically
- **Bind a physical remote** — from a motor's **Configure** screen, bind a handheld remote by pressing its button twice; the remote then drives best-effort position tracking and a Home Assistant event entity for that motor. A multi-channel remote can bind each of its channels to a different motor independently — binding a second channel no longer collides with the first
- **USB auto-discovery** — HA detects the stick on plug-in (USB VID `16C0` / PID `05E1`, manufacturer `van ooijen`) and pre-fills the serial port
- **Stick status sensors** — connection status, firmware version, and operating mode
- **LED switch** — toggle the USB stick LED on/off from HA
- **Automatic recovery** — a heartbeat detects a stick that is connected but unresponsive and reconnects on its own; reconnection after unplugging backs off gradually (about 5 seconds up to 5 minutes)
- **Repairs notification** — Home Assistant flags a timed motor that still uses the default travel time and guides you to calibrate it
- **Ignore unknown signals** — a hub option (**Configure** on the hub) that silences log messages from devices not added to the integration, such as handheld remotes
- Local control only — no cloud dependency (`iot_class: local_push`)
- Up to 240 device slots per stick (enumerators `0x10`–`0xFF`; the integration allocates them automatically for auto-paired motors, starting at `0x10`)

---

## Requirements

- **Home Assistant** 2025.1.0 or later
- **Schellenberg USB Funk-Stick** (USB VID `16C0` / PID `05E1`, manufacturer `van ooijen`) connected to the HA host
- Serial port access — the HA host user must be able to open the serial device (typically `/dev/ttyUSB0` or `/dev/ttyACM0` on Linux)
- **HACS** (for the recommended install path)

---

## Installation

### Via HACS (recommended)

This integration is a custom HACS repository. Add it once, then install as usual:

1. Open HACS in your Home Assistant sidebar.
2. Click the **three-dot menu** (top right) and choose **Custom repositories**.
3. Enter `hrabbach/ha-schellenberg-usb-plus` as the repository and select **Integration** as the category. Click **Add**.
4. Search for **Schellenberg USB+** in the HACS list, select it, and click **Download**.
5. Restart Home Assistant when prompted.

Or use the one-click badge:

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=hrabbach&repository=ha-schellenberg-usb-plus&category=integration)

### Manual install

Copy the `custom_components/schellenberg_usb/` folder from this repository into your HA `config/custom_components/` directory, then restart Home Assistant.

---

## Quick Setup

1. Go to **Settings → Devices & Services → Add Integration** and search for **Schellenberg USB+**.
2. If the stick is already plugged in, HA may auto-discover it and pre-fill the serial port — confirm it. Otherwise, enter the port path (e.g. `/dev/ttyUSB0`).
3. Go to the newly created **Schellenberg USB+** hub and click **+ Add device**.
4. Choose **Pair automatically** (bidirectional motors), **Add manually (already paired)** (a known enumerator), or **Pair a motor that's already paired with a remote** (silent motors paired only to a handheld remote).
5. Calibrate the motor to enable accurate position tracking: open the motor's **Configure** screen and choose **Calibrate travel time**.

Full step-by-step instructions, including calibration and troubleshooting, are in [docs/GETTING-STARTED.md](docs/GETTING-STARTED.md).

---

## Device Pairing Instructions

When you choose **Pair automatically** in the HA UI, the integration signals the USB stick to accept the next RF registration frame. You must also press the pairing button on the motor itself within 2 minutes.

The exact button combination varies by motor model:

### ROLLODRIVE 65 PREMIUM / 75 PREMIUM (electric belt winders)
**Art.Nr.: 22567, 22576, 22578, 22726, 22727, 22728, 22767**

1. Press and hold the **Sun (☀)** button and the **Up (▲)** button simultaneously.
2. Hold for **5 seconds** until the LED flashes.
3. The motor is now in pairing mode — it accepts the next registration frame from the stick.

### ROLLOPOWER PLUS / STANDARD (tube motors)
**Art.Nr.: 20106, 20110, 20406, 20410, 20610, 20615, 20620, 20640, 20710, 20720, 20740**

Pairing is performed through the motor's connected Schellenberg remote or wall switch. Consult the remote's printed quick-start card for the pairing button sequence.

### Funk-Rollladenmotoren PREMIUM (radio tube motors)
**Art.Nr.: 21106, 21110, 21210, 21220, 21240**

These motors have a dedicated menu entry: **Premium radio tube motor (pair via handheld remote)**. It is verified with the **21106** only; the other article numbers are not offered yet. You need a handheld remote (e.g. 20016) the motor is already paired with.

1. Have the remote at hand. Choose the motor model and **Pair now (with the handheld remote)**. From this moment the stick listens for the remote.
2. Home Assistant shows what to do on the remote: select the blind's channel, press the **learn pin in the battery compartment**, then **Stop**. The blind usually confirms with a short back-and-forth movement. Then switch on the toggle and click **Next**.
3. As soon as the stick receives the remote's learn signal, the integration sends allow-pairing (`40`) itself, without waiting for your click, and pings until the motor answers. When it has answered, Home Assistant says so and that you can switch off pairing on the remote again. After **Next** it waits until the motor's learn mode has ended and checks again, so the pairing is known to be stored permanently (takes up to 1.5 minutes; the check already starts while the success page is shown).
4. Name the blind. Calibrate the travel times later via **Configure → Calibrate**.

Notes:

- Only `40` is sent; the pair/direction command `60` is not needed for these motors.
- The motor accepts a new sender only for a few seconds after the remote's learn signal. That is why the stick reacts to the remote's signal on its own instead of waiting for your click.
- The motor reports every movement itself (remote, Smart Friends Box or Home Assistant), so binding a remote is not needed. The blind's **Configure** menu offers **Check connection** instead.
- Before using a transmit address, the integration checks that no motor still answers on it. A motor removed from Home Assistant keeps its pairing, because the pairing is stored in the motor, not in the stick.
- A motor that already learned this stick (for example during manual tests) can be added via **Already paired with this USB stick** by entering its transmit address.
- Positions are time-based, as for the other motor types.

Protocol details for these motors: the status frame is `ss{enum}{id}1F82{state}00{rssi}` with `state` `00` stopped, `01` moving up, `02` moving down. The ping `ss{enum}91F0200` is answered with `ss{e}{id}1FFE{xx}00{rssi}` only by a motor that learned the stick on that enum; the reply enum carries the ping enum's high nibble.

### Non-bidirectional (timed) motors

Motors in this category never send a pairing response — the in-app **Pair automatically** flow waits for the motor to transmit its device ID over RF, so a silent motor that was paired only to a physical remote will time out every time.

To add a silent motor, teach it to accept commands from the stick using **wireless delegation pairing**. The easiest way is the in-app option **Pair a motor that's already paired with a remote** (see below). Alternatively, perform the delegation by hand outside the integration and then register the motor via **Add manually (already paired)**.

#### Remote-driven position tracking (best-effort)

When a timed motor has a bound physical remote registered in Home Assistant, the integration tracks position updates triggered by that remote. Because timed motors give no movement confirmation, this tracking is time-based and approximate — the position shown in HA reflects elapsed time since the button press, not a confirmed motor state. The position self-corrects the next time you open or close the motor through Home Assistant directly. If a remote press is missed (e.g. out of radio range), the position in HA will not update for that press.

Bind a remote from the motor's **Configure** screen (**Bind a remote**): press any button on the remote, then press the same button again to confirm. A remote is identified by its channel *and* its hardware id, not the id alone — so each channel of a multi-channel handheld remote can be bound to a different motor. If the same remote's other channel is already bound to a different motor, Home Assistant shows an **Add channel** confirmation instead of rejecting the bind; the other motor's existing binding is left untouched.

#### What is the device enumerator?

The two-character hex enumerator (e.g. `1A`) is a user-chosen id that the stick assigns to a motor at pairing time. It is the stick's address for that motor — not an address the motor already has. When you add a motor via **Pair automatically**, the integration allocates the lowest free enumerator starting at `10` automatically. When you add a motor via **Add manually** (after delegation pairing below), you pick a unique value yourself and enter that same value in the HA form.

#### Delegation pairing from the HA UI (recommended)

For a motor that already responds to a physical remote (for example the 5-channel Funk-Handsender, Model 20016):

1. On the hub, click **+ Add device** and choose **Pair a motor that's already paired with a remote**.
2. On the remote, select the channel for the motor, press the **P** (program) button, then press **Stop**. The motor jogs briefly to confirm it is in learn mode.
3. Within 30 seconds, press **Next**, then **Transmit**. The stick LED blinks while the integration sends the pairing handshake; the motor jogs once more to acknowledge.
4. Name the motor and set its current position. A free enumerator is assigned automatically.
5. Test by pressing **Open** in Home Assistant. A silent motor cannot confirm the pairing, so if it does not move, repeat the flow.

If the stick is busy or disconnects during the handshake you get a "Pairing command failed" error and can retry without restarting. If all slots are in use you get a "Device limit reached" error.

#### Manual wireless delegation pairing using a 5-channel remote (Funk-Handsender 5 Kanal, Model 20016)

This is the manual equivalent of the in-app flow above, for users who prefer to drive the stick directly. It teaches a motor that is already paired to a physical Schellenberg 5-channel remote to also accept commands from the USB stick. Perform these steps **before** adding the motor in Home Assistant, with HA (and the integration) either stopped or not yet owning the serial port — the raw commands below are sent directly to the port.

**Prerequisites:** The HA host must have write access to the stick's serial device (e.g. `/dev/ttyACM0` or `/dev/ttyUSB0`). Identify the correct path with `ls /dev/tty*` after plugging in the stick.

**Step 1 — Pick a unique enumerator.** Choose any two-character hex value in `02`–`FF` that is not already used by another motor in HA. Avoid `00` and `01`. Call it `XX` in the steps below (e.g. `1B`).

**Step 2 — Put the motor into programming mode using the 20016 remote.**

1. On the 20016 remote, select the channel that controls the target motor.
2. Press the remote's **P-button** (programming button) — the remote LED blinks to confirm programming mode is active.
3. Press **Stop** on the remote — the motor acknowledges with a brief jog or beep, indicating it is now in learn mode and ready to accept a new remote/stick ID.

**Step 3 — Within ~10 seconds, send the two delegation frames from the HA host.**

Replace `XX` with your chosen enumerator (e.g. `1B`) and `/dev/ttyACM0` with your actual port:

```bash
# Frame format: ss + {2-char enum} + 9 + {2-char command} + 0000
# CMD_PAIR = 60  (teach the motor to respond to enumerator XX)
echo 'ssXX9600000' > /dev/ttyACM0

# CMD_ALLOW_PAIRING = 40  (instruct the motor to accept the new pairing)
echo 'ssXX9400000' > /dev/ttyACM0
```

Concrete example for enumerator `1B`:

```bash
echo 'ss1B9600000' > /dev/ttyACM0
echo 'ss1B9400000' > /dev/ttyACM0
```

> **Frame format reference (from `api.py`):** `ss{enum:2}{repeat:1}{cmd:2}{pad:4}` where repeat is always `9` and pad is always `0000`. Total: 11 characters. Example for enum `1B`: `ss` + `1B` + `9` + `60` + `0000` = `ss1B9600000`.

**Step 4 — Confirm the motor learned the new id.** The motor acknowledges again (jog/beep). Exit programming mode on the 20016 remote by pressing the **P-button** again.

**Step 5 — Test with drive commands.** Verify the motor responds to the stick before adding it in HA:

```bash
# CMD_UP = 01
echo 'ssXX9010000' > /dev/ttyACM0
# CMD_DOWN = 02
echo 'ssXX9020000' > /dev/ttyACM0
# CMD_STOP = 00
echo 'ssXX9000000' > /dev/ttyACM0
```

**Step 6 — Add the motor in Home Assistant.** Go to **Settings → Devices & Services → Schellenberg USB+**, click **+ Add device**, and choose **Add manually (already paired)**. Enter `XX` (the same hex value used above) as the transmit address, untick **Bidirectional motor**, optionally set a name, and complete the form (you are then asked for the current position). The integration will now send all commands to that enumerator.

### General tips

- Keep the USB Funk-Stick within range (approximately 20 m indoors).
- Avoid metal obstructions between the stick and the motor.
- If pairing times out, move the stick closer and try again.
- If the model above does not match your motor, consult the printed instruction sheet included with the motor or the Schellenberg support site.

> **Note:** The integration is model-agnostic — it only needs to receive the motor's RF registration frame. Any model that emits a compatible Schellenberg pairing frame will work.

---

## Motor Types: Bidirectional vs Timed

| Type | How it works | Position tracking |
|------|-------------|-------------------|
| **Bidirectional** | Motor reports `started moving` and `stopped` events back to the stick | Event-driven — the integration starts and stops the timer automatically |
| **Timed (non-bidirectional)** | Motor gives no movement feedback | Time-based — the integration drives the motor and measures elapsed time between your button presses during calibration |

With **Pair automatically** the motor is bidirectional; **Pair a motor that's already paired with a remote** creates a timed motor; with **Add manually (already paired)** you choose via the **Bidirectional motor** checkbox when adding the device. Existing motors added before this distinction was introduced are treated as bidirectional. The premium tube motor route always creates a bidirectional motor.

---

## Entities Created

For each USB stick (hub):

| Entity type | Name | Description |
|-------------|------|-------------|
| Sensor | Connection status | Whether the serial connection to the stick is active |
| Sensor | Firmware version | Stick firmware version string |
| Sensor | Operating mode | Current stick operating mode |
| Switch | LED | Toggles the USB stick LED on or off |

For each paired motor (subentry):

| Entity type | Description |
|-------------|-------------|
| Cover | Open / close / stop / set position (position tracking requires calibration) |
| Event | Only for timed (non-bidirectional) motors with a bound physical remote — fires `up`, `down`, `stop`, `hold_up`, `hold_down` for each remote button press |

---

## Documentation

| Document | Contents |
|----------|----------|
| [docs/GETTING-STARTED.md](docs/GETTING-STARTED.md) | Full install, pairing, calibration walkthrough, and troubleshooting |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | All configuration fields, calibration constants, protocol details |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System design, component map, data flow |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Local dev setup, build commands, code style |
| [docs/TESTING.md](docs/TESTING.md) | Running tests, coverage, CI integration |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Quality gate commands and contribution guidelines |
| [CHANGELOG.md](CHANGELOG.md) | Release history |

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and the quality gate (tests, lint, type-check, and spell-check) every change must pass.

---

## License

MIT — see [LICENSE](LICENSE) for details.

Issues and feature requests: [github.com/hrabbach/ha-schellenberg-usb-plus/issues](https://github.com/hrabbach/ha-schellenberg-usb-plus/issues)
