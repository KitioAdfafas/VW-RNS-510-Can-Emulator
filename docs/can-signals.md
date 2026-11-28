# CAN signals: RNS 510 on the PQ46 Infotainment CAN

Everything here was found by sniffing a VW Passat B6 with the RNS 510 installed,
then confirmed on the bench by sending frames to the radio and reading its CAN
test menu. Bus speed is **100 kbps**, 11 bit IDs.

The car capture was taken at the radio's quadlock connector with the radio
connected, so it holds both the car's frames and the radio's own. It covers
about 7 minutes and 97,000 frames: key in, ACC, RUN, reverse gear, lights,
steering wheel buttons. The engine was never started and the car never moved,
so speed signals are not covered.

## Confirmed on the radio

| ID | DLC | Signal | Detail |
|---|---|---|---|
| `0x575` | 4 | Ignition | byte0 bit flags, see below. Default `C7 00 00 20`, 200 ms |
| `0x531` | 4 | Reverse gear | byte0 bit `0x20` = reverse, opens the rear camera screen. Bytes 2 and 3 are a rolling counter, see below. 50 ms |
| `0x635` | 3 | Illumination KL58D | byte0 = 0 to 100 decimal (`0x64` = 100 %). `00` means lights off. Default `00 00 FE`, 200 ms |
| `0x65D` | 8 | Cluster clock | see below. 1000 ms |
| `0x5C1` | 4 | Steering wheel buttons | byte0 = key code, rest `00 00 60`. See below |

### `0x575` ignition

byte0 is a set of flags, confirmed in the radio's test menu:

| Bit | Meaning |
|---|---|
| `0x01` | S-Kontakt (key inserted) |
| `0x02` | KL15 (ignition on) |
| `0x04` | KL X (load circuit), inferred from the car |
| `0x10` | Key out, inferred from the car |

The car sends `01` for ACC, `C7` for RUN and `10` for OFF. `03` and `02` also keep
the radio on, `00` shuts it down like `10`.

The radio latches the last state. Stopping `0x575` does not turn it off, it has to
see an explicit OFF value first.

byte3 is a steady `20` most of the time. In the car its bit `0x20` sometimes toggles
every 4 frames, and `A0` shows up briefly as the key goes from OFF to ACC. Meaning
unknown, a steady `20` works.

### Real sleep and wake

To put the radio to sleep: send `0x575` = `10` for about 3 s, then stop **every**
frame. The radio signals ready to sleep on `0x436` (`16 14 ..`) and the bus goes
silent about 2.5 s later.

If any frame keeps running after OFF, the radio never sleeps. It loops every
~5 s: signals sleep, gets woken by our frames, restarts network management,
probes its BAP partners and gives up again.

To wake it, `0x575` = `C7` alone is enough. The radio is back in ~250 ms. The first
two frames get no ACK, which is normal.

### `0x531` counter

`00 00 XX XX`: bytes 2 and 3 are identical and their high nibble steps by `0x10` per
frame (`00, 10, ... F0, 00`). The emulator runs this on the board.

`0x351` byte0 `02` also changes when reverse is engaged in the car, but on its own it
does nothing on the radio. `0x531` bit `0x20` is the one that matters.

### `0x65D` clock

Read the frame as a little endian 64 bit number:

| Bits | Field |
|---|---|
| 44 to 48 | hours |
| 49 to 54 | minutes |
| 55 to 60 | seconds |

The radio's clock screen follows it and ticks. The firmware runs the clock on the
board (`TIME hh mm ss`). The Uno's clock drifts, so the app resyncs it now and then.

The other bits are not needed by the radio. They sit where the known VW
"Diagnose_1" frame has a counter (bits 0 to 7), the odometer (8 to 27) and a date
(28 to 43). The emulator sends the odometer as 0.

### `0x5C1` steering wheel buttons

The car sends this frame only around button activity: the code at once on press,
every ~100 ms while held, a few `00` frames after release, then nothing. A periodic
idle `00` frame is harmless.

