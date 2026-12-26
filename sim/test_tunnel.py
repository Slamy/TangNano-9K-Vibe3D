"""Tunnel geometry, clipping, stream baselines and spawned live preparation."""

from concurrent.futures import ProcessPoolExecutor
import contextlib
import io
import math
import multiprocessing
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from atlas import decode
from frame_codec import bins_image, decode_transfer, transfer_payload
from tunnel_demo import (
    Tunnel,
    SPACING,
    SPEED,
    NEAR,
    SOLID_GREY,
    parse_background,
    prepare_frame,
    init_worker,
    worker_frame,
    main,
)
from vibe3d import GPU_80
from vibe3d import (
    RENDER_WIDTH,
    Vertex,
    Triangle,
    Client,
    FEATURE_GOURAUD,
    FEATURE_HOMOGENEOUS,
    pack_triangles,
    prepare_scene,
    guard_band_order,
)
from demo_timing import usb_latency_timer


class TunnelTests(unittest.TestCase):
    def test_rotation_rolls_camera_around_flight_direction(self):
        _, baseline = Tunnel().triangles(1, return_faces=True)
        _, rotated = Tunnel(rotation_speed=90).triangles(1, return_faces=True)
        key = next(iter(baseline.keys() & rotated.keys()))
        for before, after in zip(baseline[key], rotated[key]):
            self.assertAlmostEqual(after[0], before[1], places=9)
            self.assertAlmostEqual(after[1], -before[0], places=9)
            self.assertAlmostEqual(after[2], before[2], places=9)
        self.assertEqual(
            Tunnel().triangles(1), Tunnel(rotation_speed=0).triangles(1)
        )

    def test_rotation_option_reaches_preview(self):
        for arguments, expected in (
            (["--rotate"], 30),
            (["--rotate", "-45"], -45),
            (["--rotation-speed", "15"], 15),
        ):
            with (
                self.subTest(arguments=arguments),
                patch.object(Tunnel, "preview", autospec=True) as preview,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                main([*arguments, "--preview", "unused.png"])
                self.assertEqual(
                    preview.call_args.args[0].rotation_speed, expected
                )

    def test_usb_timer_diagnostic_resolves_alias_without_changing_setting(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            timer = root / "sysfs/ttyUSB7/latency_timer"
            timer.parent.mkdir(parents=True)
            timer.write_text("16\n")
            device = root / "ttyUSB7"
            device.touch()
            alias = root / "serial-alias"
            alias.symlink_to(device)
            self.assertEqual(usb_latency_timer(alias, root / "sysfs"), 16)
            self.assertEqual(timer.read_text(), "16\n")
            timer.write_text("not a timer")
            self.assertIsNone(usb_latency_timer(alias, root / "sysfs"))
            self.assertIsNone(usb_latency_timer(None, root / "sysfs"))
            self.assertIsNone(
                usb_latency_timer(root / "missing", root / "sysfs")
            )

    def test_animation_clipping_and_stream_roundtrips(self):
        model = Tunnel()
        base = None
        seen = []
        sizes = []
        for i in range(720):
            triangles = model.triangles(i / 60)
            self.assertLessEqual(len(triangles), 64)
            self.assertGreater(len(triangles), 0)
            keys = [t.cache_key for t in triangles]
            self.assertEqual(len(keys), len(set(keys)))
            for triangle in triangles:
                self.assertTrue(triangle.gouraud)
                self.assertEqual(triangle.wrap, (0, 0, 128, 128))
                a, b, c = triangle.vertices
                self.assertGreater(
                    (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y), 0
                )
                if triangle.guard_band:
                    self.assertEqual(
                        guard_band_order(triangle.vertices), triangle.vertices
                    )
                for v in triangle.vertices:
                    if not triangle.guard_band:
                        self.assertTrue(
                            0 <= v.x <= RENDER_WIDTH and 0 <= v.y <= 480
                        )
                    self.assertTrue(
                        0 < v.inv_z <= 1 / NEAR + 1e-8 and 0 <= v.light <= 1
                    )
            frame = prepare_frame(model, i / 60, base, i)
            self.assertTrue(len(frame.scene.records) <= 64)
            self.assertLessEqual(frame.visible_primitives, len(triangles))
            self.assertEqual(frame.transfer.keyframe, i == 0)
            payload = transfer_payload(frame.transfer)
            self.assertEqual(
                decode_transfer(payload, base, i),
                (frame.scene.records, bins_image(frame.scene), 0, i + 1),
            )
            # Padding descriptors must never become bin candidates.
            masks = bins_image(frame.scene)
            stride = 10 if len(frame.scene.records) > 64 else 8
            for band in range(60):
                mask = int.from_bytes(
                    masks[band * stride : band * stride + stride], "little"
                )
                self.assertEqual(mask >> frame.visible_primitives, 0)
            seen.append(len(triangles))
            sizes.append(len(payload))
            base = frame.scene
        self.assertNotEqual(seen[0], min(seen))
        self.assertLess(max(sizes[1:]), 6000)

    def test_world_geometry_and_distant_camera_positions(self):
        model = Tunnel()
        rng = random.Random(901)
        self.assertEqual(model.ring(4), model.ring(4))
        self.assertNotEqual(model.ring(4), model.ring(5))
        for seconds in [-100.0, -0.0001, 0.0, 1800.0] + [
            rng.uniform(-100, 1800) for _ in range(240)
        ]:
            self.assertLessEqual(
                len(prepare_frame(model, seconds).scene.records), 64
            )
            dense = prepare_frame(Tunnel(segments=4), seconds)
            self.assertTrue(65 <= len(dense.scene.records) <= 80)

    def test_ring_recycling_has_no_visible_pop(self):
        import numpy as np
        import serial_fixtures as reference

        model = Tunnel()
        reference.ATLAS = decode(*model.atlas())
        t = model.spacing / SPEED
        scene_a = prepare_frame(model, t - 0.00001).scene
        a = reference.raster(
            pack_triangles(model.triangles(t - 0.00001)),
            fog_table=scene_a.fog_table,
            fog_shift=scene_a.fog_shift,
        )
        scene_b = prepare_frame(model, t + 0.00001).scene
        b = reference.raster(
            pack_triangles(model.triangles(t + 0.00001)),
            fog_table=scene_b.fog_table,
            fog_shift=scene_b.fog_shift,
        )
        self.assertLess(np.mean(a != b), 0.01)
        self.assertGreater(np.mean(a != 0), 0.65)
        indices, palette = model.atlas()
        self.assertEqual((len(indices), len(palette)), (20480, 512))
        self.assertGreater(
            len(set(palette[i : i + 2] for i in range(0, 512, 2))), 32
        )

    def test_homogeneous_requires_negotiated_stream_and_falls_back(self):
        enabled = prepare_frame(
            Tunnel(segments=4, fog=False, homogeneous=True), 0, generation=0
        )
        ordinary = prepare_frame(
            Tunnel(segments=4, fog=False, homogeneous=False), 0, generation=0
        )
        self.assertTrue(enabled.scene.features & FEATURE_HOMOGENEOUS)
        self.assertFalse(ordinary.scene.features & FEATURE_HOMOGENEOUS)
        self.assertLess(
            enabled.visible_primitives, ordinary.visible_primitives
        )
        self.assertTrue(transfer_payload(enabled.transfer)[0] & 4)
        self.assertFalse(transfer_payload(ordinary.transfer)[0] & 4)
        self.assertEqual(
            decode_transfer(transfer_payload(enabled.transfer), None, 0)[0],
            enabled.scene.records,
        )
        client = Client.__new__(Client)
        client.primitive_limit = 80
        client._features = 32767
        client.transport = "stream"
        with self.assertRaisesRegex(RuntimeError, "updated FPGA bitstream"):
            client.present_prepared(enabled.scene)

    def test_guard_band_is_opt_in_and_rejects_unsafe_ranges(self):
        vertices = (
            Vertex(-50, 120, 0.2),
            Vertex(300, 30, 0.2),
            Vertex(180, 430, 0.2),
        )
        ordered = guard_band_order(vertices)
        self.assertIsNotNone(ordered)
        self.assertNotEqual(ordered[0], vertices[0])
        with self.assertRaises(ValueError):
            pack_triangles([Triangle(ordered, texture=None)])
        scene = prepare_scene(
            [Triangle(ordered, texture=None, guard_band=True)]
        )
        self.assertEqual(len(scene.records), 1)
        outside = (
            Vertex(-1000, 120, 0.2),
            Vertex(300, 30, 0.2),
            Vertex(180, 430, 0.2),
        )
        self.assertIsNone(guard_band_order(outside))
        with self.assertRaises(ValueError):
            pack_triangles([Triangle(outside, texture=None, guard_band=True)])

    def test_no_fog_preserves_geometry_and_disables_stream_table(self):
        fogged, clear = Tunnel(), Tunnel(fog=False)
        self.assertIsNotNone(fogged.fog)
        self.assertIsNone(clear.fog)
        a, b = (
            prepare_frame(fogged, 1.25, generation=0),
            prepare_frame(clear, 1.25, generation=0),
        )
        self.assertEqual(a.scene.records, b.scene.records)
        self.assertIsNotNone(a.scene.fog_table)
        self.assertIsNone(b.scene.fog_table)
        self.assertEqual(transfer_payload(a.transfer)[0] & 2, 2)
        self.assertEqual(transfer_payload(b.transfer)[0] & 2, 0)
        self.assertEqual(
            decode_transfer(transfer_payload(b.transfer), None, 0)[0],
            b.scene.records,
        )

    def test_no_fog_option_reaches_preview(self):
        with (
            patch.object(Tunnel, "preview", autospec=True) as preview,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main(["--no-fog", "--no-guard-band", "--preview", "unused.png"])
        self.assertIsNone(preview.call_args.args[0].fog)
        self.assertFalse(preview.call_args.args[0].guard_band)

    def test_solid_material_keeps_gouraud_and_geometry(self):
        textured = Tunnel().triangles(0.5)
        solid = Tunnel(solid=True).triangles(0.5)
        self.assertEqual(len(textured), len(solid))
        for a, b in zip(textured, solid):
            self.assertEqual(a.vertices, b.vertices)
            self.assertTrue(a.gouraud and b.gouraud)
            self.assertEqual(
                (b.texture, b.color, b.wrap), (None, SOLID_GREY, None)
            )
        scene = prepare_frame(Tunnel(solid=True, homogeneous=True), 0).scene
        self.assertTrue(scene.features & FEATURE_HOMOGENEOUS)
        self.assertTrue(
            any(key[0] == "homogeneous" for key in scene.cache_keys)
        )

    def test_solid_option_reaches_preview(self):
        with (
            patch.object(Tunnel, "preview", autospec=True) as preview,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main(["--solid", "--homogeneous", "--preview", "unused.png"])
        self.assertTrue(preview.call_args.args[0].solid)
        self.assertTrue(preview.call_args.args[0].homogeneous)

    def test_flat_lighting_with_both_materials_and_homogeneous_edges(self):
        for solid in (False, True):
            model = Tunnel(solid=solid, gouraud=False, homogeneous=True)
            triangles = model.triangles(0.5)
            smooth = Tunnel(solid=solid).triangles(0.5)
            self.assertEqual(
                [t.vertices for t in triangles], [t.vertices for t in smooth]
            )
            self.assertTrue(
                all(not t.gouraud and 0 <= t.light <= 1 for t in triangles)
            )
            self.assertGreater(len({round(t.light, 3) for t in triangles}), 1)
            scene = prepare_frame(model, 0).scene
            self.assertFalse(scene.features & FEATURE_GOURAUD)
            self.assertTrue(scene.features & FEATURE_HOMOGENEOUS)
            self.assertTrue(
                any(key[0] == "homogeneous" for key in scene.cache_keys)
            )

    def test_no_gouraud_option_reaches_preview(self):
        with (
            patch.object(Tunnel, "preview", autospec=True) as preview,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main(
                [
                    "--solid",
                    "--homogeneous",
                    "--no-gouraud",
                    "--preview",
                    "unused.png",
                ]
            )
        self.assertFalse(preview.call_args.args[0].gouraud)

    def test_background_colour_is_preserved_in_scene_and_stream(self):
        import argparse
        import numpy as np
        from homogeneous_reference import render_tunnel

        pink = parse_background("pink")
        self.assertEqual(pink, parse_background("#ffc0cb"))
        self.assertEqual(parse_background("#ff00ff"), 0xF81F)
        with self.assertRaises(argparse.ArgumentTypeError):
            parse_background("not-a-colour")
        with self.assertRaises(ValueError):
            Tunnel(background=65536)
        for homogeneous in (False, True):
            frame = prepare_frame(
                Tunnel(background=pink, homogeneous=homogeneous),
                0,
                generation=0,
            )
            self.assertEqual(frame.scene.background, pink)
            self.assertEqual(
                decode_transfer(transfer_payload(frame.transfer), None, 0)[2],
                pink,
            )
        empty = prepare_scene([], background=pink)
        self.assertTrue(np.all(render_tunnel(empty, [], [], None) == pink))
        model = Tunnel(background=pink)
        model.background = 0xF800
        self.assertEqual(prepare_frame(model, 0).scene.fog_color, 0xF800)

    def test_background_option_reaches_preview(self):
        with (
            patch.object(Tunnel, "preview", autospec=True) as preview,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main(
                [
                    "--background",
                    "pink",
                    "--fog-color",
                    "blue",
                    "--homogeneous",
                    "--preview",
                    "unused.png",
                ]
            )
        self.assertEqual(
            preview.call_args.args[0].background, parse_background("pink")
        )
        self.assertEqual(
            preview.call_args.args[0].fog_color, parse_background("blue")
        )

    def test_numbered_preview_frames_and_interrupt(self):
        class FakeImage:
            def save(self, output, format):
                if format != "PNG":
                    raise AssertionError(format)
                output.write(b"frame")

        model = Tunnel()
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with patch.object(
                model, "image", side_effect=lambda seconds: FakeImage()
            ) as render:
                self.assertEqual(
                    model.preview_frames(tmp, seconds=2, fps=10, duration=0.2),
                    2,
                )
                self.assertEqual(
                    [c.args[0] for c in render.call_args_list], [2, 2.1]
                )
            self.assertEqual(
                (Path(tmp) / "frame_000000.png").read_bytes(), b"frame"
            )
            self.assertEqual(
                (Path(tmp) / "frame_000001.png").read_bytes(), b"frame"
            )
            with (
                patch.object(model, "image") as render,
                self.assertRaises(FileExistsError),
            ):
                model.preview_frames(tmp, fps=10, duration=0.1)
            render.assert_not_called()
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with patch.object(
                model, "image", side_effect=[FakeImage(), KeyboardInterrupt()]
            ):
                self.assertEqual(model.preview_frames(tmp, fps=10), 1)
            self.assertEqual(
                sorted(p.name for p in Path(tmp).iterdir()),
                ["frame_000000.png"],
            )

    def test_frames_option_reaches_preview(self):
        with (
            patch.object(Tunnel, "preview_frames", autospec=True) as preview,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main(
                [
                    "--solid",
                    "--frames",
                    "output",
                    "--fps",
                    "12",
                    "--seconds",
                    "3",
                    "--duration",
                    "2",
                ]
            )
        self.assertTrue(preview.call_args.args[0].solid)
        self.assertEqual(
            preview.call_args.args[1:], (Path("output"), 3.0, 12.0, 2.0)
        )

    def test_verilator_frames_option_reaches_capture(self):
        with (
            patch("tunnel_verilator.render_frames") as capture,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main(
                [
                    "--solid",
                    "--frames",
                    "output",
                    "--verilator",
                    "--rtl-phase",
                    "4",
                    "--fps",
                    "12",
                    "--seconds",
                    "3",
                    "--duration",
                    "2",
                ]
            )
        self.assertTrue(capture.call_args.args[0].solid)
        self.assertEqual(
            capture.call_args.args[1:],
            (Path("output"), 3.0, 12.0, 2.0, 4, "video"),
        )

    def test_guard_band_covers_clipped_reference_at_shared_edges(self):
        import numpy as np
        from homogeneous_reference import homogeneous_mask, triangle_mask

        reproduced = False
        for segments, seconds in ((3, 1.5), (3, 2.45), (3, 2.5), (4, 5.0)):
            clipped = Tunnel(
                segments=segments, solid=True, fog=False, guard_band=False
            )
            expected = np.zeros((480, 640), bool)
            for record in pack_triangles(clipped.triangles(seconds)):
                expected |= triangle_mask(record)
            for enabled in (False, True):
                model = Tunnel(
                    segments=segments,
                    solid=True,
                    fog=False,
                    homogeneous=enabled,
                )
                triangles = model.triangles(seconds)
                raw = pack_triangles(triangles)
                lookup = {t.cache_key: r for t, r in zip(triangles, raw)}
                old = np.zeros_like(expected)
                actual = np.zeros_like(expected)
                for record in raw:
                    old |= triangle_mask(record)
                scene = prepare_frame(model, seconds).scene
                for key, descriptor in zip(scene.cache_keys, scene.records):
                    if key[0] == "homogeneous":
                        actual |= homogeneous_mask(descriptor)
                    elif key[0] == "tunnel":
                        actual |= triangle_mask(lookup[key], descriptor)
                reproduced |= bool(np.any(expected & ~old))
                self.assertFalse(
                    np.any(expected & ~actual),
                    f"coverage gap at {segments=}, {seconds=}, {enabled=}",
                )
        self.assertTrue(
            reproduced, "test poses should reproduce the original gaps"
        )

    def test_guard_band_falls_back_when_padding_moves_vertex_across_scanline(
        self,
    ):
        points = (
            Vertex(206.0475007206929, 232.42865810606702, 0.11256),
            Vertex(-421.58003497034053, 240.22319766167206, 0.64229),
            Vertex(-171.82137143467168, -227.55882691647764, 0.728),
        )
        self.assertIsNotNone(guard_band_order(points))
        self.assertIsNone(guard_band_order(points, edge_padding=2))
        for enabled in (False, True):
            model = Tunnel(
                solid=True, fog=False, gouraud=False, homogeneous=enabled
            )
            pieces = [
                t
                for t in model.triangles(2.45)
                if t.cache_key[1:4] == (1, 3, 0)
            ]
            self.assertTrue(pieces)
            self.assertTrue(all(not t.guard_band for t in pieces))

    def test_spawned_worker_matches_local(self):
        model = Tunnel()
        base = prepare_frame(model, 1.8).scene
        local = prepare_frame(model, 1.9, base, 1)
        with ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=init_worker,
            initargs=(model,),
        ) as worker:
            remote = worker.submit(worker_frame, 1.9, base, 1).result(
                timeout=15
            )
        self.assertEqual(local.scene.records, remote.scene.records)
        self.assertEqual(local.transfer.body, remote.transfer.body)

    def test_live_loop_recovers_prefetch_baseline(self):
        class Device:
            config = GPU_80
            capabilities = {"baud": 3_000_000}
            primitive_limit = 80
            transport_name = "stream"

            def __init__(self):
                self.scene = None
                self.generation = 0
                self.bases = []
                self.feature_seen = []

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def get_features(self):
                return 32767

            def upload_atlas(self, indices, palette):
                self.uploaded = len(indices), len(palette)

            def status(self):
                return dict(
                    protocol_errors=0,
                    measured_max=1500,
                    scanline_clipped=False,
                )

            def stream_context(self):
                return self.scene, self.generation

            def present_prepared(self, scene, transfer):
                if len(self.bases) == 3:
                    raise KeyboardInterrupt
                self.bases.append(transfer.base_generation)
                self.feature_seen.append(scene.features)
                decoded = decode_transfer(
                    transfer_payload(transfer), self.scene, self.generation
                )
                self_check = (scene.records, bins_image(scene))
                if decoded[:2] != self_check:
                    raise AssertionError("prefetch baseline")
                self.scene = scene
                self.generation += 1
                if len(self.bases) == 2:
                    self.generation = 9
                self.last_profile = dict(
                    transport="stream", pack_ms=scene.packing_ms
                )
                return dict(generation=self.generation, cycles=None)

        device = Device()
        with (
            patch("tunnel_demo.Client", return_value=device),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            main(["--profile"])
        self.assertEqual(device.bases, [0, 1, 9])
        self.assertEqual(device.uploaded, (20480, 512))
        self.assertIn("Protocol errors during run: 0", output.getvalue())
        device.primitive_limit = 64
        with (
            patch("tunnel_demo.Client", return_value=device),
            self.assertRaisesRegex(RuntimeError, "80-primitive"),
        ):
            main(["--segments", "4"])
        capable = Device()
        capable.get_features = lambda: 65535
        with (
            patch("tunnel_demo.Client", return_value=capable),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main(["--profile", "--homogeneous"])
        self.assertTrue(
            any(
                features & FEATURE_HOMOGENEOUS
                for features in capable.feature_seen
            )
        )

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            Tunnel(segments=5)
        for speed in (0, -1, 21, math.inf, math.nan):
            with self.assertRaises(ValueError):
                Tunnel(speed)
        for seconds in (math.inf, math.nan):
            with self.assertRaises(ValueError):
                Tunnel().triangles(seconds)
        for speed in (math.inf, -math.inf, math.nan):
            with self.assertRaises(ValueError):
                Tunnel(rotation_speed=speed)


if __name__ == "__main__":
    unittest.main()
