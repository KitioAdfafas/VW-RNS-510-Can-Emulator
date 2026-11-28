"""Decode BAP messages from a capture.

BAP is the VW protocol the radio uses to talk to the cluster display and to
other units (park assist, climate, phone). Works on both capture formats:

    python tools/bap_decode.py car capture.txt summary
    python tools/bap_decode.py bench bench/2026-11-13.log fcts 66C 67D
    python tools/bap_decode.py car capture.txt msgs 67A 6DA

    summary   one line per CAN id: which device (LSG) and opcodes it carries
    fcts      per id, every function with its most common payloads
    msgs      every reassembled message in time order, with ASCII

Extra arguments are CAN ids (hex) to look at. Without them the known BAP ids
are used. A plain signal frame decodes to nonsense here, so only trust ids
that show one device and no errors in the summary.

Frame layout:
    short message   b0 b1 = header, then data
    long message    start frame  80|ch<<4|len_hi, len_lo, header(2), data
                    next frames  C0|ch<<4|seq, data        (len = data bytes)
    header (16 bit) 0 ooo dddddd ffffff = opcode, device (LSG), function
    opcodes         0 reset/set, 1 get, 2 set+get (requests)
                    3 heartbeat status, 4 status (answers and updates)
"""
import collections
import re
import sys

BAP_IDS = {0x63B, 0x63C, 0x66C, 0x66F, 0x67A, 0x67C, 0x67D, 0x6C6, 0x6C7,
           0x6CA, 0x6CB, 0x6D2, 0x6DA, 0x6DB, 0x6DC}


def load_car(path):
    # time_ms,0xID,ext,rtr,dlc,b0..b7 with "--" for unused bytes
    for ln in open(path, errors="replace"):
        p = ln.strip().split(",")
        if len(p) != 13 or not p[1].startswith("0x"):
            continue
        try:
            dlc = int(p[4])
            yield int(p[0]) / 1000, int(p[1], 16), [int(x, 16) for x in p[5:5 + dlc]]
        except ValueError:
            continue


def load_bench(path):
    # bridge.py log: "HH:MM:SS.mmm < RX <ms> <id> <dlc> <bytes>"
    pat = re.compile(r"(\d+):(\d+):(\d+)\.(\d+) < RX \d+ ([0-9A-F]+) \d((?: [0-9A-F]{2})*)\s*$")
    for ln in open(path, errors="replace"):
        m = pat.match(ln)
        if not m:
            continue
        h, mi, s, ms = (int(m.group(k)) for k in (1, 2, 3, 4))
        yield h * 3600 + mi * 60 + s + ms / 1000, int(m.group(5), 16), [int(x, 16) for x in m.group(6).split()]


class Reassembler:
    """Feed frames, get (t, canid, opcode, lsg, fct, data, segmented) or None.
    Returns the string "error" for a continuation that does not fit."""

    def __init__(self):
        self.open = {}

    def feed(self, t, cid, b):
        if len(b) < 2:
            return None
        b0 = b[0]
        if not b0 & 0x80:
            return self._msg(t, cid, (b0 << 8) | b[1], bytes(b[2:]), False)
        key = (cid, (b0 >> 4) & 3)
        if not b0 & 0x40:
            if len(b) < 4:
                return None
            self.open[key] = dict(t=t, length=((b0 & 0x0F) << 8) | b[1],
                                  hdr=(b[2] << 8) | b[3], data=bytearray(b[4:]), seq=0)
        else:
            st = self.open.get(key)
            if st is None or (b0 & 0x0F) != (st["seq"] & 0x0F):
                self.open.pop(key, None)
                return "error"
            st["seq"] += 1
            st["data"] += bytes(b[1:])
        st = self.open[key]
        if len(st["data"]) < st["length"]:
            return None
        del self.open[key]
        return self._msg(st["t"], cid, st["hdr"], bytes(st["data"][:st["length"]]), True)

    @staticmethod
    def _msg(t, cid, hdr, data, segmented):
        return t, cid, (hdr >> 12) & 7, (hdr >> 6) & 0x3F, hdr & 0x3F, data, segmented


def ascii_view(data):
    return "".join(chr(x) if 32 <= x < 127 else "." for x in data)


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    kind, path = sys.argv[1], sys.argv[2]
    mode = sys.argv[3] if len(sys.argv) > 3 else "summary"
    ids = {int(x, 16) for x in sys.argv[4:]} or BAP_IDS
    frames = load_car(path) if kind == "car" else load_bench(path)

    reasm = Reassembler()
    stats = collections.defaultdict(lambda: dict(frames=0, errors=0, first=None, last=None,
                                                 kinds=collections.Counter(),
                                                 fcts=collections.defaultdict(collections.Counter)))
    msgs = []
    for t, cid, b in frames:
        if cid not in ids:
            continue
        st = stats[cid]
        st["frames"] += 1
        st["first"] = t if st["first"] is None else st["first"]
        st["last"] = t
        m = reasm.feed(t, cid, b)
        if m is None:
            continue
        if m == "error":
            st["errors"] += 1
            continue
        _, _, op, lsg, fct, data, _ = m
        st["kinds"][(op, lsg)] += 1
        st["fcts"][(op, lsg, fct)][data] += 1
        msgs.append(m)

    if mode == "summary":
        for cid in sorted(stats):
            st = stats[cid]
            kinds = ", ".join(f"op{op} lsg{lsg:02X} x{n}" for (op, lsg), n in st["kinds"].most_common(6))
            print(f"{cid:03X}: {st['frames']:5d} frames, {sum(st['kinds'].values()):5d} msgs, "
                  f"{st['errors']:3d} errors, {st['first']:.1f}-{st['last']:.1f} s | {kinds}")
    elif mode == "fcts":
        for cid in sorted(stats):
            print(f"\n=== {cid:03X}")
            for (op, lsg, fct), payloads in sorted(stats[cid]["fcts"].items()):
                top = " | ".join(f"{d.hex(' ').upper() or '-'} x{n}" for d, n in payloads.most_common(4))
                print(f"  op{op} lsg{lsg:02X} fct{fct:02X} ({sum(payloads.values())} msgs, "
                      f"{len(payloads)} distinct): {top}")
    elif mode == "msgs":
        for t, cid, op, lsg, fct, data, seg in msgs:
            print(f"{t:9.2f} {cid:03X} op{op} lsg{lsg:02X} fct{fct:02X} {'S' if seg else ' '} "
                  f"{data.hex(' ').upper():40s} {ascii_view(data)}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
