// RNS 510 CAN emulator firmware
// Arduino Uno/Nano + MCP2515 (8 MHz crystal), MCP_CAN library (coryjfowler), CAN 100 kbps.
// Wiring: CS = D10. INT is not used, the MCP2515 is polled over SPI.
//
// Serial 115200, one command per line (Newline). IDs and data bytes are hex,
// periods and durations are decimal ms. Every command gets exactly one final
// line starting with OK or ERR. Lines the board sends on its own start with
// RX (received frame), EVT (something happened) or WARN.
// Send HELP for the command list.
//
// The board owns all timing: periodic frames keep running when the PC is idle.
// It boots silent, nothing is sent until a frame is added.

#include <SPI.h>
#include <mcp_can.h>

MCP_CAN CAN0(10);

#define MAX_SLOTS 16
#define MAX_SEEN  48
#define LINE_MAX  80

struct Slot {
  uint16_t id;        // 0 = free slot
  uint8_t dlc;
  uint8_t data[8];
  uint16_t period;
  uint32_t last;
  uint8_t en;
  uint8_t ctrA, ctrB, ctrStep;  // rolling counter, ctrStep 0 = off
};
Slot slots[MAX_SLOTS];

// One temporary override at a time (steering wheel button hold and similar)
struct Burst {
  uint8_t active, slot, temp, en;
  uint8_t data[8];
  uint16_t period;
  uint32_t end;
} burst;

// Last payload per received ID, for MON 2 (print changes only)
struct Seen {
  uint16_t id;
  uint8_t dlc;
  uint8_t data[8];
};
Seen seen[MAX_SEEN];
uint8_t nSeen;

// Cluster clock on 0x65D. Confirmed on the RNS 510 clock screen.
// Bits (frame as little endian 64 bit): 44..48 hours, 49..54 minutes,
// 55..60 seconds. In the VW layout bits 0..7 are a counter and 8..27 the
// odometer, sent as 0 here. Bits 28..43 are kept from the car log.
#define CLOCK_ID 0x65D
const uint8_t clockDefault[8] = {0x19, 0x00, 0x00, 0xF0, 0xF7, 0x1F, 0x00, 0x00};
uint8_t clockOn;
uint32_t clockBase;   // seconds since midnight at clockSetMs
uint32_t clockSetMs;

// Watchdog: if the PC sends nothing for wdSec seconds, park the radio without it.
// Park = write wdVal into byte wdIdx of frame wdId (the ignition OFF state),
// keep sending for wdHold ms, then disable every frame so the radio can sleep.
uint16_t wdSec;       // 0 = watchdog off
uint16_t wdId, wdHold;
uint8_t wdIdx, wdVal;
uint8_t wdParking;
uint32_t lastCmdMs, wdParkStart;

uint8_t monMode;  // 0 off, 1 all frames, 2 changes only
uint32_t txOk, txFail, rxCount, rxDropped;
uint32_t lastFailMsg;

char line[LINE_MAX];
uint8_t lineLen;
uint8_t lineOver;

// ---------- helpers ----------

void printHex2(uint8_t b) {
  if (b < 0x10) Serial.print('0');
  Serial.print(b, HEX);
}

void printId(uint16_t id) {
  if (id < 0x100) Serial.print('0');
  if (id < 0x10) Serial.print('0');
  Serial.print(id, HEX);
}

void printBytes(const uint8_t *d, uint8_t n) {
  for (uint8_t i = 0; i < n; i++) {
    Serial.print(' ');
    printHex2(d[i]);
  }
}

bool parseNum(const char *s, uint8_t base, uint32_t *out) {
  if (!s || !*s) return false;
  char *end;
  *out = strtoul(s, &end, base);
  return *end == 0;
}

bool parseId(const char *s, uint16_t *id) {
  uint32_t v;
  if (!parseNum(s, 16, &v) || v == 0 || v > 0x7FF) return false;
  *id = v;
  return true;
}

