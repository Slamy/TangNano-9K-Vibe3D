#!/usr/bin/env python3
"""Check that startup diagnostics distinguish settling, baud setup and reopen."""

from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from probe_startup import probe, exchange
from vibe3d import (
    BAUD,
    RENDER_WIDTH,
    HELLO,
    GET_STATUS,
    encode_packet,
    decode_packet,
)


class Port:
    def __init__(self, mode):
        self.mode = mode
        self.ready = mode == "first"
        self.now = 0.0
        self.data = bytearray()
        self.events = []
        self._baudrate = BAUD
        self._stopbits = 1

    @property
    def baudrate(self):
        return self._baudrate

    @baudrate.setter
    def baudrate(self, value):
        self.events.append(("baud", value))
        self._baudrate = value
        if self.mode == "baud" and value == BAUD:
            self.ready = True

    @property
    def in_waiting(self):
        return len(self.data)

    @property
    def stopbits(self):
        return self._stopbits

    @stopbits.setter
    def stopbits(self, value):
        self.events.append(("stopbits", value))
        self._stopbits = value
        if self.mode == "format" and value == 1:
            self.ready = True

    def reset_input_buffer(self):
        self.data.clear()

    def reset_output_buffer(self):
        self.events.append(("purge-tx",))
        if self.mode == "purge":
            self.ready = True

    def close(self):
        self.events.append(("close",))

    def open(self):
        self.events.append(("open",))
        if self.mode == "reopen":
            self.ready = True

    def sleep(self, delay):
        self.now += delay
        if self.mode == "settle":
            self.ready = True

    def clock(self):
        return self.now

    def write(self, packet):
        if packet == b"\0":
            return 1
        opcode, sequence, body = decode_packet(packet[1:])
        self.events.append(("request", opcode, sequence, self.baudrate))
        if self.ready:
            body = (
                bytes((0, 1, 64, 1))
                + struct.pack("<HHIHH", RENDER_WIDTH, 480, BAUD, 1960, 2000)
                if opcode == HELLO
                else b"\0" + struct.pack("<HBBHHHBH", 0, 0, 0, 0, 0, 0, 0, 7)
            )
            self.data.extend(encode_packet(opcode | 128, sequence, body))
        return len(packet)

    def read(self, count):
        self.now += 0.05
        data = bytes(self.data[:count])
        del self.data[:count]
        return data


class StartupProbeTests(unittest.TestCase):
    def test_isolates_first_open_settling_baud_and_reopen(self):
        stages = {
            "first": "first open, attempt 1",
            "settle": "same open, after settling",
            "baud": "same open, after baud reconfiguration",
            "format": "same open, after data-format reconfiguration",
            "purge": "same open, after transmit-queue purge",
            "reopen": "after close/reopen",
            "offline": None,
        }
        for mode, stage in stages.items():
            with self.subTest(mode=mode):
                port = Port(mode)
                result = probe(
                    port,
                    0.1,
                    sleep=port.sleep,
                    clock=port.clock,
                    report=lambda _: None,
                )
                self.assertEqual(result["first_success"], stage)
                self.assertEqual(
                    port.events.count(("open",)),
                    int(mode in ("reopen", "offline")),
                )
                self.assertTrue(
                    all(e[3] == BAUD for e in port.events if e[0] == "request")
                )
                if mode != "first":
                    initial = [e for e in port.events if e[0] == "request"][:3]
                    self.assertTrue(all(e[1:3] == (HELLO, 0) for e in initial))
                if stage:
                    self.assertEqual(result["status"]["protocol_errors"], 7)

    def test_reports_raw_invalid_and_unrelated_packets(self):
        port = Port("offline")
        unrelated = encode_packet(HELLO | 128, 99, b"\0")
        port.data.extend(b"\x02\xff\0" + unrelated)
        body, row = exchange(port, HELLO, 0, 0.1, port.clock)
        self.assertIsNone(body)
        self.assertEqual(row["invalid_packets"], 1)
        self.assertEqual(
            row["other_packets"], [dict(opcode=HELLO | 128, sequence=99)]
        )
        self.assertTrue(row["rx_hex"].startswith("02ff00"))


if __name__ == "__main__":
    unittest.main()
