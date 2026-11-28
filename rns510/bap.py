"""BAP: the protocol the radio uses to tell the cluster what it is doing.

Frame layout and the function tables are documented in docs/bap.md.
"""
from collections import namedtuple

Message = namedtuple("Message", "opcode lsg fct data")

AUDIO = 0x31       # radio: audio info, sent on 0x66C
NAV = 0x32         # radio: navigation info, sent on 0x67D
NM_RADIO = 0x436   # radio: network management, plain frame

# CAN ids the radio sends BAP on (status ids, then the ids it probes other units on)
RADIO_BAP_IDS = {0x66C, 0x67D, 0x67A, 0x6C6, 0x6C7, 0x6CA, 0x6CB}


def hexs(data):
    return " ".join(f"{b:02X}" for b in data)


class Reassembler:
    """Turns CAN frames into BAP messages. feed() returns a Message or None."""

    def __init__(self):
        self._open = {}

    def feed(self, cid, b):
        if len(b) < 2:
            return None
        b0 = b[0]
        if not b0 & 0x80:
            return _message((b0 << 8) | b[1], bytes(b[2:]))
        key = (cid, (b0 >> 4) & 3)
        if not b0 & 0x40:
            if len(b) < 4:
                return None
            self._open[key] = [((b0 & 0x0F) << 8) | b[1], (b[2] << 8) | b[3], bytearray(b[4:]), 0]
        else:
            st = self._open.get(key)
            if st is None or (b0 & 0x0F) != (st[3] & 0x0F):
                self._open.pop(key, None)
                return None
            st[3] += 1
            st[2] += bytes(b[1:])
        length, hdr, data, _ = self._open[key]
        if len(data) < length:
            return None
        del self._open[key]
        return _message(hdr, bytes(data[:length]))


def _message(hdr, data):
    return Message((hdr >> 12) & 7, (hdr >> 6) & 0x3F, hdr & 0x3F, data)


def encode(opcode, lsg, fct, data, channel=0):
    """BAP message -> list of CAN payloads (used by the simulator and the tests)."""
    hdr = bytes([(opcode << 4) | (lsg >> 2), ((lsg & 3) << 6) | fct])
    data = bytes(data)
    if len(data) <= 6:
        return [hdr + data]
    frames = [bytes([0x80 | (channel << 4) | (len(data) >> 8), len(data) & 0xFF]) + hdr + data[:4]]
    rest, seq = data[4:], 0
    while rest:
        frames.append(bytes([0xC0 | (channel << 4) | (seq & 0x0F)]) + rest[:7])
        rest, seq = rest[7:], seq + 1
    return frames


def parse_now_playing(data):
    """Function 15: three strings (length byte + text), preset, frequency in 0.1 MHz."""
    lines, i = [], 0
    for _ in range(3):
        if i >= len(data):
            break
        n = data[i]
        # UTF-8: long names end in "‥" (E2 80 A5) where the radio shortened them
        lines.append(data[i + 1:i + 1 + n].decode("utf-8", errors="replace"))
        i += 1 + n
    preset = data[i] if i < len(data) else 0
    freq = data[i + 1] | (data[i + 2] << 8) if i + 2 < len(data) else 0
    return lines, preset, freq


def source_text(data):
    if not data or data[0] == 0x00:
        return "none"
    if data[0] == 0x01:
        preset = data[2] if len(data) > 2 else 0
        return f"FM, preset {preset}" if preset else "FM"
    if data[0] == 0x0A:
        return "HDD"
    if data[0] == 0x0E:
        return "AUX"
    return f"source {data[0]:02X}"


DISPLAY_STATES = {0: "on", 1: "off or standby", 2: "shutting down"}


