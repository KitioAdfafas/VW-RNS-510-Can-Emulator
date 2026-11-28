RNS 510 Bench Emulator {version}
================================

Run a VW RNS 510 navigation radio on your desk, without the car. An Arduino with
an MCP2515 CAN board plays the car on the Infotainment CAN bus, and this app
tells it what to send.

Full documentation, source code and updates:
{source_url}

BENCH USE ONLY. Do not connect this to a car's CAN bus. Use at your own risk:
see LICENSE (no warranty) and the disclaimer on the project page.


In this folder
--------------
  RNS510Emulator.exe          the app (add --demo to try it without hardware)
  rns510-cli.exe              terminal mode: rns510-cli COM4, or rns510-cli --demo
  firmware\rns510_emu\        firmware for the Arduino
  profiles\rns510_pq46.json   frames and button codes, edit to change them
  LICENSE                     GPL-3.0
  THIRD_PARTY_NOTICES.txt     licenses of the software packed into the .exe files


1. Hardware
-----------
  - Arduino Uno or Nano
  - MCP2515 CAN board with an 8 MHz crystal, termination jumper closed
  - 12 V bench supply for the radio
  - The RNS 510 and its quadlock connector (or a pigtail)

  MCP2515   Arduino
  -------   -------
  VCC       5V
  GND       GND
  CS        D10
  SO        D12
  SI        D11
  SCK       D13
  INT       not used

  Connect CAN-H and CAN-L from the MCP2515 to the radio's Infotainment CAN pins
  on the quadlock. Give the radio permanent 12 V (KL30) and ground. Check the
  pinout for your radio's connector before powering it up.


2. Flash the Arduino (once)
---------------------------
  Open firmware\rns510_emu\rns510_emu.ino in the Arduino IDE, install the
  MCP_CAN library by coryjfowler, pick your board and port, and upload.
  Then close the Arduino Serial Monitor: only one program can use the COM port.


3. Use the app
--------------
  Start RNS510Emulator.exe, pick the Arduino's COM port and click Connect.
  Connecting resets the board. Nothing is sent until you choose ACC or Run.

  - Ignition: Off, ACC or Run. Run wakes the radio.
  - Park radio and stop: sends ignition off for 3 s, then goes silent so the
    radio really sleeps.
  - Reverse gear: opens the rear camera screen.
  - Illumination: dims the display (0 % = lights off).
  - Clock: synced from the PC.
  - Steering wheel buttons: click for one step, hold to repeat.

  The app also shows what the radio reports: on/off, source, FM channel,
  volume and mute.

  With "Park the radio when the app closes" on (the default), closing the app
  parks the radio. If the PC goes away, the board parks it on its own after 10 s.

  Session logs go to the bench folder next to the .exe files.

  Windows SmartScreen may warn because the .exe files are not code signed.
  Choose More info, then Run anyway.
