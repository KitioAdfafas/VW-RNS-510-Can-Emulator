"""Tests for the decoder and the emulator logic, run against the simulated board.

    python -m unittest discover tests
"""
import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from rns510 import bap  # noqa: E402
from rns510.emulator import Emulator, EmulatorError, load_profile  # noqa: E402
from rns510.link import CommandError, Link  # noqa: E402
from rns510.sim import SimBoard  # noqa: E402

PROFILE = os.path.join(ROOT, "profiles", "rns510_pq46.json")


def frames(text):
    return [bytes.fromhex(line) for line in text.strip().splitlines()]


class BapTest(unittest.TestCase):
    def test_short_message_from_the_bench(self):
        msg = bap.Reassembler().feed(0x66C, bytes.fromhex("4C 52 08 01"))
        self.assertEqual((msg.opcode, msg.lsg, msg.fct, msg.data), (4, 0x31, 0x12, b"\x08\x01"))
        self.assertEqual(bap.describe(msg), "Volume 8, bar on screen")

    def test_long_message_from_the_bench(self):
        # HDD now playing (artist / title / album), same layout as the radio sends
        r = bap.Reassembler()
        msg = None
        for f in frames("""
                80 16 4C 55 06 41 72 74
                C0 69 73 74 05 54 72 61
                C1 63 6B 05 41 6C 62 75
                C2 6D 00 01 00"""):
            msg = r.feed(0x66C, f)
        self.assertEqual(bap.parse_now_playing(msg.data)[0], ["Artist", "Track", "Album"])
        state = bap.RadioState()
        self.assertTrue(state.update(msg))
        self.assertEqual((state.title, state.subtitle), ("Track", "Artist / Album"))

    def test_station_with_frequency(self):
        state = bap.RadioState()
        r = bap.Reassembler()
        state.update(r.feed(0x66C, bytes.fromhex("4C 50 01 01 01 00")))
        for f in frames("80 0D 4C 55 07 53 54 41\nC0 54 49 4F 4E 00 00 01\nC1 E8 03"):
            msg = r.feed(0x66C, f)
        state.update(msg)
        self.assertEqual((state.source, state.title, state.subtitle), ("FM, preset 1", "STATION", "100.0 MHz"))

    def test_unnamed_station_shows_frequency_once(self):
        state = bap.RadioState()
        r = bap.Reassembler()
        state.update(r.feed(0x66C, bytes.fromhex("4C 50 01 01 00 00")))
        for f in frames("""
                80 0E 4C 55 08 39 39 2E
                C0 35 20 4D 48 7A 00 00
                C1 00 E3 03"""):
            msg = r.feed(0x66C, f)
        state.update(msg)
        self.assertEqual((state.source, state.title, state.subtitle), ("FM", "99.5 MHz", ""))

    def test_aux_source(self):
        msg = bap.Reassembler().feed(0x66C, bytes.fromhex("4C 50 0E 00 00 00"))
        self.assertEqual(bap.describe(msg), "Source: AUX")

    def test_source_change_clears_old_title(self):
        state = bap.RadioState()
        r = bap.Reassembler()
        state.update(r.feed(0x66C, bytes.fromhex("4C 50 01 01 01 00")))
        for f in frames("80 0D 4C 55 07 53 54 41\nC0 54 49 4F 4E 00 00 01\nC1 E8 03"):
            msg = r.feed(0x66C, f)
        state.update(msg)
        state.update(r.feed(0x66C, bytes.fromhex("4C 50 01 01 02 00")))   # other preset, same source
        self.assertEqual(state.title, "STATION")
        state.update(r.feed(0x66C, bytes.fromhex("4C 50 0E 00 00 00")))   # AUX
        self.assertEqual((state.source, state.title, state.subtitle), ("AUX", "", ""))

    def test_shortened_name_is_utf8(self):
        name = "A Long Track Na‥".encode("utf-8")
        lines, _, _ = bap.parse_now_playing(bytes([len(name)]) + name + b"\x00\x00\x00\x00\x00")
        self.assertEqual(lines[0], "A Long Track Na‥")

    def test_broken_sequence_is_dropped(self):
        r = bap.Reassembler()
        r.feed(0x66C, bytes.fromhex("80 0D 4C 55 07 53 54 41"))
        self.assertIsNone(r.feed(0x66C, bytes.fromhex("C1 E8 03")))

    def test_encode_round_trip(self):
        data = bytes(range(30))
        r = bap.Reassembler()
        msg = None
        for f in bap.encode(4, 0x31, 0x15, data):
            self.assertLessEqual(len(f), 8)
            msg = r.feed(0x66C, f)
        self.assertEqual((msg.opcode, msg.lsg, msg.fct, msg.data), (4, 0x31, 0x15, data))

    def test_network_frame(self):
        self.assertEqual(bap.describe_nm(bytes.fromhex("16 04 05 01 00 02 00 00")),
                         "Alone on the bus, radio on, sees ignition")
        self.assertIn("ready to sleep", bap.describe_nm(bytes.fromhex("16 14 00 00 00 00 00 00")))