// Parses n hex bytes from tok[0..n-1]
bool parseBytes(char **tok, uint8_t n, uint8_t *out) {
  for (uint8_t i = 0; i < n; i++) {
    uint32_t v;
    if (!parseNum(tok[i], 16, &v) || v > 0xFF) return false;
    out[i] = v;
  }
  return true;
}

int8_t findSlot(uint16_t id) {
  for (uint8_t i = 0; i < MAX_SLOTS; i++)
    if (slots[i].id == id) return i;
  return -1;
}

int8_t freeSlot() {
  for (uint8_t i = 0; i < MAX_SLOTS; i++)
    if (slots[i].id == 0) return i;
  return -1;
}

bool sendFrame(uint16_t id, uint8_t dlc, uint8_t *data) {
  if (CAN0.sendMsgBuf(id, 0, dlc, data) == CAN_OK) {
    txOk++;
    return true;
  }
  txFail++;
  // No ACK usually means the radio is off, asleep or CAN H/L is not connected.
  // Warn at most once per second so the serial link does not flood.
  uint32_t now = millis();
  if (now - lastFailMsg >= 1000) {
    lastFailMsg = now;
    Serial.print(F("WARN TX fail "));
    printId(id);
    Serial.print(F(" total "));
    Serial.println(txFail);
  }
  return false;
}

void encodeClock(uint8_t *d) {
  uint32_t t = (clockBase + (millis() - clockSetMs) / 1000) % 86400UL;
  uint8_t h = t / 3600, m = (t / 60) % 60, s = t % 60;
  d[5] = (d[5] & 0x0F) | ((h & 0x0F) << 4);
  d[6] = (h >> 4) | (m << 1) | ((s & 1) << 7);
  d[7] = (d[7] & 0xE0) | (s >> 1);
}

void endBurst() {
  Slot &s = slots[burst.slot];
  Serial.print(F("EVT BURST END "));
  printId(s.id);
  Serial.println();
  if (burst.temp) {
    s.id = 0;
  } else {
    memcpy(s.data, burst.data, 8);
    s.period = burst.period;
    s.en = burst.en;
    s.last = millis() - s.period;  // send the restored payload right away
  }
  burst.active = 0;
}

void cancelBurstOnSlot(int8_t i) {
  if (burst.active && burst.slot == i) burst.active = 0;
}

void printSlot(uint8_t i) {
  Slot &s = slots[i];
  Serial.print(F("SLOT "));
  printId(s.id);
  Serial.print(' ');
  Serial.print(s.dlc);
  Serial.print(' ');
  Serial.print(s.period);
  Serial.print(s.en ? F(" EN") : F(" DIS"));
  printBytes(s.data, s.dlc);
  if (s.ctrStep) {
    Serial.print(F(" CTR "));
    Serial.print(s.ctrA);
    Serial.print(' ');
    Serial.print(s.ctrB);
    Serial.print(' ');
    printHex2(s.ctrStep);
  }
  if (burst.active && burst.slot == i) Serial.print(F(" BURST"));
  Serial.println();
}

void printHelp() {
  Serial.println(F("ADD <id> <dlc> <ms> <bytes>   add or replace a periodic frame"));
  Serial.println(F("DEL <id>                      remove it"));
  Serial.println(F("SET <id> <idx> <byte>         change one byte"));
  Serial.println(F("DATA <id> <bytes>             replace all bytes"));
  Serial.println(F("PER <id> <ms>                 change period"));
  Serial.println(F("EN <id|ALL> / DIS <id|ALL>    enable / disable"));
  Serial.println(F("CTR <id> <a> <b> <step>       counter: byte a += step per frame, byte b mirrors a (step 0 = off)"));
  Serial.println(F("TX <id> <dlc> <bytes>         send once"));
  Serial.println(F("BURST <id> <ms> <dur> <bytes> send at <ms> for <dur> ms, then restore"));
  Serial.println(F("BEND                          end a running burst now"));
  Serial.println(F("TIME <hh> <mm> <ss> | OFF     run the clock on 65D (adds the frame if missing)"));
  Serial.println(F("WD <sec> <id> <idx> <byte> <hold ms>  no command for <sec> s: set that byte, wait, stop all"));
  Serial.println(F("WD 0                          watchdog off.  PING  VER"));
  Serial.println(F("STOP                          disable all frames"));
  Serial.println(F("CLR                           delete all frames"));
  Serial.println(F("LIST  STAT  MON <0|1|2>       (MON 1 all RX, MON 2 RX changes only)"));
  Serial.println(F("OK HELP"));
}

