"""python -m rns510            the window
python -m rns510 --demo     the window with a simulated board and radio
python -m rns510 --cli COM4 terminal mode (--cli --demo for the simulator)
"""
import argparse


def main():
    ap = argparse.ArgumentParser(prog="rns510", description="RNS 510 bench emulator")
    ap.add_argument("--demo", action="store_true", help="use a simulated board and radio")
    ap.add_argument("--cli", nargs="?", const="", metavar="PORT", help="terminal mode on PORT")
    args = ap.parse_args()
    if args.cli is not None:
        if not args.cli and not args.demo:
            ap.error("--cli needs a port, for example --cli COM4 (or add --demo)")
        from .cli import main as cli_main
        cli_main(port=args.cli, demo=args.demo)
    else:
        from .gui import main as gui_main
        gui_main(demo=args.demo)


if __name__ == "__main__":
    main()
