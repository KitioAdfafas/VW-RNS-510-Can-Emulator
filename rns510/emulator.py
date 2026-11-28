"""The car side of the bench: named actions on top of the board's frame table.

The PC keeps the full image of every frame and writes single bytes to the
board, so two signals that share a byte (mask) never overwrite each other.
All methods block for as long as the board needs (park takes ~3 s), call
them from a worker thread in a GUI.
"""
import json
import re
import time
from collections import namedtuple
from datetime import datetime

from . import bap
from .link import CommandError, LinkError

FIRMWARE_NEEDED = (1, 2)

# One line for the bus monitor. key/value identify "the same thing again" for
# the changes-only filter. complete is False for the middle of a long message.
Entry = namedtuple("Entry", "time cid data meaning key value complete")


class EmulatorError(Exception):
    pass


def load_profile(path):
    with open(path, encoding="utf-8") as f:
        p = json.load(f)
    for fid, frame in p["frames"].items():
        frame["id"] = int(fid, 16)
        frame["bytes"] = bytes.fromhex(frame["data"])
    return p


class Emulator:
    def __init__(self, link, profile, park_on_loss=True):
        self.link = link
        self.profile = profile
        self.park_on_loss = park_on_loss
        self.connected = False
        self.running = False            # frames are on the bus
        self.ignition = "off"           # off, acc, run, parking
        self.reverse = False
        self.illumination = 0
        self.clock_synced = False
        self.radio = bap.RadioState()
        self.last_rx = None             # time.monotonic() of the last frame from the radio
        self.on_entry = None            # (Entry), called on the reader thread
        self.on_event = None            # (kind, text)
        self._reasm = bap.Reassembler()
        self._hold_started = None
        # frame images: id -> dict(name, period, data bytearray, counter, clock, raw)
        self.frames = {}
        for frame in profile["frames"].values():
            self.frames[frame["id"]] = dict(name=frame["name"], period=frame["period"],
                                            data=bytearray(frame["bytes"]),
                                            counter=frame.get("counter"), clock=frame.get("clock", False))
        link.on_frame = self._on_frame
        link.on_event = self._on_link_event

    # ---------- connection ----------

    def connect(self):
        self.link.start()
        self.link.wait_ready(6.0)
        try:
            reply = self.link.command("VER")[-1]
        except CommandError:
            reply = self.link.banner or ""
        m = re.search(r"rns510_emu (\d+)\.(\d+)", reply)
        if not m:
            raise EmulatorError("The board did not answer as rns510_emu. Is the right sketch uploaded?")
        version = (int(m.group(1)), int(m.group(2)))
        if version < FIRMWARE_NEEDED:
            raise EmulatorError(f"Board firmware is {version[0]}.{version[1]}, this app needs "
                                f"{FIRMWARE_NEEDED[0]}.{FIRMWARE_NEEDED[1]}. Upload firmware/rns510_emu first.")
        self.firmware = f"{version[0]}.{version[1]}"
        self.link.command("CLR")
        self.link.command("WD 0")
        self.link.command("MON 1")
        self.connected = True

    def disconnect(self, park=True):
        if self.connected and park and self.running:
            self.park()
        self.connected = False
        self.link.close()

    # ---------- ignition ----------

    def set_ignition(self, state):
        if state == "off":
            self.park()
            return
        ign = self.profile["ignition"]
        self.frames[_fid(ign)]["data"][ign["byte"]] = int(ign[state], 16)
        if self.running:
            self._set(_fid(ign), ign["byte"])
        else:
            self._start()
        self.ignition = state

    def park(self):
        """Real OFF: send the off state for a few seconds, then stop every frame."""
        ign = self.profile["ignition"]
        fid = _fid(ign)
        self.frames[fid]["data"][ign["byte"]] = int(ign["off"], 16)
        if self.running:
            self._set(fid, ign["byte"])
        else:
            # The radio may still be latched on from an earlier session: give it a real OFF.
            self.link.command("CLR")
            self._add(fid)
        self.ignition = "parking"
        self._notify("STATE", "parking")
        time.sleep(ign["off_hold_ms"] / 1000)
        self.link.command("DIS ALL")
        self.link.command("WD 0")
        self.running = False
        self.ignition = "off"
        self.clock_synced = False

    def _start(self):
        self.link.command("CLR")
        for fid in self.frames:
            self._add(fid)
        self.sync_clock()
        if self.park_on_loss:
            self.arm_watchdog()
        self.running = True

    def arm_watchdog(self):
        ign = self.profile["ignition"]
        self.link.command(f"WD {self.profile.get('watchdog_s', 10)} {ign['frame']} {ign['byte']} "
                          f"{ign['off']} {ign['off_hold_ms']}")

    def set_park_on_loss(self, enabled):
        self.park_on_loss = enabled
        if self.running:
            if enabled:
                self.arm_watchdog()
            else:
                self.link.command("WD 0")

    # ---------- signals ----------

    def set_reverse(self, on):
        rev = self.profile["reverse"]
        data = self.frames[_fid(rev)]["data"]
        mask = int(rev["mask"], 16)
        data[rev["byte"]] = (data[rev["byte"]] & ~mask & 0xFF) | (mask if on else 0)
        self.reverse = on
        if self.running:
            self._set(_fid(rev), rev["byte"])

    def set_illumination(self, percent):
        ill = self.profile["illumination"]
        percent = max(0, min(100, int(percent)))
        self.frames[_fid(ill)]["data"][ill["byte"]] = percent
        self.illumination = percent
        if self.running:
            self._set(_fid(ill), ill["byte"])

    def sync_clock(self):
        """Starts the board's clock from the PC time."""
        if not any(f["clock"] for f in self.frames.values()):
            return
        now = datetime.now()
        self.link.command(f"TIME {now.hour} {now.minute} {now.second}")
        self.clock_synced = True

    # ---------- steering wheel ----------

    def press(self, code, ms=None):
        """One short press of a wheel button code (0..255)."""
        wheel = self.profile["wheel"]
        self._burst(code, ms or wheel["press_ms"])

    def hold_start(self, code):
        self._burst(code, 15000)
        self._hold_started = time.monotonic()

    def hold_end(self):
        if self._hold_started is None:
            return
        # a click shorter than one normal press still counts as a full press
        shortfall = self.profile["wheel"]["press_ms"] / 1000 - (time.monotonic() - self._hold_started)
        if shortfall > 0:
            time.sleep(shortfall)
        self._hold_started = None
        self.link.command("BEND")

    def _burst(self, code, ms):
        if not self.running:
            raise EmulatorError("Ignition is off. Switch to ACC or Run first.")
        wheel = self.profile["wheel"]
        data = bytearray(self.frames[_fid(wheel)]["data"])
        data[wheel["byte"]] = code & 0xFF
        self.link.command(f"BURST {wheel['frame']} {wheel['repeat_ms']} {int(ms)} {bap.hexs(data)}")

    # ---------- raw frames ----------

    def raw_send(self, cid, data):
        self.link.command(f"TX {cid:03X} {len(data)} {bap.hexs(data)}".strip())

    def raw_add(self, cid, data, period):
        """Adds (or replaces) a repeating frame. It is kept across Off and Run."""
        old = self.frames.get(cid, {})
        self.frames[cid] = dict(name=old.get("name", "Raw frame"), period=int(period), data=bytearray(data),
                                counter=None, clock=False)
        if self.running:
            self._add(cid)

    def table(self):
        """Rows for the 'frames being sent' list: (id, name, data text, period ms)."""
        rows = []
        for fid, f in self.frames.items():
            cells = [f"{b:02X}" for b in f["data"]]
            if f["counter"]:
                cells[f["counter"]["byte"]] = cells[f["counter"]["mirror"]] = "xx"
            if f["clock"]:
                cells[5:8] = ["xx", "xx", "xx"]
            rows.append((fid, f["name"], " ".join(cells), f["period"]))
        return rows

    def stat(self):
        """Board counters. Also keeps the watchdog fed."""
        line = self.link.command("STAT")[0]
        return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}

    # ---------- board helpers ----------

    def _add(self, fid):
        f = self.frames[fid]
        self.link.command(f"ADD {fid:03X} {len(f['data'])} {f['period']} {bap.hexs(f['data'])}".strip())
        if f["counter"]:
            c = f["counter"]
            self.link.command(f"CTR {fid:03X} {c['byte']} {c['mirror']} {c['step']}")

    def _set(self, fid, index):
        self.link.command(f"SET {fid:03X} {index} {self.frames[fid]['data'][index]:02X}")

    # ---------- from the radio (reader thread) ----------

    def _on_frame(self, cid, data):
        self.last_rx = time.monotonic()
        meaning, key, value, complete = "", (cid,), data, True
        if cid in bap.RADIO_BAP_IDS:
            msg = self._reasm.feed(cid, data)
            if msg is None:
                complete = False
            else:
                self.radio.update(msg)
                meaning = bap.describe(msg)
                key, value = (cid, msg.opcode < 3, msg.lsg, msg.fct), msg.data
        elif cid == bap.NM_RADIO:
            meaning = bap.describe_nm(data)
        if self.on_entry:
            self.on_entry(Entry(datetime.now(), cid, data, meaning, key, value, complete))

    def _on_link_event(self, kind, text):
        if kind == "EVT" and text == "WD STOPPED":
            # the board parked the radio on its own
            self.running = False
            self.ignition = "off"
        self._notify(kind, text)

    def _notify(self, kind, text):
        if self.on_event:
            self.on_event(kind, text)

    def bus_age(self):
        """Seconds since the radio last sent anything, or None."""
        return None if self.last_rx is None else time.monotonic() - self.last_rx


def _fid(section):
    return int(section["frame"], 16)


__all__ = ["Emulator", "EmulatorError", "Entry", "load_profile", "LinkError", "CommandError"]