class EmulatorTest(unittest.TestCase):
    def setUp(self):
        self.board = SimBoard()
        self.link = Link(self.board)
        profile = load_profile(PROFILE)
        profile["ignition"]["off_hold_ms"] = 200     # keep the tests quick
        self.emu = Emulator(self.link, profile)
        self.emu.connect()

    def tearDown(self):
        self.link.close()

    def wait(self, condition, timeout=4.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if condition():
                return True
            time.sleep(0.02)
        return False

    def test_run_puts_all_frames_on_the_bus(self):
        self.emu.set_ignition("run")
        self.assertTrue(self.emu.running)
        self.assertEqual(set(self.board.slots), {0x575, 0x635, 0x531, 0x5C1, 0x65D})
        self.assertEqual(self.board.slots[0x575]["data"][0], 0xC7)
        self.assertTrue(self.wait(lambda: self.emu.radio.display == 0), "radio did not report ignition on")
        self.assertEqual(self.emu.radio.title, "98.0 MHz")

    def test_acc_then_run_changes_one_byte(self):
        self.emu.set_ignition("acc")
        self.assertEqual(self.board.slots[0x575]["data"][0], 0x01)
        self.emu.set_ignition("run")
        self.assertEqual(bytes(self.board.slots[0x575]["data"]), bytes.fromhex("C7 00 00 20"))

    def test_reverse_keeps_other_bits(self):
        self.emu.set_ignition("run")
        self.emu.frames[0x531]["data"][0] = 0xC1          # lights on, set behind the emulator's back
        self.emu.set_reverse(True)
        self.assertEqual(self.board.slots[0x531]["data"][0], 0xE1)
        self.emu.set_reverse(False)
        self.assertEqual(self.board.slots[0x531]["data"][0], 0xC1)

    def test_signals_set_while_off_apply_at_start(self):
        self.emu.set_illumination(40)
        self.emu.set_reverse(True)
        self.assertEqual(self.board.slots, {})
        self.emu.set_ignition("run")
        self.assertEqual(self.board.slots[0x635]["data"][0], 40)
        self.assertEqual(self.board.slots[0x531]["data"][0], 0x20)

    def test_volume_press_and_hold(self):
        self.emu.set_ignition("run")
        self.assertTrue(self.wait(lambda: self.emu.radio.volume == 3))
        self.emu.press(0x06)
        self.assertTrue(self.wait(lambda: self.emu.radio.volume == 4), "one press should be one step")
        time.sleep(0.4)
        self.emu.hold_start(0x06)
        time.sleep(1.3)
        self.emu.hold_end()
        self.assertGreaterEqual(self.emu.radio.volume, 8, "a hold should repeat")
        self.assertEqual(self.board.slots[0x5C1]["data"][0], 0x00, "button must be released after the hold")

    def test_wheel_needs_ignition(self):
        with self.assertRaises(EmulatorError):
            self.emu.press(0x06)

    def test_park_stops_everything_and_radio_sleeps(self):
        self.emu.set_ignition("run")
        self.assertTrue(self.wait(lambda: self.emu.radio.display == 0))
        self.emu.park()
        self.assertFalse(self.emu.running)
        self.assertEqual(self.emu.ignition, "off")
        self.assertFalse(self.board.bus_active())
        self.assertTrue(self.wait(lambda: self.board.radio.asleep, timeout=5), "radio should go silent")

    def test_park_from_cold_sends_off_first(self):
        self.emu.park()
        self.assertEqual(self.board.slots[0x575]["data"][0], 0x10)
        self.assertFalse(self.board.bus_active())

    def test_raw_frame_survives_off_and_run(self):
        self.emu.raw_add(0x571, bytes.fromhex("8F 5F 00 09 04 00"), 500)
        self.emu.set_ignition("run")
        self.emu.park()
        self.emu.set_ignition("run")
        self.assertEqual(self.board.slots[0x571]["period"], 500)

    def test_board_error_is_raised(self):
        with self.assertRaises(CommandError):
            self.link.command("NONSENSE")

    def test_stat_and_table(self):
        self.emu.set_ignition("run")
        self.assertIn("tx_ok", self.emu.stat())
        row = {r[0]: r for r in self.emu.table()}
        self.assertEqual(row[0x531][2], "00 00 xx xx")
        self.assertEqual(row[0x65D][2], "19 00 00 F0 F7 xx xx xx")


if __name__ == "__main__":
    unittest.main()