// ---------- command handling ----------

void handleLine(char *ln) {
  for (char *p = ln; *p; p++) *p = toupper(*p);

  char *tok[14];
  uint8_t n = 0;
  for (char *t = strtok(ln, " \t,:"); t && n < 14; t = strtok(NULL, " \t,:")) tok[n++] = t;
  if (n == 0) return;

  const char *cmd = tok[0];
  uint16_t id;
  uint32_t v1, v2;
  int8_t i;

  if (!strcmp(cmd, "ADD")) {
    // ADD id dlc period bytes...
    if (n < 4 || !parseId(tok[1], &id) || !parseNum(tok[2], 10, &v1) || v1 > 8 ||
        !parseNum(tok[3], 10, &v2) || v2 < 10 || v2 > 60000 || n != 4 + v1) {
      Serial.println(F("ERR ADD <id> <dlc> <ms 10..60000> <dlc bytes>"));
      return;
    }
    uint8_t d[8] = {0};
    if (!parseBytes(tok + 4, v1, d)) { Serial.println(F("ERR bad byte")); return; }
    i = findSlot(id);
    if (i < 0) i = freeSlot();
    if (i < 0) { Serial.println(F("ERR table full")); return; }
    cancelBurstOnSlot(i);
    Slot &s = slots[i];
    s.id = id;
    s.dlc = v1;
    memcpy(s.data, d, 8);
    s.period = v2;
    s.en = 1;
    s.ctrStep = 0;
    s.last = millis() - s.period;  // first frame goes out immediately
    Serial.print(F("OK ADD "));
    printId(id);
    Serial.println();

  } else if (!strcmp(cmd, "DEL")) {
    if (n != 2 || !parseId(tok[1], &id) || (i = findSlot(id)) < 0) { Serial.println(F("ERR DEL <id>, id not in table")); return; }
    cancelBurstOnSlot(i);
    slots[i].id = 0;
    if (id == CLOCK_ID) clockOn = 0;
    Serial.print(F("OK DEL "));
    printId(id);
    Serial.println();

  } else if (!strcmp(cmd, "SET")) {
    if (n != 4 || !parseId(tok[1], &id) || (i = findSlot(id)) < 0 ||
        !parseNum(tok[2], 10, &v1) || v1 >= slots[i].dlc ||
        !parseNum(tok[3], 16, &v2) || v2 > 0xFF) {
      Serial.println(F("ERR SET <id> <idx> <byte>, id in table, idx < dlc"));
      return;
    }
    slots[i].data[v1] = v2;
    printSlot(i);
    Serial.println(F("OK SET"));

  } else if (!strcmp(cmd, "DATA")) {
    if (n < 2 || !parseId(tok[1], &id) || (i = findSlot(id)) < 0 || n != 2 + slots[i].dlc) {
      Serial.println(F("ERR DATA <id> <dlc bytes>, id in table"));
      return;
    }
    if (!parseBytes(tok + 2, slots[i].dlc, slots[i].data)) { Serial.println(F("ERR bad byte")); return; }
    printSlot(i);
    Serial.println(F("OK DATA"));

  } else if (!strcmp(cmd, "PER")) {
    if (n != 3 || !parseId(tok[1], &id) || (i = findSlot(id)) < 0 ||
        !parseNum(tok[2], 10, &v1) || v1 < 10 || v1 > 60000) {
      Serial.println(F("ERR PER <id> <ms 10..60000>"));
      return;
    }
    slots[i].period = v1;
    printSlot(i);
    Serial.println(F("OK PER"));

  } else if (!strcmp(cmd, "EN") || !strcmp(cmd, "DIS")) {
    uint8_t en = cmd[0] == 'E';
    if (n == 2 && !strcmp(tok[1], "ALL")) {
      for (uint8_t k = 0; k < MAX_SLOTS; k++) {
        slots[k].en = en;
        if (en) slots[k].last = millis() - slots[k].period;
      }
    } else if (n == 2 && parseId(tok[1], &id) && (i = findSlot(id)) >= 0) {
      slots[i].en = en;
      if (en) slots[i].last = millis() - slots[i].period;
    } else {
      Serial.println(F("ERR EN|DIS <id|ALL>"));
      return;
    }
    Serial.println(en ? F("OK EN") : F("OK DIS"));

  } else if (!strcmp(cmd, "CTR")) {
    uint32_t a, b, step;
    if (n != 5 || !parseId(tok[1], &id) || (i = findSlot(id)) < 0 ||
        !parseNum(tok[2], 10, &a) || a >= slots[i].dlc ||
        !parseNum(tok[3], 10, &b) || b >= slots[i].dlc ||
        !parseNum(tok[4], 16, &step) || step > 0xFF) {
      Serial.println(F("ERR CTR <id> <a> <b> <step hex>"));
      return;
    }
    slots[i].ctrA = a;
    slots[i].ctrB = b;
    slots[i].ctrStep = step;
    printSlot(i);
    Serial.println(F("OK CTR"));

  } else if (!strcmp(cmd, "TX")) {
    if (n < 3 || !parseId(tok[1], &id) || !parseNum(tok[2], 10, &v1) || v1 > 8 || n != 3 + v1) {
      Serial.println(F("ERR TX <id> <dlc> <dlc bytes>"));
      return;
    }
    uint8_t d[8] = {0};
    if (!parseBytes(tok + 3, v1, d)) { Serial.println(F("ERR bad byte")); return; }
    if (sendFrame(id, v1, d)) Serial.println(F("OK TX"));
    else Serial.println(F("ERR TX fail"));

  } else if (!strcmp(cmd, "BURST")) {
    // BURST id period dur bytes... (dlc = number of bytes given)
    if (n < 5 || !parseId(tok[1], &id) || !parseNum(tok[2], 10, &v1) || v1 < 10 || v1 > 60000 ||
        !parseNum(tok[3], 10, &v2) || v2 == 0 || n > 4 + 8) {
      Serial.println(F("ERR BURST <id> <ms> <dur ms> <bytes>"));
      return;
    }
    uint8_t dlc = n - 4;
    uint8_t d[8] = {0};
    if (!parseBytes(tok + 4, dlc, d)) { Serial.println(F("ERR bad byte")); return; }
    i = findSlot(id);
    if (i >= 0 && dlc != slots[i].dlc) { Serial.println(F("ERR BURST byte count must match the periodic frame dlc")); return; }
    if (burst.active) {
      endBurst();
      i = findSlot(id);  // a temporary slot may just have been freed
    }
    if (i >= 0) {
      burst.temp = 0;
      memcpy(burst.data, slots[i].data, 8);
      burst.period = slots[i].period;
      burst.en = slots[i].en;
      slots[i].en = 1;
    } else {
      if ((i = freeSlot()) < 0) { Serial.println(F("ERR table full")); return; }
      burst.temp = 1;
      slots[i].id = id;
      slots[i].dlc = dlc;
      slots[i].ctrStep = 0;
      slots[i].en = 1;
    }
    Slot &s = slots[i];
    memcpy(s.data, d, 8);
    s.period = v1;
    s.last = millis() - s.period;
    burst.slot = i;
    burst.end = millis() + v2;
    burst.active = 1;
    Serial.print(F("OK BURST "));
    printId(id);
    Serial.println();

  } else if (!strcmp(cmd, "BEND")) {
    if (burst.active) endBurst();
    Serial.println(F("OK BEND"));

  } else if (!strcmp(cmd, "PING")) {
    Serial.println(F("OK PING"));

  } else if (!strcmp(cmd, "VER")) {
    Serial.println(F("OK VER rns510_emu 1.2"));

  } else if (!strcmp(cmd, "WD")) {
    uint32_t sec, idx, val, hold;
    if (n == 2 && parseNum(tok[1], 10, &sec) && sec == 0) {
      wdSec = 0;
      wdParking = 0;
      Serial.println(F("OK WD 0"));
      return;
    }
    if (n != 6 || !parseNum(tok[1], 10, &sec) || sec < 2 || sec > 3600 || !parseId(tok[2], &id) ||
        !parseNum(tok[3], 10, &idx) || idx > 7 || !parseNum(tok[4], 16, &val) || val > 0xFF ||
        !parseNum(tok[5], 10, &hold) || hold > 60000) {
      Serial.println(F("ERR WD <sec 2..3600> <id> <idx> <byte> <hold ms>, or WD 0"));
      return;
    }
    wdSec = sec;
    wdId = id;
    wdIdx = idx;
    wdVal = val;
    wdHold = hold;
    Serial.print(F("OK WD "));
    Serial.println(wdSec);

  } else if (!strcmp(cmd, "TIME")) {
    uint32_t h, m, sec;
    if (n == 2 && !strcmp(tok[1], "OFF")) {
      clockOn = 0;
      Serial.println(F("OK TIME OFF"));
      return;
    }
    if (n != 4 || !parseNum(tok[1], 10, &h) || h > 23 || !parseNum(tok[2], 10, &m) || m > 59 ||
        !parseNum(tok[3], 10, &sec) || sec > 59) {
      Serial.println(F("ERR TIME <hh> <mm> <ss> or TIME OFF"));
      return;
    }
    i = findSlot(CLOCK_ID);
    if (i < 0) {
      if ((i = freeSlot()) < 0) { Serial.println(F("ERR table full")); return; }
      cancelBurstOnSlot(i);
      slots[i].id = CLOCK_ID;
      slots[i].dlc = 8;
      memcpy(slots[i].data, clockDefault, 8);
      slots[i].period = 1000;
      slots[i].ctrStep = 0;
      slots[i].en = 1;
    }
    clockBase = h * 3600 + m * 60 + sec;
    clockSetMs = millis();
    clockOn = 1;
    slots[i].last = millis() - slots[i].period;  // show the new time right away
    printSlot(i);
    Serial.println(F("OK TIME"));

  } else if (!strcmp(cmd, "STOP")) {
    if (burst.active) endBurst();
    for (uint8_t k = 0; k < MAX_SLOTS; k++) slots[k].en = 0;
    Serial.println(F("OK STOP"));

  } else if (!strcmp(cmd, "CLR")) {
    burst.active = 0;
    clockOn = 0;
    for (uint8_t k = 0; k < MAX_SLOTS; k++) slots[k].id = 0;
    Serial.println(F("OK CLR"));

  } else if (!strcmp(cmd, "LIST")) {
    uint8_t cnt = 0;
    for (uint8_t k = 0; k < MAX_SLOTS; k++)
      if (slots[k].id) { printSlot(k); cnt++; }
    Serial.print(F("OK LIST "));
    Serial.println(cnt);

  } else if (!strcmp(cmd, "MON")) {
    if (n != 2 || !parseNum(tok[1], 10, &v1) || v1 > 2) { Serial.println(F("ERR MON <0|1|2>")); return; }
    monMode = v1;
    nSeen = 0;  // MON 2 starts fresh: every ID prints once, then only changes
    Serial.print(F("OK MON "));
    Serial.println(monMode);

  } else if (!strcmp(cmd, "STAT")) {
    Serial.print(F("STAT ms="));
    Serial.print(millis());
    Serial.print(F(" tx_ok="));
    Serial.print(txOk);
    Serial.print(F(" tx_fail="));
    Serial.print(txFail);
    Serial.print(F(" rx="));
    Serial.print(rxCount);
    Serial.print(F(" rx_dropped="));
    Serial.print(rxDropped);
    Serial.print(F(" mon="));
    Serial.println(monMode);
    Serial.println(F("OK STAT"));

  } else if (!strcmp(cmd, "HELP")) {
    printHelp();

  } else {
    Serial.println(F("ERR unknown command, send HELP"));
  }
}

