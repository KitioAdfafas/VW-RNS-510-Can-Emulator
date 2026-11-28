// RNS 510 ignition test - which frame wakes the radio?
// Arduino Nano/Uno + MCP2515 (8 MHz crystal), MCP_CAN library (coryjfowler)
// Wiring: CS = D10, INT = D2 (INT not used here). CAN at 100 kbps.
//
// Serial Monitor at 115200, line ending "Newline". Commands (one letter):
//   1 = send ONLY 0x575 (ignition state)
//   2 = send ONLY 0x531 (rolling counter frame)
//   3 = send BOTH
//   0 = send nothing (stop)
//   r = ignition RUN  (0x575 byte0 = C7)
//   a = ignition ACC  (0x575 byte0 = 01)
//   o = ignition OFF  (0x575 byte0 = 10)
//   ? = print current state

#include <SPI.h>
#include <mcp_can.h>

MCP_CAN CAN0(10);

byte mode = 0;          // 0 none, 1 = 575 only, 2 = 531 only, 3 = both
byte ignByte = 0xC7;    // RUN by default
byte counter = 0;       // high nibble counter for 0x531

unsigned long t575 = 0, t531 = 0;
const unsigned long P575 = 196;  // ms, from log
const unsigned long P531 = 50;   // ms, from log (counter steps 0x10 per frame)

void printState() {
  Serial.print(F("mode="));
  Serial.print(mode);
  Serial.print(F(" (0x575 "));
  Serial.print((mode & 1) ? F("ON") : F("off"));
  Serial.print(F(", 0x531 "));
  Serial.print((mode & 2) ? F("ON") : F("off"));
  Serial.print(F(")  ign=0x"));
  Serial.println(ignByte, HEX);
}

void setup() {
  Serial.begin(115200);
  while (CAN0.begin(MCP_ANY, CAN_100KBPS, MCP_8MHZ) != CAN_OK) {
    Serial.println(F("MCP2515 init failed, retrying..."));
    delay(500);
  }
  CAN0.setMode(MCP_NORMAL);
  Serial.println(F("MCP2515 OK, 100 kbps. Commands: 1 2 3 0 r a o ?"));
  printState();
}

void loop() {
  if (Serial.available()) {
    char c = Serial.read();
    switch (c) {
      case '0': mode = 0; break;
      case '1': mode = 1; break;
      case '2': mode = 2; break;
      case '3': mode = 3; break;
      case 'r': ignByte = 0xC7; break;
      case 'a': ignByte = 0x01; break;
      case 'o': ignByte = 0x10; break;
      case '?': break;
      default: return;  // ignore newline and junk
    }
    printState();
  }

  unsigned long now = millis();

  if ((mode & 1) && now - t575 >= P575) {
    t575 = now;
    byte d[4] = { ignByte, 0x00, 0x00, 0x20 };
    if (CAN0.sendMsgBuf(0x575, 0, 4, d) != CAN_OK) Serial.println(F("TX fail 0x575"));
  }

  if ((mode & 2) && now - t531 >= P531) {
    t531 = now;
    byte d[4] = { 0x00, 0x00, counter, counter };
    if (CAN0.sendMsgBuf(0x531, 0, 4, d) != CAN_OK) Serial.println(F("TX fail 0x531"));
    counter += 0x10;  // 00,10,20 ... F0, wraps to 00
  }
}