class RadioState:
    """What the radio last reported about itself (audio device, function by function)."""

    def __init__(self):
        self.display = None    # 0 on with ignition, 1 off / standby / no ignition, 2 shutting down
        self.source = None
        self.volume = None
        self.silent = None
        self.lines = []        # FM: station or frequency text. HDD: artist, title, album
        self.preset = 0
        self.freq = 0

    def update(self, msg):
        """Apply a message from the radio. Returns True if something changed."""
        if msg.lsg != AUDIO or msg.opcode not in (3, 4) or not msg.data:
            return False
        before = (self.display, self.source, self.volume, self.silent, tuple(self.lines), self.freq)
        if msg.fct == 0x0F:
            self.display = msg.data[0]
        elif msg.fct == 0x10:
            source = source_text(msg.data)
            if source.split(",")[0] != (self.source or "").split(",")[0]:
                # new source: drop the old title until the radio sends the new one
                self.lines, self.preset, self.freq = [], 0, 0
            self.source = source
        elif msg.fct == 0x12:
            self.volume = msg.data[0]
        elif msg.fct == 0x13:
            self.silent = bool(msg.data[0])
        elif msg.fct == 0x15:
            self.lines, self.preset, self.freq = parse_now_playing(msg.data)
        return before != (self.display, self.source, self.volume, self.silent, tuple(self.lines), self.freq)

    @property
    def title(self):
        shown = [ln for ln in self.lines if ln]
        if not shown:
            return ""
        # HDD sends artist, title, album: the track title is the headline
        return shown[1] if len(shown) >= 2 else shown[0]

    @property
    def subtitle(self):
        shown = [ln for ln in self.lines if ln]
        if len(shown) >= 2:
            return " / ".join(s for i, s in enumerate(shown) if i != 1)
        # a station without a name already shows its frequency as the title
        if self.freq and self.source and self.source.startswith("FM") and not self.title.endswith("MHz"):
            return f"{self.freq / 10:.1f} MHz"
        return ""


def describe(msg):
    """One line of plain words for a BAP message from the radio."""
    d = msg.data
    if msg.opcode == 1:
        return f"Looking for device {msg.lsg:02X}"
    if msg.opcode == 0 and msg.fct == 0x02:
        return "Restarted its cluster channel"
    if msg.lsg == NAV:
        if msg.fct == 0x0F and d:
            return f"Navigation display: {DISPLAY_STATES.get(d[0], hexs(d))}"
        return f"Navigation function {msg.fct:02X}"
    if msg.lsg != AUDIO:
        return f"Device {msg.lsg:02X} function {msg.fct:02X}"
    if msg.fct == 0x0F and d:
        return f"Display state: {DISPLAY_STATES.get(d[0], hexs(d))}"
    if msg.fct == 0x10:
        return f"Source: {source_text(d)}"
    if msg.fct == 0x12 and d:
        return f"Volume {d[0]}" + (", bar on screen" if len(d) > 1 and d[1] else "")
    if msg.fct == 0x13 and d:
        return "Sound off (muted, volume 0 or radio off)" if d[0] else "Sound on"
    if msg.fct == 0x15:
        lines, preset, freq = parse_now_playing(d)
        shown = ", ".join(ln for ln in lines if ln) or "nothing"
        extra = f", preset {preset}" if preset else ""
        return f"Now playing: {shown}{extra}"
    if msg.fct == 0x16:
        return "Station list"
    if msg.fct in (0x02, 0x03, 0x04):
        return {0x02: "Protocol version", 0x03: "Function list", 0x04: "Heartbeat time"}[msg.fct]
    return f"Audio function {msg.fct:02X}"


def describe_nm(data):
    """The radio's network management frame (0x436)."""
    if len(data) < 4:
        return ""
    kind = data[1] & 0x0F
    parts = [{1: "In the ring", 2: "Starting up", 4: "Alone on the bus"}.get(kind, f"type {data[1]:02X}")]
    if data[1] & 0x10:
        parts.append("ready to sleep")
    if data[2] & 0x04:
        parts.append("radio on")
    if data[3] & 0x01:
        parts.append("sees ignition")
    return ", ".join(parts)
