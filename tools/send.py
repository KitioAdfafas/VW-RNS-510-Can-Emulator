"""Send commands through a running bridge.py and print the replies.

    python tools/send.py "ADD 575 4 200 C7 00 00 20" "LIST"
    python tools/send.py --watch 5      just print the log for 5 seconds

Waits until each command got its OK or ERR line (or times out), then prints
every log line written since the call started.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INBOX = os.path.join(ROOT, "bench", "inbox.txt")
LOG = os.path.join(ROOT, "bench", "session.log")


def read_from(offset):
    with open(LOG, "r", encoding="utf-8", errors="replace") as f:
        f.seek(offset)
        return f.read()


def main():
    args = sys.argv[1:]
    start = os.path.getsize(LOG)

    if args[:1] == ["--watch"]:
        time.sleep(float(args[1]) if len(args) > 1 else 3)
        print(read_from(start), end="")
        return

    with open(INBOX, "a", encoding="utf-8") as f:
        for cmd in args:
            f.write(cmd + "\n")

    deadline = time.time() + 1.5 + 0.3 * len(args)
    while time.time() < deadline:
        text = read_from(start)
        replies = sum(1 for ln in text.splitlines() if " < OK" in ln or " < ERR" in ln)
        if replies >= len(args):
            break
        time.sleep(0.05)
    time.sleep(0.1)  # catch trailing lines
    print(read_from(start), end="")


if __name__ == "__main__":
    main()
