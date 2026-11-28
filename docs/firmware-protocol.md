# Firmware serial protocol

The firmware in `firmware/rns510_emu/` turns an Arduino Uno or Nano with an MCP2515
into a scheduler for periodic CAN frames. The PC only says what to change. The
board owns all timing, so frames stay on time when the PC is busy or gone.

- Serial: 115200 baud, one command per line, line ending Newline
- CAN: 100 kbps, MCP2515 with an 8 MHz crystal, CS on D10, INT not used
- IDs and data bytes are hex, periods and durations are decimal milliseconds
- Up to 16 periodic frames, one per CAN ID
- The board boots silent. Nothing is sent until a frame is added

## Replies and events

Every command gets exactly one final line starting with `OK` or `ERR`.
Lines the board sends on its own start with:

| Prefix | Meaning |
|---|---|
| `RX <ms> <id> <dlc> <bytes>` | Frame received from the bus (with `MON 1` or `MON 2`) |
| `EVT BURST END <id>` | A burst finished and the frame went back to normal |
| `EVT WD PARK` / `EVT WD STOPPED` | The watchdog started parking the radio / stopped all frames |
| `WARN TX fail <id> total <n>` | No ACK. Usually the radio is off, asleep or CAN H/L is not connected. At most once per second |

## Commands

| Command | What it does |
|---|---|
| `ADD <id> <dlc> <ms> <bytes>` | Add or replace a periodic frame |
| `DEL <id>` | Remove it |
| `SET <id> <idx> <byte>` | Change one byte |
| `DATA <id> <bytes>` | Replace all bytes |
| `PER <id> <ms>` | Change the period |
| `EN <id\|ALL>` / `DIS <id\|ALL>` | Enable / disable |
| `CTR <id> <a> <b> <step>` | Rolling counter: byte a += step (hex) per frame, byte b mirrors a (step 0 = off) |
| `TX <id> <dlc> <bytes>` | Send once |
| `BURST <id> <ms> <dur> <bytes>` | Send at `<ms>` for `<dur>` ms, then restore the frame |
| `BEND` | End a running burst now |
| `TIME <hh> <mm> <ss>` / `TIME OFF` | Run the clock on `0x65D` (adds the frame if missing) |
| `WD <sec> <id> <idx> <byte> <hold ms>` | Watchdog, see below. `WD 0` turns it off |
| `STOP` | Disable all frames |
| `CLR` | Delete all frames |
| `LIST` | Print the frame table |
| `STAT` | Counters: `tx_ok`, `tx_fail`, `rx`, `rx_dropped` |
| `MON <0\|1\|2>` | Print received frames: 0 off, 1 all, 2 changes only |
| `PING`, `VER`, `HELP` | |

## Example: wake the radio

```
ADD 575 4 200 C7 00 00 20     ignition RUN
ADD 531 4 50 00 00 00 00      reverse frame, off
CTR 531 2 3 10                its rolling counter
TIME 12 30 00                 clock
MON 2
```

Wheel button press (next track): `BURST 5C1 100 250 02 00 00 60`

## Watchdog

`WD 10 575 0 10 3000` means: if no command arrives for 10 s, write `10` (ignition OFF)
into byte 0 of `0x575`, keep sending for 3000 ms, then disable every frame so the
radio can sleep. It fires once. Any new command cancels a running park, and the PC
arms it again when it is back. The app arms it after connecting and keeps it fed
with `STAT`.

## Notes

- Opening the serial port resets the board, so all frames stop for about 2 s.
- Lines longer than 79 characters give `ERR line too long`.
- At most 2 received frames are handled per loop so periodic frames stay on time.
  If the serial buffer is full, received frames are dropped and counted in `rx_dropped`.
