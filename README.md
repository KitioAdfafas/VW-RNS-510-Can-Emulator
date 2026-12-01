# RNS 510 Bench Emulator

[![Tests](https://github.com/KitioAdfafas/VW-RNS-510-Can-Emulator/actions/workflows/tests.yml/badge.svg)](https://github.com/KitioAdfafas/VW-RNS-510-Can-Emulator/actions/workflows/tests.yml)

Run a VW RNS 510 navigation radio on your desk, without the car. An Arduino with an
MCP2515 CAN board plays the part of the car on the Infotainment CAN bus. A Python
app on the PC tells it what to send and shows what the radio reports back.

```
PC app  <--USB 115200-->  Arduino + MCP2515  <--CAN 100 kbps-->  RNS 510
```

Built and tested on an RNS 510 from a Passat B6 (PQ46). The CAN signals were found by
sniffing the car, then confirmed one by one on the radio's CAN test menu.

## What works

Tested on the real radio:

| Function | Frame | Notes |
|---|---|---|
| Ignition Off / ACC / Run | `0x575` byte0 | Bit flags: bit0 S-Kontakt, bit1 KL15. `C7` run, `01` ACC, `10` off |
| Real sleep | | Sends off for 3 s, then stops every frame. The bus goes silent 2.5 s later |
| Reverse gear | `0x531` byte0 bit `0x20` | Opens the rear camera screen |
| Illumination KL58D | `0x635` byte0 | 0 to 100 %. 0 = lights off |
| Clock | `0x65D` | Runs on the board, synced from the PC |
| Steering wheel buttons | `0x5C1` byte0 | Next, previous, volume up and down, voice command, mute. Holding repeats |

The app also decodes what the radio tells the cluster over BAP on `0x66C`: radio on
or off, source (FM, HDD, AUX), the current FM channel, volume and mute.

## Hardware

- Arduino Uno or Nano
- MCP2515 CAN board with an **8 MHz** crystal, termination jumper closed
- 12 V bench supply for the radio
- An RNS 510 and its quadlock connector (or a pigtail)

| MCP2515 | Arduino |
|---|---|
| VCC | 5V |
| GND | GND |
| CS | D10 |
| SO | D12 |
| SI | D11 |
| SCK | D13 |
| INT | not used |

Connect CAN-H and CAN-L from the MCP2515 to the radio's Infotainment CAN pins on the
quadlock, and give the radio permanent 12 V (KL30) and ground. Check the pinout for
your radio's connector before powering it up.

The radio and the MCP2515 are the only two nodes on the bus. Bench use only: do not
connect this to a car's live bus.

## Download (Windows, no Python needed)

Get the latest zip from [Releases](../../releases) and unzip it anywhere:

| File | What |
|---|---|
| `RNS510Emulator.exe` | The window. Add `--demo` to try it without hardware |
| `rns510-cli.exe` | Terminal mode: `rns510-cli COM4`, or `rns510-cli --demo` |
| `firmware/rns510_emu/` | Upload this to the Arduino once (step 2 below) |
| `profiles/rns510_pq46.json` | Frames and button codes. Edit it to change them |
| `THIRD_PARTY_NOTICES.txt` | Licenses of the third-party software packed into the `.exe` files (Python, pyserial, PyInstaller and others) |

Session logs are written to a `bench` folder next to the `.exe` files.

> **Antivirus and SmartScreen warnings.** The `.exe` files are built with PyInstaller
> and are not code signed. Some antivirus programs flag PyInstaller apps as suspicious
> even when they are harmless (a known false positive), and Windows SmartScreen warns
> about unsigned apps the first time they run. To get past SmartScreen, choose
> **More info**, then **Run anyway**. If you would rather not trust a prebuilt file,
> run the app from source (below) or build the `.exe` yourself: the result is the same.

## Setup from source

1. Install Python 3 with Tkinter (the normal Windows installer has it), then
   ```
   python -m pip install -r requirements.txt
   ```
2. Upload the firmware once. Open `firmware/rns510_emu/rns510_emu.ino` in the
   [Arduino IDE](https://www.arduino.cc/en/software), install the **MCP_CAN**
   library by coryjfowler, pick your board and upload. The app needs firmware 1.2 or
   newer and says so if the board has an older one.
3. Close the Arduino Serial Monitor. Only one program can hold the COM port.

## Running

```
python -m rns510 --demo          try it without hardware (simulated board and radio)
python -m rns510                 the window
python -m rns510 --cli COM4      terminal mode (type help)
```

Connecting resets the board, so the radio briefly loses all frames. After
connecting nothing is sent until you choose ACC or Run.

**Park radio and stop** sends ignition off for 3 s, then stops every frame so the
radio really goes to sleep. It also works right after connecting, for a radio left on
by an earlier session.

**Park the radio when the app closes or loses the PC** (on by default): closing the
window parks the radio first. If the app crashes or the cable is pulled, the board
parks it on its own after 10 s without a command from the PC.

Every session is logged to `bench/<date>.log`. **Save capture** writes the frames
received from the radio as CSV (format in [docs/can-signals.md](docs/can-signals.md)).

## How it works

The board owns all timing. The PC only says what to change, and the firmware keeps
the periodic frames and the rolling counter on `0x531` going on its own. A slow PC,
a busy USB port or a closed app never makes the radio think the car has gone away.
A watchdog on the board parks the radio if the PC goes quiet.

The frames, periods and button codes for this radio live in
`profiles/rns510_pq46.json`, so other radios of the same era can get their own profile.

## Documentation

| Page | What |
|---|---|
| [docs/can-signals.md](docs/can-signals.md) | Every CAN signal found: ignition, reverse, illumination, clock, buttons, sleep and wake, network management |
| [docs/bap.md](docs/bap.md) | The BAP messages the radio sends: source, volume, now playing, park assist |
| [docs/firmware-protocol.md](docs/firmware-protocol.md) | The board's serial commands, if you want to drive it from your own code |

## Project layout

| Path | What |
|---|---|
| `firmware/rns510_emu/` | Board firmware. Send `HELP` over serial for the commands |
| `firmware/ign_test/` | First test sketch, used to find the ignition frame |
| `rns510/` | The app: `gui.py` window, `cli.py` terminal, `emulator.py` actions, `bap.py` decoder, `link.py` serial, `sim.py` simulated board and radio |
| `profiles/rns510_pq46.json` | Frames, periods and button codes for this radio |
| `tests/` | `python -m unittest discover tests` (uses the simulator, no hardware needed) |
| `tools/bap_decode.py` | Decode BAP traffic from a capture or a session log |
| `tools/bridge.py`, `tools/send.py` | The command line bridge used during reverse engineering |
| `packaging/` | Windows `.exe` build, see below |

## Building the .exe

```
python -m pip install -r requirements.txt pyinstaller
python packaging/build_exe.py
```

The `.exe` files and the release zip are written to `dist/`.

## Not done yet

- Parking sensor view: the radio only shows it after a BAP exchange with the park
  assist unit, which the emulator does not answer yet
- Speed signal: the car never moved while it was sniffed

## Disclaimer

This is a hobby project, provided as is, with no warranty of any kind. **You use it
entirely at your own risk.** The author is not responsible for any damage to your
radio, Arduino, CAN board, power supply, vehicle or anything else, or for any data
loss, coding changes or other problems that result from using this project. That
includes mistakes in wiring, in the documentation or in the code.

- It is made for the bench. Do not connect it to a vehicle's CAN bus. Sending frames
  on a live bus can interfere with the car's modules and may affect safety systems.
- Check your connector pinout and supply voltage before powering anything up.
  Wiring errors at 12 V can destroy the radio or the Arduino.
- The CAN signals were found by reverse engineering one radio and one car. They may
  be wrong or different on yours.

Not affiliated with or endorsed by Volkswagen AG. Volkswagen, VW and RNS are
trademarks of their owners and are used here only to describe compatibility.

## License

Copyright (C) 2026 KitioAdfafas

Developed with help from Claude (Anthropic).

Licensed under [GPL-3.0](LICENSE). You can use, change and share this project,
including commercially. If you distribute a changed version, you must publish its
source under the same license. Sections 15 and 16 of the license also state that
there is no warranty and no liability for damages.

The Windows release bundles third-party software (the Python runtime, pyserial and
others), each under its own license. Their notices are in `THIRD_PARTY_NOTICES.txt`
in the release zip.
