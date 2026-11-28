"""Build the Windows release: two .exe files plus a zip ready for GitHub Releases.

    python -m pip install -r requirements.txt pyinstaller
    python packaging/build_exe.py

Output in dist/:
    RNS510Emulator.exe                   the window (no console)
    rns510-cli.exe                       terminal mode
    RNS510-Emulator-<version>-windows.zip  both .exe files, the firmware, profile, a short
                                         README.txt (from packaging/README-release.txt),
                                         LICENSE and THIRD_PARTY_NOTICES.txt

THIRD_PARTY_NOTICES.txt collects the licenses of everything bundled into the .exe files:
Python's own LICENSE.txt and PyInstaller's COPYING.txt from the build machine, plus the
texts in packaging/licenses/. If you build with a different Python version, check that
its bundled libraries are still the ones listed there.
"""
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rns510 import __version__  # noqa: E402

# Where people get the source for a release.
SOURCE_URL = "https://github.com/KitioAdfafas/VW-RNS-510-Can-Emulator"

DIST = os.path.join(ROOT, "dist")
WORK = os.path.join(ROOT, "build")
PROFILE = os.path.join(ROOT, "profiles", "rns510_pq46.json")

EXES = [
    # name, launcher, console window
    ("RNS510Emulator", "gui_launcher.py", False),
    ("rns510-cli", "cli_launcher.py", True),
]

# Files copied into the zip next to the .exe files (source path, path in the zip)
EXTRAS = [
    ("LICENSE", "LICENSE"),
    ("profiles/rns510_pq46.json", "profiles/rns510_pq46.json"),
    ("firmware/rns510_emu/rns510_emu.ino", "firmware/rns510_emu/rns510_emu.ino"),
]


def build(name, launcher, console):
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onefile", "--noconfirm", "--clean",
        "--console" if console else "--windowed",
        "--name", name,
        "--paths", ROOT,
        "--add-data", f"{PROFILE}{os.pathsep}profiles",
        "--distpath", DIST,
        "--workpath", WORK,
        "--specpath", WORK,
        os.path.join(ROOT, "packaging", launcher),
    ]
    print(f"\n=== {name}.exe")
    subprocess.run(cmd, check=True)


def _read(path, what):
    if not os.path.isfile(path):
        sys.exit(f"Missing {what}: {path}. The release must ship third-party license notices.")
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().strip()


def make_notices():
    """THIRD_PARTY_NOTICES.txt: licenses of everything PyInstaller packs into the .exe files."""
    import PyInstaller
    pyi_license = os.path.join(os.path.dirname(os.path.dirname(PyInstaller.__file__)),
                               f"pyinstaller-{PyInstaller.__version__}.dist-info", "licenses", "COPYING.txt")
    py_version = ".".join(map(str, sys.version_info[:3]))
    lic = os.path.join(ROOT, "packaging", "licenses")
    sections = [
        (f"Python {py_version} (Python Software Foundation License), including the Microsoft Visual C++ "
         "runtime terms, bzip2, libffi, Zstandard, OpenSSL (Apache License 2.0) and Tcl/Tk",
         _read(os.path.join(sys.base_prefix, "LICENSE.txt"), "Python's LICENSE.txt")),
        ("libmpdec (used by Python's decimal module)", _read(os.path.join(lic, "libmpdec.txt"), "libmpdec license")),
        ("zlib", _read(os.path.join(lic, "zlib.txt"), "zlib license")),
        ("pyserial 3.5 (BSD-3-Clause)", _read(os.path.join(lic, "pyserial.txt"), "pyserial license")),
        (f"PyInstaller {PyInstaller.__version__} bootloader (GPL-2.0-or-later with the bootloader exception) "
         "and run-time hooks (Apache License 2.0)", _read(pyi_license, "PyInstaller's COPYING.txt")),
    ]
    head = (
        f"RNS 510 Bench Emulator {__version__}: third-party software notices\n\n"
        "RNS510Emulator.exe and rns510-cli.exe are licensed under the GNU General Public\n"
        "License version 3 (see LICENSE). Source code: " + SOURCE_URL + "\n\n"
        "The .exe files also contain the third-party software listed below, each under its\n"
        "own license. xz/liblzma and libtommath are also included; they are public domain or\n"
        "0BSD and need no notice.\n\n"
        + "\n".join(f"  {k + 1}. {title}" for k, (title, _) in enumerate(sections))
    )
    bar = "=" * 78
    body = "\n\n".join(f"{bar}\n{k + 1}. {title}\n{bar}\n\n{text}" for k, (title, text) in enumerate(sections))
    return head + "\n\n\n" + body + "\n"


def make_readme():
    """README.txt for the zip: a short guide that points to the repository for the rest."""
    text = _read(os.path.join(ROOT, "packaging", "README-release.txt"), "release README")
    return text.replace("{version}", __version__).replace("{source_url}", SOURCE_URL) + "\n"


def make_zip():
    path = os.path.join(DIST, f"RNS510-Emulator-{__version__}-windows.zip")
    top = f"RNS510-Emulator-{__version__}"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, _, _ in EXES:
            z.write(os.path.join(DIST, name + ".exe"), f"{top}/{name}.exe")
        for src, dst in EXTRAS:
            z.write(os.path.join(ROOT, src), f"{top}/{dst}")
        z.writestr(f"{top}/README.txt", make_readme().replace("\n", "\r\n"))
        z.writestr(f"{top}/THIRD_PARTY_NOTICES.txt", make_notices().replace("\n", "\r\n"))
    return path


def main():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        sys.exit("PyInstaller is not installed: python -m pip install pyinstaller")
    if sys.platform != "win32":
        sys.exit("Build on Windows: PyInstaller makes executables for the system it runs on.")
    shutil.rmtree(DIST, ignore_errors=True)
    for exe in EXES:
        build(*exe)
    path = make_zip()
    print(f"\nDone: {os.path.relpath(path, ROOT)}")


if __name__ == "__main__":
    main()
