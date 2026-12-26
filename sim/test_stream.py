#!/usr/bin/env python3
"""Lossless frame protocol, recovery, and process preparation regression tests."""

from pathlib import Path
import concurrent.futures
import contextlib
import csv
import dataclasses
import io
import multiprocessing
import random
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from frame_codec import *
from vibe3d import GPU_80
from vibe3d import *
from slug_demo import (
    Slug,
    prepare_frame,
    _init_prepare_worker,
    _prepare_process_frame,
)
from slug_demo import PreparedFrame, main as slug_main


class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slug = Slug()

    def test_patch_masks_runs_and_truncation(self):
        rng = random.Random(938)
        for size in (96, 480):
            for density in (0, 0.05, 0.5, 1):
                for _ in range(10):
                    base = rng.randbytes(size)
                    target = bytes(
                        b ^ rng.randrange(256) if rng.random() < density else b
                        for b in base
                    )
                    patch = patch_words(target, base)
                    result, end = unpatch_words(patch, 0, base)
                    self.assertEqual((result, end), (target, len(patch)))
                    with self.assertRaises(ValueError):
                        unpatch_words(patch[:-1], 0, base)
            for bad in (b"\0\0", b"\0\x09", b"\0\xff"):
                with self.assertRaises(ValueError):
                    unpatch_words(bad, 0, bytes(size))

    def test_patch_all_lane_masks_wire_compatibility(self):
        for mask in range(256):
            target = bytes(17 + i if mask & (1 << i) else 0 for i in range(8))
            expected = (
                bytes([mask]) + bytes(v for v in target if v)
                if mask
                else b"\0\1"
            )
            self.assertEqual(patch_words(target, bytes(8)), expected)
        self.assertEqual(
            patch_words(bytes(480), bytes(480)), b"\0\10" * 7 + b"\0\4"
        )

    def test_cobs_wire_compatibility_at_full_blocks(self):
        for n in (0, 1, 253, 254, 255, 508, 509, 8192):
            blocks, tail = divmod(n, 254)
            self.assertEqual(
                cobs_encode(b"\x11" * n),
                (b"\xff" + b"\x11" * 254) * blocks
                + bytes([tail + 1])
                + b"\x11" * tail,
            )
            self.assertEqual(cobs_encode(bytes(n)), b"\1" * (n + 1))
        self.assertEqual(
            cobs_encode(b"\x11" * 254 + b"\0"),
            b"\xff" + b"\x11" * 254 + b"\1\1",
        )
        self.assertEqual(cobs_encode(b"\x11\0\x22"), b"\2\x11\2\x22")

    def test_lossless_orbit_and_reordered_sources(self):
        base = None
        for i in range(36):
            scene = prepare_frame(self.slug, i / 60, 44, 0.65).scene
            if i % 2:
                scene = dataclasses.replace(
                    scene,
                    records=scene.records[::-1],
                    cache_keys=scene.cache_keys[::-1],
                )
            transfer = prepare_transfer(scene, base, 65520 + i & 65535)
            got = decode_transfer(
                transfer_payload(transfer), base, 65520 + i & 65535
            )
            self.assertEqual(
                got,
                (
                    scene.records,
                    bins_image(scene),
                    scene.background,
                    (65521 + i) & 65535,
                ),
            )
            base = scene
        self.assertLess(len(transfer_payload(transfer)), 4000)

    def test_sources_and_generations(self):
        a = prepare_frame(self.slug, 0, 44, 0.65).scene
        b = prepare_frame(self.slug, 0.1, 44, 0.65).scene
        p = transfer_payload(prepare_transfer(b, a, 7))
        self.assertEqual(decode_transfer(p, a, 7)[0], b.records)
        for generation in (6, 8):
            with self.assertRaises(ValueError):
                decode_transfer(p, a, generation)
        for bad in (
            p[:8] + b"\x7f" + p[9:],
            p + b"\0",
            p[:-1],
            p[:6] + b"\0\0" + p[8:],
        ):
            with self.assertRaises(ValueError):
                decode_transfer(bad, a, 7)
        empty = prepare_scene([])
        self.assertEqual(
            decode_transfer(
                transfer_payload(prepare_transfer(empty, None, 65535)),
                None,
                65535,
            ),
            ((), bytes(480), 0, 0),
        )

    def test_bin_packets_use_offsets_and_require_complete_coverage(self):
        scene = prepare_frame(self.slug, 0, 44, 0.65).scene
        self.assertEqual(
            bins_image(dataclasses.replace(scene, bins=scene.bins[::-1])),
            bins_image(scene),
        )
        for packets in (
            scene.bins[:1],
            scene.bins + (scene.bins[0],),
            (b"\0\x01\0",),
            (),
        ):
            with self.assertRaises(ValueError):
                bins_image(dataclasses.replace(scene, bins=packets))

    def test_long_packet_only_for_frame(self):
        p = bytes(range(256)) * (MAX_FRAME_PAYLOAD // 256)
        self.assertEqual(
            decode_packet(encode_packet(FRAME_STREAM, 65535, p)),
            (FRAME_STREAM, 65535, p),
        )
        for op in (DRAW_PREPARED, FRAME_STREAM | 128):
            with self.assertRaises(ValueError):
                encode_packet(op, 1, p)
        with self.assertRaises(ValueError):
            encode_packet(FRAME_STREAM, 1, p + b"0")

    def client(self):
        c = Client.__new__(Client)
        c.transport = "auto"
        c._features = 255
        c._stream_scene = None
        c._stream_generation = 8
        c.capabilities = {"baud": BAUD}
        return c

    def test_negotiate_commit_and_recover(self):
        c = self.client()
        s = prepare_frame(self.slug, 0, 44, 0.65).scene
        c.command = Mock(
            return_value=b"\0" + struct.pack("<HHH", 9, 1400, 300)
        )
        self.assertEqual(c.present_prepared(s)["generation"], 9)
        self.assertIs(c._stream_scene, s)
        self.assertEqual(c.command.call_args.args[0], FRAME_STREAM)
        c.command = Mock(
            side_effect=[
                DeviceError(7, b"\7" + struct.pack("<H", 40)),
                b"\0" + struct.pack("<HHH", 41, 1400, 300),
            ]
        )
        c.present_prepared(s)
        self.assertEqual(c._stream_generation, 41)
        self.assertEqual(c.command.call_args.args[1][0], 1)
        c.command = Mock(side_effect=TimeoutError())
        with self.assertRaises(TimeoutError):
            c.present_prepared(s)
        self.assertIsNone(c._stream_scene)
        self.assertIsNone(c._stream_generation)
        c._features = 127
        with self.assertRaises(RuntimeError):
            _ = c.transport_name

    def test_commits_without_predicting_new_scene_cost(self):
        scene = prepare_scene([])
        for transport in ("stream",):
            c = self.client()
            c.transport = transport
            c._features = 1023
            reply = b"\0" + struct.pack("<HHH", 9, 65535, 65535)
            c.command = Mock(return_value=reply)
            result = c.present_prepared(scene)
            self.assertEqual(
                result, dict(generation=9, cycles=None, busiest_line=None)
            )
        c.command = Mock(
            return_value=b"\0"
            + struct.pack("<HBBHHHBH", 9, 1, 44, 65535, 65535, 1974, 2, 0)
        )
        status = c.status()
        self.assertIsNone(status["predicted_max"])
        self.assertIsNone(status["busiest_line"])
        self.assertEqual(status["measured_max"], 1974)
        self.assertTrue(status["scanline_clipped"])
        self.assertFalse(status["deadline_error"])

    def test_crc_and_lost_ack_retry_identical_packet(self):
        c = self.client()
        c.sequence = 6
        c.timeout = 0.001
        c.retries = 3
        response = encode_packet(
            FRAME_STREAM | 128, 6, b"\x08" + struct.pack("<H", 8)
        )
        success = encode_packet(
            FRAME_STREAM | 128, 6, b"\0" + struct.pack("<HHH", 9, 100, 2)
        )

        class Port:
            port = "test"
            in_waiting = 0

            def __init__(self):
                self.writes = []
                self.data = bytearray()

            def write(self, p):
                self.writes.append(p)
                if len(self.writes) == 2:
                    self.data.extend(response)
                if len(self.writes) == 3:
                    self.data.extend(success)

            def read(self, n):
                data = bytes(self.data[:n])
                del self.data[:n]
                return data

        c.serial = Port()
        self.assertEqual(
            c.command(FRAME_STREAM, b"x"),
            b"\0" + struct.pack("<HHH", 9, 100, 2),
        )
        self.assertEqual(len(set(c.serial.writes)), 1)
        self.assertEqual(c._command_profile["retries"], 2)

    def test_spawn_worker_equals_local(self):
        local = prepare_frame(self.slug, 0.25, 44, 0.65, None, 3)
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_init_prepare_worker,
            initargs=(self.slug,),
        ) as worker:
            remote = worker.submit(
                _prepare_process_frame, 0.25, 44, 0.65, None, 3
            ).result(timeout=15)
        self.assertEqual(remote.scene.records, local.scene.records)
        self.assertEqual(remote.transfer.body, local.transfer.body)
        self.assertEqual(remote.eye_palette, local.eye_palette)
        self.assertGreater(remote.cpu_ms, 0)

    def test_ack_pacing_and_csv_in_demo_loop(self):
        class Clock:
            now = 0.0

            def __init__(self):
                self.sleeps = []

            def read(self):
                return self.now

            def sleep(self, delay):
                self.sleeps.append(delay)
                self.now += delay + 0.0001

        def run(fps, pacing, cycles=1000, duration=0.08):
            clock = Clock()
            scene = prepare_scene([])

            class Device:
                config = GPU_80
                capabilities = {"baud": BAUD}
                transport_name = "stream"

                def __init__(self, *args, **kwargs):
                    self.generation = 0

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    pass

                def get_features(self):
                    return 255

                def upload_atlas(self, *args):
                    pass

                def status(self):
                    return {"protocol_errors": 0, "measured_max": 1974}

                def stream_context(self):
                    return None, self.generation

                def present_prepared(self, *args):
                    started = clock.now
                    clock.now = (int(clock.now * 60) + 1) / 60 + 0.0007
                    self.generation += 1
                    self.last_profile = dict(
                        transport="stream",
                        submit_ms=(clock.now - started) * 1000,
                        submit_cpu_ms=0.1,
                        tx_bytes=100,
                        rx_bytes=17,
                        retries=0,
                    )
                    return dict(generation=self.generation, cycles=cycles)

            def prepare(*args):
                clock.now += 0.002
                return PreparedFrame(
                    scene, 2.0, args[1], cpu_ms=2.0, geometry_ms=2.0
                )

            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "timings.csv"
                output = io.StringIO()
                with (
                    patch("slug_demo.Client", Device),
                    patch("slug_demo.prepare_frame", side_effect=prepare),
                    patch("slug_demo.ProcessPoolExecutor"),
                    patch("slug_demo.time.monotonic", clock.read),
                    patch("slug_demo.time.perf_counter", clock.read),
                    patch("slug_demo.time.sleep", clock.sleep),
                    contextlib.redirect_stdout(output),
                ):
                    slug_main(
                        [
                            "--port",
                            "test",
                            "--duration",
                            str(duration),
                            "--fps",
                            str(fps),
                            "--pacing",
                            pacing,
                            "--no-prefetch",
                            "--profile-csv",
                            str(path),
                        ]
                    )
                with path.open() as f:
                    rows = list(csv.DictReader(f))
            return clock.sleeps, rows, output.getvalue()

        sleeps, rows, output = run(60, "auto")
        self.assertEqual(sleeps, [])
        self.assertEqual(len(rows), 5)
        self.assertTrue(
            all(
                float(r["pacing_ms"]) == 0 and float(r["prepare_cpu_ms"]) == 2
                for r in rows
            )
        )
        sleeps, rows, output = run(60, "host")
        self.assertEqual(len(sleeps), len(rows))
        self.assertTrue(
            all(float(r["pacing_overshoot_ms"]) > 0.09 for r in rows)
        )
        sleeps, rows, output = run(30, "auto")
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(delay > 0 for delay in sleeps))
        sleeps, rows, output = run(60, "auto", cycles=None, duration=2.1)
        self.assertIn("measured peak 1974/2000 clocks (since reset)", output)
        self.assertNotIn("estimated None", output)
        self.assertTrue(all(row["cycles"] == "" for row in rows))


if __name__ == "__main__":
    unittest.main()
