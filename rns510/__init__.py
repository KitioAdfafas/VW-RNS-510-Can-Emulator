"""PC side of the RNS 510 bench emulator (firmware in firmware/rns510_emu)."""
import os
import sys

__version__ = "1.0.0"

if getattr(sys, "frozen", False):
    # Built .exe: bundled files are unpacked to a temp folder, logs go next to the .exe
    _BUNDLE = sys._MEIPASS
    HOME = os.path.dirname(sys.executable)
else:
    _BUNDLE = HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_PROFILE = os.path.join("profiles", "rns510_pq46.json")
# a profiles folder next to the .exe overrides the bundled one, so codes can be edited
PROFILE_PATH = next((p for p in (os.path.join(HOME, _PROFILE), os.path.join(_BUNDLE, _PROFILE))
                     if os.path.exists(p)), os.path.join(_BUNDLE, _PROFILE))
LOG_DIR = os.path.join(HOME, "bench")
