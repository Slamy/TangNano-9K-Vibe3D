#!/usr/bin/env python3
"""Exercise the interactive Verilator PNG capture end to end."""

import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from homogeneous_reference import render_tunnel
from tunnel_demo import Tunnel, prepare_frame
from vibe3d import pack_triangles


class VerilatorCaptureTests(unittest.TestCase):
    def test_one_capture_per_scene_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [
                sys.executable,
                str(ROOT / "tools/tunnel_demo.py"),
                "--solid",
                "--no-fog",
                "--verilator",
                "--rtl-capture",
                "scene",
                "--frames",
                tmp,
                "--fps",
                "2",
                "--duration",
                "1",
            ]
            result = subprocess.run(
                cmd, cwd=ROOT, text=True, capture_output=True, timeout=120
            )
            self.assertEqual(
                result.returncode, 0, result.stdout + result.stderr
            )
            self.assertEqual(
                [p.name for p in sorted(Path(tmp).glob("frame_*.png"))],
                ["frame_000000.png", "frame_000001.png"],
            )

    def test_numbered_scanout_and_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [
                sys.executable,
                str(ROOT / "tools/tunnel_demo.py"),
                "--solid",
                "--no-fog",
                "--no-gouraud",
                "--homogeneous",
                "--background",
                "red",
                "--verilator",
                "--frames",
                tmp,
                "--fps",
                "2",
                "--duration",
                "1",
            ]
            result = subprocess.run(
                cmd, cwd=ROOT, text=True, capture_output=True, timeout=120
            )
            self.assertEqual(
                result.returncode, 0, result.stdout + result.stderr
            )
            lines = [
                line
                for line in result.stdout.splitlines()
                if line.startswith("Wrote ")
            ]
            self.assertGreaterEqual(len(lines), 2)
            self.assertTrue(
                all(
                    "deadline_error=0, scanline_clipped=0" in line
                    for line in lines
                )
            )
            paths = sorted(Path(tmp).glob("frame_*.png"))
            self.assertEqual(
                [p.name for p in paths],
                [f"frame_{i:06d}.png" for i in range(len(lines))],
            )
            model = Tunnel(
                solid=True,
                fog=False,
                gouraud=False,
                homogeneous=True,
                background=0xF800,
            )
            generations = []
            for line, path in zip(lines, paths):
                generation = int(re.search(r"generation=(\d+)", line).group(1))
                generations.append(generation)
                self.assertIn(generation, (1, 2))
                seconds = (generation - 1) / 2
                triangles = model.triangles(seconds)
                scene = prepare_frame(model, seconds).scene
                pixels = render_tunnel(
                    scene, triangles, pack_triangles(triangles), None
                ).astype(np.uint32)
                r = (pixels >> 11) & 31
                g = (pixels >> 5) & 63
                b = pixels & 31
                expected = np.stack(
                    (
                        (r << 3) | (r >> 2),
                        (g << 2) | (g >> 4),
                        (b << 3) | (b >> 2),
                    ),
                    axis=-1,
                ).astype(np.uint8)
                with Image.open(path) as image:
                    self.assertEqual(image.size, (640, 480))
                    np.testing.assert_array_equal(
                        np.asarray(image.convert("RGB")), expected
                    )
            self.assertEqual(set(generations), {1, 2})
            before = paths[0].read_bytes()
            repeated = subprocess.run(
                cmd, cwd=ROOT, text=True, capture_output=True, timeout=30
            )
            self.assertNotEqual(repeated.returncode, 0)
            self.assertIn("refusing to overwrite", repeated.stderr)
            self.assertEqual(paths[0].read_bytes(), before)

    @unittest.skipUnless(os.name == "posix", "SIGINT test needs POSIX")
    def test_interrupt_stops_continuous_capture(self):
        import select
        import time

        with tempfile.TemporaryDirectory() as tmp:
            cmd = [
                sys.executable,
                str(ROOT / "tools/tunnel_demo.py"),
                "--solid",
                "--no-fog",
                "--verilator",
                "--frames",
                tmp,
                "--fps",
                "2",
            ]
            proc = subprocess.Popen(
                cmd,
                cwd=ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                bufsize=1,
            )
            try:
                deadline = time.monotonic() + 60
                while True:
                    if proc.poll() is not None:
                        self.fail(
                            f"capture exited early: {proc.stderr.read()}"
                        )
                    if time.monotonic() > deadline:
                        self.fail("capture did not write its first frame")
                    ready, _, _ = select.select([proc.stdout], [], [], 0.1)
                    if ready and proc.stdout.readline().startswith("Wrote "):
                        break
                proc.send_signal(signal.SIGINT)
                stdout, stderr = proc.communicate(timeout=15)
                self.assertEqual(proc.returncode, 0, stdout + stderr)
                self.assertTrue((Path(tmp) / "frame_000000.png").exists())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    unittest.main()
