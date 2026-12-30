import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from logic_studio_mcp import mcu_daemon, mcu


class TestMcuDaemon(unittest.TestCase):
    def test_pinned_uids_create_and_reload(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "uid.json"
            d1, s1 = mcu_daemon.load_or_create_pinned_uids(p)
            self.assertEqual((d1, s1), (mcu_daemon.DEFAULT_DEST_UID, mcu_daemon.DEFAULT_SRC_UID))
            self.assertTrue(p.is_file())
            d2, s2 = mcu_daemon.load_or_create_pinned_uids(p)
            self.assertEqual((d2, s2), (d1, s1))

    def test_daemon_state_handshake_and_lcd(self):
        st = mcu_daemon.DaemonMcuState()
        q = bytes([0xF0, 0x00, 0x00, 0x66, 0x14, 0x00, 0xF7])
        reply = st.apply_midi(q)
        self.assertIsNotNone(reply)
        self.assertTrue(st.handshake_seen)
        self.assertEqual(reply[:6], bytes([0xF0, 0x00, 0x00, 0x66, 0x14, 0x01]))
        lcd_msg = bytes([0xF0, 0x00, 0x00, 0x66, 0x14, 0x12, 0x00]) + b"Kick   Snare  " + b"\xF7"
        self.assertIsNone(st.apply_midi(lcd_msg))
        r1, _ = st.lcd_rows()
        self.assertTrue(r1.startswith("Kick   Snare"))
        d = st.to_dict()
        self.assertEqual(d["rx_count"], 2)
        self.assertTrue(d["handshake_seen"])

    def test_split_midi_messages(self):
        buf = bytes([0x90, 0x10, 0x7F, 0xE0, 0x00, 0x40, 0xF0, 0x00, 0x00, 0x66, 0x14, 0x00, 0xF7])
        msgs = mcu_daemon._split_midi_messages(buf)
        self.assertEqual(len(msgs), 3)
        self.assertEqual(msgs[0], bytes([0x90, 0x10, 0x7F]))
        self.assertEqual(msgs[1], bytes([0xE0, 0x00, 0x40]))
        self.assertEqual(msgs[2][0], 0xF0)
        self.assertEqual(msgs[2][-1], 0xF7)

    def test_handshake_guard_blocks_blind_write(self):
        m = mcu.LogicMcu("LogicMCP")
        m._use_daemon = False
        m._connected = True
        m.state.rx_count = 0
        with patch.object(m, "ensure_synced", return_value=None):
            with self.assertRaises(RuntimeError):
                m._assert_handshake_ready()

    def test_daemon_status_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            st = mcu_daemon.daemon_status(Path(td) / "none.sock", Path(td) / "none.pid")
            self.assertFalse(st["running"])
            self.assertFalse(st["socket_exists"])


if __name__ == "__main__":
    unittest.main()