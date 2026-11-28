"""Serial bridge for the RNS 510 emulator firmware.

Holds the COM port open so the Arduino does not reset between commands
(opening the port toggles DTR, which resets an Uno or Nano).

    python tools/bridge.py COM4

Lines appended to bench/inbox.txt are sent to the board. Everything going
both ways is written to bench/session.log with PC time and printed.
Close the Arduino IDE Serial Monitor first, the port can only be open once.
"""
import os
import sys
import threading
import time
from datetime import datetime

import serial

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, "bench")
INBOX = os.path.join(BENCH, "inbox.txt")
LOG = os.path.join(BENCH, "session.log")

log_lock = threading.Lock()


def log(direction, text):
    stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
    entry = f"{stamp} {direction} {text}"
    with log_lock:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(entry + "\n")
    print(entry, flush=True)


def reader(port):
    while True:
        raw = port.readline()
        if raw:
            log("<", raw.decode("ascii", errors="replace").rstrip())


def main():
    port_name = sys.argv[1] if len(sys.argv) > 1 else "COM4"
    os.makedirs(BENCH, exist_ok=True)
    open(INBOX, "w").close()  # start with an empty inbox, old commands are not replayed

    port = serial.Serial(port_name, 115200, timeout=0.2)
    log("#", f"bridge open on {port_name}")
    threading.Thread(target=reader, args=(port,), daemon=True).start()

    offset = 0
    pending = ""
    while True:
        size = os.path.getsize(INBOX)
        if size < offset:  # inbox truncated
            offset = 0
        if size > offset:
            with open(INBOX, "r", encoding="utf-8") as f:
                f.seek(offset)
                pending += f.read()
                offset = f.tell()
            *lines, pending = pending.split("\n")
            for cmd in lines:
                cmd = cmd.strip()
                if cmd:
                    log(">", cmd)
                    port.write((cmd + "\n").encode("ascii"))
                    time.sleep(0.02)  # let the 64 byte RX buffer on the board drain
        time.sleep(0.05)


if __name__ == "__main__":
    main()
