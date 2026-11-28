"""Entry point for rns510-cli.exe (terminal mode).

    rns510-cli COM4       connect to the board on COM4
    rns510-cli --demo     simulated board and radio
"""
import sys

from rns510.__main__ import main

if "--cli" not in sys.argv:
    sys.argv[1:1] = ["--cli"]
main()
