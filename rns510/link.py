"""Serial link to the board.

One command at a time: write a line, collect lines until the board answers
OK or ERR. Lines the board sends on its own (RX, EVT, WARN) go to callbacks.
Everything is written to a log file in the same format as tools/bridge.py,
so tools/bap_decode.py can read it.
"""
import os
import queue
import threading
import time
from datetime import datetime

BAUD = 115200


class LinkError(Exception):
    """The board did not answer, or the port failed."""


class CommandError(Exception):
    """The board answered ERR."""


def list_ports():
    from serial.tools import list_ports as lp
    return [(p.device, p.description) for p in lp.comports()]


def open_serial(port):
    """Opens the port. On an Uno or Nano this resets the board (all frames stop)."""
    import serial
    try:
        return serial.Serial(port, BAUD, timeout=0.1)
    except serial.SerialException as e:
        raise LinkError(f"Cannot open {port}: {e}") from e


class Link:
    def __init__(self, transport, log_path=None):
        self.transport = transport       # needs readline(), write(), close()
        self.on_frame = None             # (can_id, data bytes), called on the reader thread
        self.on_event = None             # (kind, text), kind is EVT, WARN or LOST
        self.banner = None
        self._replies = queue.Queue()
        self._waiting = False
        self._cmd_lock = threading.Lock()
        self._ready = threading.Event()
        self._running = False
        self._log = None
        if log_path:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            self._log = open(log_path, "a", encoding="utf-8")
        self._log_lock = threading.Lock()

    def start(self):
        self._running = True
        threading.Thread(target=self._reader, daemon=True).start()

    def close(self):
        self._running = False
        try:
            self.transport.close()
        except Exception:
            pass
        if self._log:
            with self._log_lock:
                self._log.close()
                self._log = None

    def wait_ready(self, timeout=6.0):
        """Waits for the boot banner. False if none came (port opened without a reset)."""
        return self._ready.wait(timeout)

    def command(self, text, timeout=1.5):
        """Sends one command, returns its reply lines (the last one starts with OK)."""
        with self._cmd_lock:
            while not self._replies.empty():
                self._replies.get_nowait()
            self._waiting = True
            self._write_log(">", text)
            try:
                self.transport.write((text + "\n").encode("ascii"))
            except Exception as e:
                self._waiting = False
                raise LinkError(f"Write failed: {e}") from e
            lines = []
            deadline = time.monotonic() + timeout
            try:
                while True:
                    try:
                        line = self._replies.get(timeout=max(0.01, deadline - time.monotonic()))
                    except queue.Empty:
                        raise LinkError(f"No answer to '{text}'") from None
                    lines.append(line)
                    if line.startswith("OK"):
                        return lines
                    if line.startswith("ERR"):
                        raise CommandError(f"{text}: {line[4:]}")
            finally:
                self._waiting = False

    def _reader(self):
        while self._running:
            try:
                raw = self.transport.readline()
            except Exception as e:
                if self._running and self.on_event:
                    self.on_event("LOST", str(e))
                return
            if not raw:
                continue
            line = raw.decode("ascii", errors="replace").strip()
            if not line:
                continue
            self._write_log("<", line)
            if line.startswith("RX "):
                self._frame(line)
            elif line.startswith(("EVT ", "WARN ")):
                if self.on_event:
                    kind, _, text = line.partition(" ")
                    self.on_event(kind, text)
            elif line.startswith("OK READY"):
                self.banner = line
                self._ready.set()
            elif self._waiting:
                self._replies.put(line)

    def _frame(self, line):
        # RX <ms> <id> <dlc> <bytes>
        p = line.split()
        try:
            cid = int(p[2], 16)
            data = bytes(int(x, 16) for x in p[4:])
        except (IndexError, ValueError):
            return
        if self.on_frame:
            self.on_frame(cid, data)

    def _write_log(self, direction, text):
        if not self._log:
            return
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        with self._log_lock:
            if self._log:
                self._log.write(f"{stamp} {direction} {text}\n")
                self._log.flush()
