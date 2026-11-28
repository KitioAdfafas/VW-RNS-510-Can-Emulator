# BAP: what the radio reports

The RNS 510 talks to the instrument cluster and to other units over BAP, the VW
protocol between a display and the units it shows. The emulator decodes the
radio's BAP messages to show its state: on or standby, source, volume, mute and
what is playing.

`tools/bap_decode.py` decodes BAP from a car capture or a bench log. The app does
the same live in `rns510/bap.py`.

## Frame layout

```
short message   b0 b1 = header, then data
long message    start frame  80|ch<<4|len_hi, len_lo, header(2), data
                next frames  C0|ch<<4|seq, data        (len = data bytes)
header (16 bit) 0 ooo dddddd ffffff = opcode, device (LSG), function
opcodes         0 reset/set, 1 get, 2 set+get (requests)
                3 heartbeat status, 4 status (answers and updates)
```

## Devices seen

| Device | Sends on | Requests come on | What it is |
|---|---|---|---|
| `31` | `0x66C` | none | Radio: audio info for the cluster |
| `32` | `0x67D` | none | Radio: navigation info for the cluster |
| `0A` | `0x6DA` | `0x67A` from the radio | Park assist: sensor distances and the view handshake |
| `0B` | `0x6DC` | `0x6CA` from the radio | Park assist: settings |
| `01` | `0x6DB` | `0x6CB` from the radio | Climate |
| `28` `29` `2F` | `0x6D2` `0x63B` `0x63C` | `0x6C7` `0x6C6` from the radio | Phone module |
| `2B` | `0x66F` | `0x67C` from the cluster | Phone module: menu text for the cluster |

On the bench the radio also probes devices `02 1D 21 2C 30`, which the Passat in the
capture did not have.

## Radio audio, device `31` on `0x66C`

Each function is sent once per heartbeat round (opcode 3, one message per second)
and at once when it changes (opcode 4).

| Function | Meaning | Values |
|---|---|---|
| `0F` | Display state | `00` on with KL15, `01` off, standby or KL15 off, `02` shutting down |
| `10` | Source | `01 01 pp 00` FM (pp = preset, 0 = none), `0A 00 00 00` HDD, `0E 00 00 00` AUX, `00 00 00 00` none |
| `12` | Volume | byte0 = level, byte1 `01` while the volume bar is on screen |
| `13` | Silent | `01` when muted, at volume 0 or with the radio off, else `00` |
| `15` | Now playing | 3 strings (length byte + UTF-8 text), preset, frequency in 0.1 MHz little endian |
| `16` | Station list | array |
| `02` `03` `04` | BAP config, function list, heartbeat time (`0A` = 1 s) | |

Now playing by source:

- **FM**: station name, or the frequency as text (`98.0 MHz`) when there is no name
- **HDD**: artist, title, album
- **AUX**: all three strings empty

Long names are cut to 18 bytes and end in "‥" (`E2 80 A5`). Decode as UTF-8.

## Parking sensor view

The radio shows the parking sensor view only after a BAP exchange with park assist
(device `0A`). Replaying `0x497` and `0x54B` alone shows nothing. From the car:

```
 54.62 67A 12 81                     radio: get everything from park assist
 54.63 6DA 02 82 03 00 0A 00 03 00   park assist: reset / config (sent at KL15 on)
 54.68 6DA 80 23 42 81 03 00 0A 00   park assist: full state, 35 bytes in 6 frames:
            03 00 0A 00 03 00 38 03 FB 00 00 00 00 00 14 1F 03 03 00
            06 04 04 07 FF FF FF FF FF FF FF FF 00 00 00 03
 74.14 6DA 42 96 02                  reverse: park assist state 02 (starting)
 74.60 6DA 42 96 03                  state 03 (active)
 74.65 6DA 42 92 2D 3C 4A FF         distances, 4 sensors (cm, FF = nothing)
 74.80 6DA 42 93 FF 9D FF FF         distances, other 4 sensors. Both repeat every ~100 ms
 75.60 6CA 22 D7 01 FF               radio to device 0B: view on
 76.27 67A 22 94 01 FF               radio to device 0A: view on, repeated every 1.25 s
 76.40 6DA 42 94 01 01               park assist: confirmed (after every request)
152.44 6DA 42 94 FF 00               end: park assist closes
152.47 67A 22 94 00 FF               radio: view off
152.49 6DA 42 96 00                  state 00
152.50 6CA 22 D7 00 FF  /  152.52 6DC 42 D7 00 00
```

The emulator does not answer as device `0A` yet, so the view is not supported.
