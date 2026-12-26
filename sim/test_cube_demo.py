"""Exercise cube submission and pacing without a USB device."""

import contextlib
import io
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import cube_demo
from vibe3d import GPU_80
from vibe3d import prepare_scene


class CubeLoopTests(unittest.TestCase):
    def test_preview_uses_textures_and_does_not_connect(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            texture = root / "red.png"
            Image.new("RGB", (64, 64), "red").save(texture)
            default = root / "default.png"
            custom = root / "custom.png"
            with patch("cube_demo.Client") as client:
                cube_demo.main(["--preview", str(default), "--seconds", "1"])
                cube_demo.main(
                    [
                        "--preview",
                        str(custom),
                        "--seconds",
                        "1",
                        "--texture",
                        str(texture),
                        "--texture",
                        str(texture),
                        "--texture",
                        str(texture),
                    ]
                )
                client.assert_not_called()
            with Image.open(default) as first, Image.open(custom) as second:
                self.assertEqual(first.size, (640, 480))
                self.assertIsNotNone(
                    ImageChops.difference(first, second).getbbox()
                )

    def test_preview_supports_106_preset_and_widescreen(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "preview.png"
            with patch("cube_demo.Client") as client:
                cube_demo.main(
                    [
                        "--preview",
                        str(output),
                        "--gpu-config",
                        "106",
                        "--aspect",
                        "16:9",
                        "--materials",
                        "mixed",
                        "--lighting",
                    ]
                )
                client.assert_not_called()
            with Image.open(output) as image:
                self.assertEqual(image.size, (854, 480))
                self.assertIsNotNone(image.getbbox())

    def run_demo(
        self, fps=60, pacing="auto", transport="stream", duration=0.6
    ):
        class Clock:
            now = 0.0

            def __init__(self):
                self.sleeps = []

            def read(self):
                return self.now

            def sleep(self, delay):
                self.sleeps.append(delay)
                # Model scheduler overshoot, including sleep(0) yielding.
                self.now += delay + 0.001

        clock = Clock()

        class Device:
            config = GPU_80
            capabilities = {"baud": 3_000_000}
            transport_name = transport

            def __init__(self):
                self.frames = []
                self.atlases = []

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def upload_atlas(self, indices, palette):
                self.atlases.append((len(indices), len(palette)))

            def status(self):
                return dict(measured_max=1200, protocol_errors=0)

            def present_prepared(self, scene):
                self.frames.append(scene)
                started = clock.now
                # One UART request followed by the next VBlank commit/ACK.
                clock.now = (
                    math.floor((clock.now + 0.0012) * 60) + 1
                ) / 60 + 0.0007
                self.last_profile = dict(
                    transport=transport,
                    submit_ms=(clock.now - started) * 1000,
                    pack_ms=scene.packing_ms,
                    tx_bytes=360,
                    rx_bytes=17,
                )
                return dict(generation=len(self.frames), cycles=None)

        device = Device()

        def prepare(triangles, **kwargs):
            result = prepare_scene(triangles, **kwargs)
            clock.now += 0.002
            return result

        output = io.StringIO()
        with (
            patch("cube_demo.Client", return_value=device) as client,
            patch("cube_demo.prepare_scene", side_effect=prepare),
            patch("cube_demo.time.monotonic", clock.read),
            patch("cube_demo.time.perf_counter", clock.read),
            patch("cube_demo.time.sleep", clock.sleep),
            contextlib.redirect_stdout(output),
        ):
            cube_demo.main(
                [
                    "--port",
                    "test",
                    "--duration",
                    str(duration),
                    "--fps",
                    str(fps),
                    "--pacing",
                    pacing,
                    "--transport",
                    transport,
                    "--profile",
                ]
            )
        client.assert_called_once_with("test", 3_000_000, transport=transport)
        self.assertEqual(device.atlases, [(20480, 512)])
        self.assertTrue(
            all(2 <= len(scene.records) <= 6 for scene in device.frames)
        )
        return clock, device, output.getvalue()

    def test_ack_pacing_avoids_scheduler_drift(self):
        auto_clock, auto, output = self.run_demo()
        host_clock, host, _ = self.run_demo(pacing="host")
        self.assertEqual(auto_clock.sleeps, [])
        self.assertEqual(len(auto.frames), 36)
        self.assertGreater(len(auto.frames), len(host.frames))
        self.assertEqual(len(host_clock.sleeps), len(host.frames))
        self.assertIn("Pacing: VBlank ACK", output)
        self.assertIn("Timing averages (ms): prepare 2.00", output)
        self.assertIn("transport stream", output)
        self.assertIn("Protocol errors during run: 0", output)
        # Animation samples elapsed time instead of advancing by frame count.
        self.assertNotEqual(auto.frames[0].records, auto.frames[-1].records)

    def test_lower_rates_keep_host_pacing(self):
        for fps, transport in ((30, "stream"),):
            with self.subTest(fps=fps, transport=transport):
                clock, device, output = self.run_demo(
                    fps=fps, transport=transport
                )
                self.assertEqual(len(clock.sleeps), len(device.frames))
                self.assertIn("Pacing: host timer", output)
                if fps == 30:
                    self.assertLessEqual(len(device.frames), 18)
                    self.assertTrue(all(delay > 0 for delay in clock.sleeps))

    def test_periodic_report_handles_unavailable_prediction(self):
        _, _, output = self.run_demo(duration=2.1)
        self.assertIn("measured peak 1200/2000 clocks (since reset)", output)
        self.assertNotIn("estimated None", output)
        self.assertGreaterEqual(output.count("Timing averages (ms)"), 2)

    def test_bad_arguments_are_rejected_before_connection(self):
        for args in (
            ["--fps", "nan"],
            ["--fps", "0"],
            ["--duration", "-1"],
            ["--duration", "inf"],
            ["--baud", "0"],
        ):
            with (
                self.subTest(args=args),
                patch("cube_demo.Client") as client,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as error,
            ):
                cube_demo.main(args)
            self.assertEqual(error.exception.code, 2)
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
