"""A pretend board with a pretend radio behind it, for trying the app without hardware.

Speaks the same serial protocol as firmware 1.2 (the parts the app uses) and
answers like the real RNS 510 did on the bench: it wakes on bus activity,
reports state, volume and station on 0x66C, reacts to the wheel buttons, and
goes silent 2.5 s after the frames stop.
"""
import queue
import threading
import time

from . import bap

STATIONS = [("98.0 MHz", 1, 980), ("101.0 MHz", 2, 1010), ("104.0 MHz", 3, 1040)]
HEARTBEAT = [0x0F, 0x10, 0x12, 0x13, 0x15]


class SimBoard:
    def __init__(self):
        self._out = queue.Queue()
        self._lock = threading.RLock()
        self._buf = b""
        self._t0 = time.monotonic()
        self.slots = {}      # id -> dict(data bytearray, period, en)
        self.burst = None    # dict(id, saved data, end time)
        self.mon = 0
        self.rx_count = 0
        self.radio = _Radio(self)
        self._running = True
        self._say("OK READY rns510_emu 1.2 (simulated), all frames off")
        threading.Thread(target=self._ticker, daemon=True).start()

    # ---------- transport API ----------

    def write(self, data):
        with self._lock:
            self._buf += data
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                line = line.decode("ascii", errors="replace").strip().upper()
                if line:
                    self._handle(line.replace(":", " ").split())

    def readline(self):
        try:
            return self._out.get(timeout=0.1)
        except queue.Empty:
            return b""

    def close(self):
        self._running = False

    # ---------- firmware ----------

    def _say(self, text):
        self._out.put((text + "\r\n").encode("ascii"))

    def _handle(self, tok):
        cmd = tok[0]
        try:
            if cmd == "ADD":
                dlc = int(tok[2])
                self.slots[int(tok[1], 16)] = dict(data=bytearray(int(x, 16) for x in tok[4:4 + dlc]),
                                                   period=int(tok[3]), en=True)
                self._say(f"OK ADD {tok[1]}")
            elif cmd == "DEL":
                del self.slots[int(tok[1], 16)]
                self._say(f"OK DEL {tok[1]}")
            elif cmd == "SET":
                self.slots[int(tok[1], 16)]["data"][int(tok[2])] = int(tok[3], 16)
                self._say("OK SET")
            elif cmd == "DATA":
                self.slots[int(tok[1], 16)]["data"][:] = bytes(int(x, 16) for x in tok[2:])
                self._say("OK DATA")
            elif cmd in ("EN", "DIS"):
                targets = self.slots.values() if tok[1] == "ALL" else [self.slots[int(tok[1], 16)]]
                for s in targets:
                    s["en"] = cmd == "EN"
                self._say(f"OK {cmd}")
            elif cmd == "BURST":
                self._end_burst()
                cid = int(tok[1], 16)
                slot = self.slots[cid]
                self.burst = dict(id=cid, saved=bytes(slot["data"]), end=time.monotonic() + int(tok[3]) / 1000)
                slot["data"][:] = bytes(int(x, 16) for x in tok[4:])
                self._say(f"OK BURST {tok[1]}")
            elif cmd == "BEND":
                self._end_burst()
                self._say("OK BEND")
            elif cmd in ("STOP", "CLR"):
                self._end_burst()
                if cmd == "CLR":
                    self.slots.clear()
                for s in self.slots.values():
                    s["en"] = False
                self._say(f"OK {cmd}")
            elif cmd == "TIME":
                self.slots.setdefault(0x65D, dict(data=bytearray(8), period=1000, en=True))
                self._say("OK TIME")
            elif cmd == "MON":
                self.mon = int(tok[1])
                self._say(f"OK MON {self.mon}")
            elif cmd == "STAT":
                ms = int((time.monotonic() - self._t0) * 1000)
                sent = sum(ms // s["period"] for s in self.slots.values() if s["en"])
                self._say(f"STAT ms={ms} tx_ok={sent} tx_fail=0 rx={self.rx_count} rx_dropped=0 mon={self.mon}")
                self._say("OK STAT")
            elif cmd == "LIST":
                for cid, s in self.slots.items():
                    self._say(f"SLOT {cid:03X} {len(s['data'])} {s['period']} {'EN' if s['en'] else 'DIS'} "
                              f"{bap.hexs(s['data'])}")
                self._say(f"OK LIST {len(self.slots)}")
            elif cmd == "VER":
                self._say("OK VER rns510_emu 1.2")
            elif cmd in ("PING", "CTR", "WD", "TX", "PER"):
                self._say(f"OK {cmd}")
            else:
                self._say("ERR unknown command, send HELP")
        except (KeyError, IndexError, ValueError):
            self._say(f"ERR {cmd} bad arguments or id not in table")

    def _end_burst(self):
        if self.burst:
            slot = self.slots.get(self.burst["id"])
            if slot:
                slot["data"][:] = self.burst["saved"]
            self._say(f"EVT BURST END {self.burst['id']:03X}")
            self.burst = None

    def _ticker(self):
        while self._running:
            time.sleep(0.02)
            with self._lock:
                now = time.monotonic()
                if self.burst and now >= self.burst["end"]:
                    self._end_burst()
                self.radio.tick(now)

    # ---------- used by the radio ----------

    def byte(self, cid, index):
        slot = self.slots.get(cid)
        return slot["data"][index] if slot and slot["en"] else None

    def bus_active(self):
        return any(s["en"] for s in self.slots.values())

    def from_radio(self, cid, data):
        self.rx_count += 1
        if self.mon:
            ms = int((time.monotonic() - self._t0) * 1000)
            self._say(f"RX {ms} {cid:03X} {len(data)} {bap.hexs(data)}")


class _Radio:
    def __init__(self, board):
        self.board = board
        self.asleep = True
        self.display = None
        self.volume = 3
        self.station = 0
        self.last_active = 0
        self.next_beat = 0
        self.beat = 0
        self.code = 0
        self.next_repeat = 0
        self.bar_until = None

    def tick(self, now):
        if self.board.bus_active():
            self.last_active = now
            if self.asleep:
                self.asleep = False
                self.display = None
                self.next_beat = now
        elif not self.asleep and now - self.last_active > 2.5:
            self.asleep = True
        if self.asleep:
            return
        ign = self.board.byte(0x575, 0) or 0
        display = 0 if ign & 0x02 else 1
        if display != self.display:
            self.display = display
            for fct in HEARTBEAT:
                self.status(fct)
        self.wheel(now, display == 0)
        if self.bar_until and now >= self.bar_until:
            self.bar_until = None
            self.status(0x12)
        if now >= self.next_beat:
            self.next_beat = now + 1.0
            self.status(HEARTBEAT[self.beat % len(HEARTBEAT)], opcode=3)
            self.beat += 1
            self.board.from_radio(bap.NM_RADIO, bytes([0x16, 0x04, 0x05 if display == 0 else 0x00,
                                                       0x01 if display == 0 else 0x00, 0, 2, 0, 0]))

    def wheel(self, now, on):
        code = self.board.byte(0x5C1, 0) or 0
        if not on:
            code = 0
        if code and code != self.code:
            self.step(code, now)
            # like the real radio: repeat starts later when coming from volume 0
            self.next_repeat = now + (0.9 if self.volume <= 1 else 0.65)
        elif code and now >= self.next_repeat and code in (0x06, 0x07):
            self.step(code, now)
            self.next_repeat = now + 0.12
        self.code = code

    def step(self, code, now):
        if code in (0x06, 0x07):
            before = self.volume
            self.volume = max(0, min(30, self.volume + (1 if code == 0x06 else -1)))
            self.bar_until = now + 0.4
            self.status(0x12)
            if (before == 0) != (self.volume == 0):
                self.status(0x13)
        elif code in (0x02, 0x03):
            self.station = (self.station + (1 if code == 0x02 else -1)) % len(STATIONS)
            self.status(0x10)
            self.status(0x15)

    def status(self, fct, opcode=4):
        name, preset, freq = STATIONS[self.station]
        on = self.display == 0
        data = {
            0x0F: [self.display or 0],
            0x10: [1, 1, preset, 0] if on else [0, 0, 0, 0],
            0x12: [self.volume, 1 if self.bar_until else 0],
            0x13: [1 if self.volume == 0 or not on else 0],
            0x15: bytes([len(name)]) + name.encode("ascii") + bytes([0, 0, preset, freq & 0xFF, freq >> 8]),
        }[fct]
        for frame in bap.encode(opcode, bap.AUDIO, fct, data):
            self.board.from_radio(0x66C, frame)
