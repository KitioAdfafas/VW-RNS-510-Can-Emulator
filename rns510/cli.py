"""Terminal mode: the same actions as the window, typed.

    run | acc | off           ignition (off parks the radio: 3 s, then all frames stop)
    rev on|off                reverse gear
    illum <0..100>            illumination
    clock                     sync the clock to the PC
    vol+ | vol- | next | prev one press (add a number to repeat: vol+ 5)
    press <hex> [ms]          any wheel button code
    raw <board command>       straight to the firmware, e.g. raw LIST
    status                    what the radio last reported
    quit                      park the radio and leave
"""
import os
import sys
import time
from datetime import datetime

from . import LOG_DIR, PROFILE_PATH, bap
from .emulator import CommandError, Emulator, EmulatorError, LinkError, load_profile
from .link import Link, open_serial
from .sim import SimBoard



def status_line(emu):
    r, age = emu.radio, emu.bus_age()
    if age is None or age > 3:
        return "radio: asleep or not answering"
    state = bap.DISPLAY_STATES.get(r.display, "awake")
    return (f"radio: {state}, source {r.source or '-'}, {r.title or '-'}"
            f"{' (' + r.subtitle + ')' if r.subtitle else ''}, volume {'-' if r.volume is None else r.volume}")


def main(port=None, demo=False):
    # titles are UTF-8 ("‥" in shortened names), a Windows console may not print every character
    sys.stdout.reconfigure(errors="replace")
    profile = load_profile(PROFILE_PATH)
    log_path = os.path.join(LOG_DIR, datetime.now().strftime("%Y-%m-%d") + ".log")
    link = Link(SimBoard() if demo else open_serial(port), log_path=log_path)
    emu = Emulator(link, profile)
    emu.on_event = lambda kind, text: print(f"  [{kind} {text}]") if kind != "STATE" else None
    emu.connect()
    wheel = profile["wheel"]["buttons"]
    keys = {"vol+": "vol_up", "vol-": "vol_down", "next": "next", "prev": "prev"}
    print(f"Connected, firmware {emu.firmware}. All frames are off. Type help for the commands.")
    try:
        while True:
            try:
                words = input("> ").split()
            except EOFError:
                break
            if not words:
                continue
            cmd, args = words[0].lower(), words[1:]
            try:
                if cmd in ("quit", "exit"):
                    break
                elif cmd == "help":
                    print(__doc__)
                elif cmd in ("run", "acc", "off"):
                    if cmd == "off":
                        print("parking, 3 s")
                    emu.set_ignition(cmd)
                elif cmd == "rev":
                    emu.set_reverse(args[0].lower() == "on")
                elif cmd == "illum":
                    emu.set_illumination(int(args[0]))
                elif cmd == "clock":
                    emu.sync_clock()
                elif cmd in keys:
                    for _ in range(int(args[0]) if args else 1):
                        emu.press(int(wheel[keys[cmd]], 16))
                        time.sleep(0.5)
                elif cmd == "press":
                    emu.press(int(args[0], 16), int(args[1]) if len(args) > 1 else None)
                elif cmd == "raw":
                    print("\n".join(link.command(" ".join(args))))
                elif cmd == "status":
                    pass
                else:
                    print("unknown command, type help")
                    continue
                time.sleep(0.3)
                print(status_line(emu))
            except (EmulatorError, CommandError, LinkError) as e:
                print("error:", e)
            except (IndexError, ValueError):
                print("missing or bad argument, type help")
    finally:
        if emu.running:
            print("parking the radio, 3 s")
        emu.disconnect(park=True)