// ---------- bus ----------

void runSlots() {
  uint32_t now = millis();
  for (uint8_t i = 0; i < MAX_SLOTS; i++) {
    Slot &s = slots[i];
    if (!s.id || !s.en || now - s.last < s.period) continue;
    s.last = now;
    if (clockOn && s.id == CLOCK_ID && s.dlc == 8) encodeClock(s.data);
    sendFrame(s.id, s.dlc, s.data);
    if (s.ctrStep) {
      s.data[s.ctrA] += s.ctrStep;
      if (s.ctrB != s.ctrA) s.data[s.ctrB] = s.data[s.ctrA];
    }
  }
  if (burst.active && (int32_t)(now - burst.end) >= 0) endBurst();
}

void reportRx(uint16_t id, uint8_t dlc, uint8_t *d) {
  int8_t k = -1;
  if (monMode == 2) {
    for (uint8_t j = 0; j < nSeen; j++)
      if (seen[j].id == id) { k = j; break; }
    if (k >= 0 && seen[k].dlc == dlc && !memcmp(seen[k].data, d, dlc)) return;
  }
  // Never block the scheduler on a full serial buffer, count the drop instead.
  // In MON 2 a dropped change is not stored, so it prints on the next frame.
  if (Serial.availableForWrite() < 48) { rxDropped++; return; }
  if (monMode == 2) {
    if (k < 0 && nSeen < MAX_SEEN) k = nSeen++;
    if (k >= 0) {
      seen[k].id = id;
      seen[k].dlc = dlc;
      memcpy(seen[k].data, d, dlc);
    }
  }
  Serial.print(F("RX "));
  Serial.print(millis());
  Serial.print(' ');
  printId(id);
  Serial.print(' ');
  Serial.print(dlc);
  printBytes(d, dlc);
  Serial.println();
}