| byte0 | Button | Notes |
|---|---|---|
| `02` | Next | Next track (HDD), seek up (FM) |
| `03` | Previous | First press restarts the track, a quick second press goes back one |
| `06` | Volume up | One step per press. Held: repeats after ~0.65 s at ~8 steps/s |
| `07` | Volume down | Same |
| `2A` | Voice command | |
| `2B` | Mute | Radio reports silent (BAP `31`/`13`) with the volume level kept. A volume press unmutes |
| `09 0A 22 23 28 F0` | Cluster menu | No effect on the radio. They drive the cluster and phone menus |

## Car side and radio side

These IDs stopped when the car's ignition frames stopped, so they come from the car
and are gated by ignition:

`2C1 2C3 3C3 3E1 3E3 470 531 555 571 575 5B5 5E1 635 65F`

With the radio alone on the bench, it sends `0x66C` and `0x67D` about once a second
even with no input. With ignition on it adds `2A1 436 5A1 5AF 604 661 507 5A3`.
**Never replay the radio's own frames back at it.**

### Network management

`0x420` + node ID, byte0 = next node, byte1 `01` ring, `02` alive, `04` limp home,
`+10` ready to sleep. Ring in the car: `09 -> 0B -> 15 -> 16 (radio) -> 1A -> 09`.
On the bench the radio is alone and stays in limp home (`0x436` = `16 04 ..`).

`0x436` also carries the radio's state: byte1 `04` RUN, `02` ACC; byte2 `05` on,
`00` standby (clock screen); byte3 `01` with KL15.

## Other frames seen in the car

Typical payloads from the capture. None of these are needed to run the radio on the
bench.

| ID | DLC | Typical payload | Period | Notes |
|---|---|---|---|---|
| `0x2C3` | 1 | `07` | 100 ms | Raw ignition switch: `01` S, `07` S+15+X, `0B` cranking, `10` key out |
| `0x2C1` | 6 | `00 00 01 00 02 00` | 100 ms | |
| `0x3E1` | 8 | `20 00 1E 00 00 00 04 00` | 100 ms | |
| `0x3E3` | 8 | `FF FF FF 00 00 FE 00 FF` | 800 ms | |
| `0x351` | 8 | `00 00 00 00 00 00 00 00` | 100 ms | Gear (byte0 `02` = reverse), bytes 1 and 2 probably speed |
| `0x470` | 5 | `80 02 00 00 00` | 50 ms | byte0 `80` -> `A0` with reverse, byte2 follows the light switch |
| `0x571` | 6 | `8F 5F 00 09 04 00` | 500 ms | byte0 probably battery voltage (5 V + 0.05 V per count, not verified) |
| `0x5E1` | 7 | `80 00 00 00 00 00 00` | 200 ms | |
| `0x65F` | 8 | | 200 ms | Vehicle identification number, 3 multiplexed frames. Not needed by the radio |
| `0x497`, `0x54B` | | | | Park distance data. `0x54B` carries the 8 sensor distances as a plain frame |

Most BAP traffic (`0x63B 0x63C 0x66C 0x66F 0x67A 0x67C 0x67D 0x6C6 0x6C7 0x6CA 0x6CB
0x6D2 0x6DA 0x6DB 0x6DC`) is described in [bap.md](bap.md).

## Not mapped yet

- Speed signal (the car never moved during the capture)
- Parking sensor view: needs the emulator to answer as BAP device `0A`, see [bap.md](bap.md)
- Climate frames: out of scope

## Capture file format

The car capture and the app's **Save capture** use the same CSV layout, no header:

```
time_ms,id,ext,rtr,dlc,b0,b1,b2,b3,b4,b5,b6,b7
35406,0x351,0,0,8,01,00,00,00,00,00,00,80
35411,0x621,0,0,7,00,8A,5F,00,00,53,54,--
```

Unused bytes are `--`. `tools/bap_decode.py car <file>` reads this format.

## Tips for finding signals

1. **Use the radio's CAN test menu.** Bring frames in one at a time and watch which
   field changes from "no communication" to a value.
2. Once a frame is isolated, sweep single bytes to find the one that carries the value.
   Many VW signals use a plain 0 to 100 scale, so try `00`, `32` and `64` first.
3. **Watch for rolling counters** (paired bytes counting up together, like `0x531`).
   They have to keep advancing, or the receiver may treat the sender as dead.
4. **Some fields latch.** The radio stayed on until it saw `0x575` = `10`. Stopping the
   frame was not enough.
