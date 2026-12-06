"""Testy rdzenia (bez sprzetu): python -m unittest discover -s tests"""
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from huawei_mut import constants as C                                   # noqa: E402
from huawei_mut.engine import MutEngine                                 # noqa: E402
from huawei_mut.models import MODELS                                    # noqa: E402
from huawei_mut.protocol import (build_init_payload, build_packet, generate_ini_content,   # noqa: E402
                                 generate_ini_for_firmware, parse_ini, parse_partitions, validate_ini)


def make_fw(n=5008):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "t.bin")
    with open(p, "wb") as f:
        f.write(b"\0\0\0\0" + C.HUAWEI_MAGIC + os.urandom(n - 8))
    return p


class Packets(unittest.TestCase):
    def test_layout(self):
        data = bytes(range(256)) * 4
        pk = build_packet(C.OPCODE_DATA, data, 7, 123456, 0xDEADBEEF, "fnt-HGW", "fnt-HGW")
        self.assertEqual(len(pk), C.PACKET_SIZE)
        ctrl, n, crc, total, fwcrc = struct.unpack_from("<IIIII", pk)
        self.assertEqual((ctrl, n, crc, total, fwcrc), (0x20000400, 7, zlib.crc32(data), 123456, 0xDEADBEEF))
        self.assertEqual(pk[20:40].rstrip(b"\0"), b"fnt-HGW")
        self.assertEqual(pk[42:62].rstrip(b"\0"), b"fnt-HGW")
        self.assertEqual(pk[62:], data)

    def test_opcodes_and_padding(self):
        for op, ctrl in ((C.OPCODE_DATA, 0x20000400), (C.OPCODE_LAST, 0x40000400), (C.OPCODE_INIT, 0x80000400)):
            self.assertEqual(struct.unpack_from("<I", build_packet(op, b"x", 0, 1, 1, "a", "b"))[0], ctrl)
        self.assertEqual(build_packet(1, b"x", 0, 1, 1, "a", "b")[63:], b"\0" * 1023)
        with self.assertRaises(ValueError):
            build_packet(3, b"", 0, 0, 0, "", "")

    def test_non_ascii_ids_do_not_crash(self):
        self.assertEqual(len(build_packet(1, b"", 0, 0, 0, "zażółć" * 5, "ć")), C.PACKET_SIZE)

    def test_init_payload(self):
        parts = parse_partitions(C.PARTITIONS_NORMAL)
        self.assertEqual([p["cover"] for p in parts], [False, True])
        pl = build_init_payload(parts)
        self.assertEqual(len(pl), 64)
        name, start, end, flag, _ = struct.unpack_from("<20sIIB3s", pl, 32)
        self.assertEqual((name.rstrip(b"\0"), start, end, flag), (b"kernelfs", 0x10000, 0x3FFFFF, 2))


class Ini(unittest.TestCase):
    def test_generate_and_validate(self):
        fw = make_fw()
        ini = generate_ini_for_firmware(fw)
        self.assertEqual(validate_ini(ini, fw), [])
        self.assertNotIn(b"\r", open(ini, "rb").read())

    def test_crlf_detected(self):
        fw = make_fw()
        ini = generate_ini_for_firmware(fw)
        raw = open(ini, "rb").read().replace(b"\n", b"\r\n")
        open(ini, "wb").write(raw)
        self.assertTrue(any("CRLF" in p for p in validate_ini(ini, fw)))

    def test_tamper_detected(self):
        fw = make_fw()
        ini = generate_ini_for_firmware(fw)
        open(fw, "ab").write(b"x")
        self.assertTrue(any("IMAGE_SIZE" in p for p in validate_ini(ini, fw)))

    def test_content_crc(self):
        c = generate_ini_content("a.bin", 10, 5)
        body, crc = c.rsplit("INI_CRC_SUM=", 1)
        self.assertEqual(int(crc), zlib.crc32((body + "INI_CRC_SUM=").encode()))
        self.assertEqual(parse_ini.__name__, "parse_ini")


class Models(unittest.TestCase):
    def test_presets_sane(self):
        for m in MODELS.values():
            self.assertTrue(m.router_ip and m.pc_ip, m.name)
            self.assertEqual(m.default_partitions, m.partitions)
        self.assertTrue(MODELS["WS7200 / AX3 Pro"].verified and MODELS["WS7200 / AX3 Pro"].sources)
        self.assertFalse(MODELS["B315 (LTE)"].verified)


class EngineLoopback(unittest.TestCase):
    def test_sends_expected_packets(self):
        fw = make_fw(5008)                           # 5 kawalkow + INIT = 6 pakietow / przejscie
        ini = generate_ini_for_firmware(fw)
        got = []
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        rx.bind(("127.0.0.1", 23457))
        rx.settimeout(0.7)

        def rd():
            try:
                while True:
                    got.append(rx.recvfrom(4096)[0])
            except OSError:
                pass
        t = threading.Thread(target=rd)
        t.start()
        e = MutEngine(fw, ini, "127.0.0.1", dest_ip="127.0.0.1", port=23457, interval_ms=1, max_passes=2,
                      use_multicast=False, watchdog_sec=0)
        e.start()
        e.thread.join(10)
        t.join()
        rx.close()
        self.assertEqual(len(got), 12)
        ctrls = [struct.unpack_from("<I", p)[0] for p in got[:6]]
        self.assertEqual(ctrls, [0x80000400] + [0x20000400] * 4 + [0x40000400])
        self.assertEqual([struct.unpack_from("<I", p, 4)[0] for p in got[:6]], list(range(6)))
        self.assertEqual(e.stats.passes_completed, 2)


class Cli(unittest.TestCase):
    def test_dry_run_and_check_ini(self):
        from huawei_mut.cli import main
        fw = make_fw()
        self.assertEqual(main(["--gen-ini", fw]), 0)
        self.assertEqual(main(["--check-ini", fw]), 0)
        self.assertEqual(main(["--dry-run", "--pc-ip", "127.0.0.1", "--expert", fw]), 0)


if __name__ == "__main__":
    unittest.main()