void runWatchdog() {
  uint32_t now = millis();
  if (wdParking) {
    if (now - wdParkStart < wdHold) return;
    if (burst.active) endBurst();
    for (uint8_t k = 0; k < MAX_SLOTS; k++) slots[k].en = 0;
    wdParking = 0;
    wdSec = 0;  // one shot, the PC arms it again when it is back
    Serial.println(F("EVT WD STOPPED"));
  } else if (wdSec && now - lastCmdMs >= (uint32_t)wdSec * 1000) {
    int8_t i = findSlot(wdId);
    if (i >= 0 && wdIdx < slots[i].dlc) slots[i].data[wdIdx] = wdVal;
    wdParking = 1;
    wdParkStart = now;
    Serial.println(F("EVT WD PARK"));
  }
}

void pollRx() {
  // At most 2 frames per loop so periodic TX stays on time
  for (uint8_t k = 0; k < 2 && CAN0.checkReceive() == CAN_MSGAVAIL; k++) {
    uint32_t rid;
    uint8_t ext, len, buf[8];
    if (CAN0.readMsgBuf(&rid, &ext, &len, buf) != CAN_OK) return;
    rxCount++;
    if (len > 8) len = 8;
    if (monMode && !ext) reportRx(rid & 0x7FF, len, buf);
  }
}

// ---------- main ----------

void setup() {
  Serial.begin(115200);
  while (CAN0.begin(MCP_ANY, CAN_100KBPS, MCP_8MHZ) != CAN_OK) {
    Serial.println(F("ERR MCP2515 init failed, retrying"));
    delay(500);
  }
  CAN0.setMode(MCP_NORMAL);
  Serial.println(F("OK READY rns510_emu 1.2, CAN 100 kbps, all frames off. Send HELP"));
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (lineOver) {
        Serial.println(F("ERR line too long"));
      } else if (lineLen) {
        line[lineLen] = 0;
        lastCmdMs = millis();
        wdParking = 0;  // the PC is back, it decides what happens next
        handleLine(line);
      }
      lineLen = 0;
      lineOver = 0;
    } else if (lineLen < LINE_MAX - 1) {
      line[lineLen++] = c;
    } else {
      lineOver = 1;
    }
  }
  runSlots();
  runWatchdog();
  pollRx();
}
