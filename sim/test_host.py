#!/usr/bin/env python3
import binascii
from pathlib import Path
import random
import struct
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import vibe3d
from vibe3d import *
from cube_demo import cube
from clipping import clip_polygon


class ProtocolTests(unittest.TestCase):
    def test_experimental_4m_uses_bl702_remapped_request(self):
        hello = bytes((0, 1, 80, 1)) + struct.pack(
            "<HHIHH", RENDER_WIDTH, 480, 4000000, 1960, 2000
        )
        port = Mock()
        port.port = "test"
        serial_factory = Mock(return_value=port)
        with (
            patch.dict(sys.modules, {"serial": Mock(Serial=serial_factory)}),
            patch.object(Client, "command", return_value=hello),
        ):
            with Client("test", baud=4000000) as client:
                self.assertEqual(client.capabilities["baud"], 4000000)
        serial_factory.assert_called_once_with(
            "test", 10400, timeout=0.05, write_timeout=2.0
        )

    def test_client_initializes_bridge_framing_before_first_hello(self):
        class Port:
            port = "test"

            def __init__(self):
                # The OS reports 8N1 while hardware framing is still stale.
                self._stopbits = 1
                self.ready = False
                self.data = bytearray()
                self.formats = []
                self.opened = 0
                self.closed = 0

            @property
            def stopbits(self):
                return self._stopbits

            @stopbits.setter
            def stopbits(self, value):
                changed = value != self._stopbits
                self._stopbits = value
                self.formats.append(value)
                if changed and value == 1:
                    self.ready = True

            @property
            def in_waiting(self):
                return len(self.data)

            def reset_input_buffer(self):
                self.data.clear()

            def open(self):
                self.opened += 1

            def close(self):
                self.closed += 1

            def write(self, packet):
                if packet != b"\0" and self.ready:
                    op, seq, body = decode_packet(packet[1:])
                    hello = bytes((0, 1, 80, 1)) + struct.pack(
                        "<HHIHH", RENDER_WIDTH, 480, BAUD, 1960, 2000
                    )
                    self.data.extend(encode_packet(op | 128, seq, hello))
                return len(packet)

            def read(self, n):
                data = bytes(self.data[:n])
                del self.data[:n]
                return data

        port = Port()
        with patch.dict(
            sys.modules, {"serial": Mock(Serial=Mock(return_value=port))}
        ):
            with Client("test", timeout=0.01, retries=1) as client:
                self.assertEqual(client.sequence, 1)
                self.assertEqual(client._command_profile["retries"], 0)
        self.assertEqual(port.formats, [2, 1])
        self.assertEqual(port.opened, 0)
        self.assertEqual(port.closed, 1)

    def test_startup_hello_reopens_once_after_timeout(self):
        hello = bytes((0, 1, 80, 1)) + struct.pack(
            "<HHIHH", RENDER_WIDTH, 480, BAUD, 1960, 2000
        )
        serial_port = Mock()
        with patch.dict(
            sys.modules,
            {"serial": Mock(Serial=Mock(return_value=serial_port))},
        ):
            with patch.object(
                Client,
                "command",
                side_effect=(TimeoutError("first open"), hello),
            ) as command:
                with Client("test") as client:
                    self.assertEqual(client.capabilities["line_limit"], 1960)
                self.assertEqual(
                    command.call_args_list, [unittest.mock.call(HELLO)] * 2
                )
        serial_port.open.assert_called_once()
        self.assertEqual(serial_port.close.call_count, 2)
        self.assertEqual(serial_port.reset_input_buffer.call_count, 2)
        # A disconnected device still fails after one bounded reconnect.
        serial_port = Mock()
        with patch.dict(
            sys.modules,
            {"serial": Mock(Serial=Mock(return_value=serial_port))},
        ):
            with patch.object(
                Client, "command", side_effect=TimeoutError("offline")
            ) as command:
                with self.assertRaisesRegex(TimeoutError, "offline"):
                    Client("test")
                self.assertEqual(command.call_count, 2)
        serial_port.open.assert_called_once()
        self.assertEqual(serial_port.close.call_count, 2)

    def test_clipping_is_separate_from_deadline_failure(self):
        client = Client.__new__(Client)
        for fault in range(4):
            client.command = Mock(
                return_value=b"\0"
                + struct.pack("<HBBHHHBH", 2, 1, 44, 2400, 90, 1973, fault, 0)
            )
            status = client.status()
            self.assertEqual(status["deadline_error"], bool(fault & 1))
            self.assertEqual(status["scanline_clipped"], bool(fault & 2))

    def test_client_hello_atlas_and_legacy_firmware(self):
        for count, features in ((1, 31), (3, 15)):
            serial_port = Mock()
            hello = bytes((0, 1, 80, count)) + struct.pack(
                "<HHIHH", RENDER_WIDTH, 480, BAUD, 1800, 2000
            )
            with patch.dict(
                sys.modules,
                {"serial": Mock(Serial=Mock(return_value=serial_port))},
            ):
                with patch.object(
                    Client,
                    "command",
                    side_effect=(hello, b"\0" + struct.pack("<H", features)),
                ):
                    with Client("test") as client:
                        self.assertEqual(
                            client.capabilities["width"], RENDER_WIDTH
                        )
                        self.assertEqual(client.get_features(), features)
                        if count == 3:
                            with self.assertRaisesRegex(
                                RuntimeError, "indexed atlas requires"
                            ):
                                client.upload_atlas(bytes(20480), bytes(512))
            serial_port.close.assert_called_once()
        for hello in (bytes(15), bytes((0, 1, 64, 2)) + bytes(12)):
            serial_port = Mock()
            with patch.dict(
                sys.modules,
                {"serial": Mock(Serial=Mock(return_value=serial_port))},
            ):
                with patch.object(Client, "command", return_value=hello):
                    with self.assertRaisesRegex(
                        ValueError, "unsupported FPGA capabilities"
                    ):
                        Client("test")
            serial_port.close.assert_called_once()

    def test_roundtrip(self):
        rng = random.Random(741)
        for size in range(257):
            for payload in (
                bytes(size),
                bytes([255]) * size,
                bytes(rng.randrange(256) for _ in range(size)),
            ):
                packet = encode_packet(0x11, size, payload)
                self.assertLessEqual(len(packet), 267)
                self.assertEqual(decode_packet(packet), (0x11, size, payload))
        for data in (
            bytes(range(256)) * 3,
            b"\0",
            b"\xff" * 254,
            b"\xff" * 255,
            b"\xff" * 508,
        ):
            self.assertEqual(cobs_decode(cobs_encode(data)), data)

    def test_reject_bad_packets(self):
        for packet in (b"", b"\0", b"\xff\x01", b"\x02\0"):
            with self.assertRaises(ValueError):
                decode_packet(packet)
        raw = bytearray(cobs_decode(encode_packet(1, 2)[:-1]))
        raw[0] = 2
        with self.assertRaises(ValueError):
            decode_packet(cobs_encode(raw))
        with self.assertRaises(ValueError):
            encode_packet(1, 0, bytes(257))

    def test_cube_full_cycle(self):
        previous = None
        for frame in range(512):
            records = pack_triangles(cube(frame / 59.94006))
            self.assertGreater(len(records), 0)
            self.assertLessEqual(len(records), 12)
            self.assertNotEqual(records, previous)
            previous = records
            for record in records:
                self.assertEqual(len(record), 50)
                p = [
                    struct.unpack_from("<hhIII", record, 2 + 16 * i)
                    for i in range(3)
                ]
                for x, y, q, u, v in p:
                    self.assertTrue(
                        0 <= x <= 11520
                        and 0 <= y <= 7680
                        and 4 <= q <= 262143
                        and 0 <= u <= q
                        and 0 <= v <= q
                    )
                self.assertGreaterEqual(
                    (p[1][0] - p[0][0]) * (p[2][1] - p[0][1])
                    - (p[2][0] - p[0][0]) * (p[1][1] - p[0][1]),
                    0,
                )

    def test_cube_gradients_between_frames(self):
        # Wall-clock animation can hit poses between the old 512 sampled angles.
        for step in range(51200):
            for record in pack_triangles(cube(step / (100 * 59.94006))):
                self.assert_record_gradients_fit(record)

    def assert_record_gradients_fit(self, record):
        points = [
            struct.unpack_from("<hhIII", record, 2 + 16 * i) for i in range(3)
        ]
        (x0, y0), (x1, y1), (x2, y2) = [p[:2] for p in points]
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if area < 16:
            return
        for column in range(2, 5):
            values = [p[column] for p in points]
            for n in (
                (values[1] - values[0]) * (y2 - y0)
                - (values[2] - values[0]) * (y1 - y0),
                (x1 - x0) * (values[2] - values[0])
                - (x2 - x0) * (values[1] - values[0]),
            ):
                g = (abs(n) * 65536 // area) * (-1 if n < 0 else 1)
                self.assertTrue(-(1 << 31) <= g < (1 << 31), (area, g))

    def test_gradient_rescaling_is_scene_wide(self):
        triangles = cube(0.0915914999084085)
        records = pack_triangles(triangles)
        self.assertEqual(len(records), len(triangles))
        low, high = 0.0, float("inf")
        for triangle, record in zip(triangles, records):
            self.assert_record_gradients_fit(record)
            sources = {
                (round(v.x * 16), round(v.y * 16)): v
                for v in triangle.vertices
            }
            for i in range(3):
                x, y, q, uq, vq = struct.unpack_from(
                    "<hhIII", record, 2 + 16 * i
                )
                v = sources[x, y]
                low = max(low, (q - 0.5) / v.inv_z)
                high = min(high, (q + 0.5) / v.inv_z)
        self.assertLessEqual(low, high)
        self.assertLess(high, 262144.0)

    def test_primitive_flags(self):
        vertices = (
            Vertex(1, 2, 0.2, 0, 0),
            Vertex(31, 2, 0.2, 1, 0),
            Vertex(1, 22, 0.2, 0, 1),
        )
        self.assertEqual(
            pack_triangles([Triangle(vertices, 0, True, True)])[0][:2],
            b"\x00\x03",
        )
        self.assertEqual(
            pack_triangles([Triangle(vertices)])[0][:2], b"\x00\x00"
        )
        with self.assertRaises(ValueError):
            pack_triangles(
                [
                    Triangle(
                        (vertices[0], vertices[2], vertices[1]), rectangle=True
                    )
                ]
            )

    def test_prepared_edges_are_exact(self):
        rng = random.Random(3107)
        for _ in range(1200):
            points = [
                (rng.randrange(RENDER_WIDTH * 16 + 1), rng.randrange(7681))
                for _ in range(3)
            ]
            # Include horizontal edges and pixel-center ties deliberately.
            if _ % 3 == 0:
                points[0] = (
                    points[0][0],
                    min(7672, points[0][1] // 16 * 16 + 8),
                )
            if _ % 5 == 0:
                points[1] = (points[1][0], points[0][1])
            if _ == 0:
                points = [(0, 8), (RENDER_WIDTH * 16, 25), (0, 7679)]
            if _ == 1:
                points = [
                    (RENDER_WIDTH * 16, 8),
                    (0, 9),
                    (RENDER_WIDTH * 8, 7680),
                ]
            record = pack_triangles(
                [
                    Triangle(
                        tuple(
                            Vertex(x / 16, y / 16, 0.2, 0, 0)
                            for x, y in points
                        )
                    )
                ]
            )[0]
            desc = struct.unpack("<24I", prepare_record(record))
            verts = [
                struct.unpack_from("<hhIII", record, 2 + 16 * i)
                for i in range(3)
            ]
            area = (verts[1][0] - verts[0][0]) * (
                verts[2][1] - verts[0][1]
            ) - (verts[2][0] - verts[0][0]) * (verts[1][1] - verts[0][1])
            if area < 16:
                continue
            for edge, (a, b) in enumerate(((0, 1), (1, 2), (2, 0))):
                x0, y0 = verts[a][:2]
                x1, y1 = verts[b][:2]
                A = y0 - y1
                B = x1 - x0
                C = (
                    x0 * y1
                    - x1 * y0
                    - int(not (y1 < y0 or (y1 == y0 and x1 > x0)))
                )
                first = (min(y0, y1) + 7) // 16
                last = (max(y0, y1) - 8) // 16
                if not A:
                    continue
                a_word, b_word = desc[18 + edge * 2 : 20 + edge * 2]
                slope = a_word & 0x07FFFFFF
                slope -= (1 << 27) if slope & (1 << 26) else 0
                origin = b_word & 0x0FFFFFFF
                origin -= (1 << 28) if origin & (1 << 27) else 0
                self.assertEqual(
                    (a_word >> 27) | ((b_word >> 28) << 5),
                    first if first <= last else 0,
                )
                for line in range(first, last + 1):
                    floor = (origin + slope * (line - first)) >> EDGE_FRAC
                    d = B * (line * 16 + 8) + C + A * 8
                    exact = A * 16 * floor + d
                    corrected = (
                        (
                            floor
                            if exact >= 0
                            else floor + 1
                            if exact + A * 16 >= 0
                            else floor + 2
                        )
                        if A > 0
                        else floor + int(exact + A * 16 >= 0)
                    )
                    expected = -(d // (A * 16)) if A > 0 else d // (-A * 16)
                    self.assertEqual(corrected, expected, (verts, edge, line))

    def test_prepared_bins_and_negotiation(self):
        records = prepare_records(pack_triangles(cube(0.63)))
        bins = prepare_bins(records)
        self.assertEqual(len(bins), 480)
        masks = struct.unpack("<240H", bins)
        for index, record in enumerate(records):
            lo, hi = struct.unpack_from("<HH", record)
            first = (lo + 7) // 16
            last = (hi + 1 - 8) // 16
            for band in range(60):
                included = first <= last and first // 8 <= band <= last // 8
                self.assertEqual(
                    bool(masks[band * 4 + index // 16] & (1 << (index % 16))),
                    included,
                )
        self.assertEqual(b"".join(p[2:] for p in bin_packets(records)), bins)
        client = Client.__new__(Client)
        client._features = 3
        client.command = lambda *args: self.fail(
            "old firmware must be rejected before upload"
        )
        with self.assertRaises(RuntimeError):
            client.present([])

    def test_guard_triangle_touching_top_is_empty_and_never_binned(self):
        points = (
            Vertex(100, 0, 0.2),
            Vertex(0, -10, 0.2),
            Vertex(200, -10, 0.2),
        )
        ordered = guard_band_order(points, edge_padding=2)
        self.assertIsNotNone(ordered)
        for solid in (False, True):
            for gouraud in (False, True):
                kwargs = (
                    {"texture": None, "color": 0xAAAA}
                    if solid
                    else {"wrap": (0, 0, 128, 128)}
                )
                raw = pack_triangles(
                    [
                        Triangle(
                            ordered, guard_band=True, gouraud=gouraud, **kwargs
                        )
                    ]
                )[0]
                for padding in (0, 2):
                    descriptor = prepare_record(raw, guard_padding=padding)
                    lo, hi = struct.unpack_from("<HH", descriptor)
                    self.assertEqual((lo, hi & 8191), (1, 0))
                    self.assertFalse(any(prepare_bins([descriptor])))
        bad = bytearray(descriptor)
        struct.pack_into("<HH", bad, 0, 0, 8191)
        with self.assertRaisesRegex(ValueError, "outside viewport"):
            prepare_bins([bad])

    def test_padded_guard_crossing_check_matches_full_scan(self):
        rng = random.Random(3107)
        accepted = 0
        for _ in range(600):
            xy = [
                (rng.randrange(-3000, 13000), rng.randrange(-2500, 10000))
                for _ in range(3)
            ]
            area = (xy[1][0] - xy[0][0]) * (xy[2][1] - xy[0][1]) - (
                xy[2][0] - xy[0][0]
            ) * (xy[1][1] - xy[0][1])
            if area == 0:
                continue
            if area < 0:
                xy[1], xy[2] = xy[2], xy[1]
            edges = []
            for i, j in ((0, 1), (1, 2), (2, 0)):
                xa, ya = xy[i]
                xb, yb = xy[j]
                a = ya - yb
                b = xb - xa
                inclusive = yb < ya or (yb == ya and xb > xa)
                edges.append(
                    (
                        a,
                        b,
                        xa * yb
                        - xb * ya
                        - (not inclusive)
                        + 2 * (abs(a) + abs(b)),
                    )
                )
            if not vibe3d._guard_padding_matches_crossing(xy, edges):
                continue
            accepted += 1
            first = max(0, (min(y for x, y in xy) + 7) // 16)
            last = min(479, (max(y for x, y in xy) - 9) // 16)
            for line in range(first, last + 1):
                sy = 16 * line + 8
                below = [sy >= y for x, y in xy]
                active = (
                    below[0] != below[1],
                    below[1] != below[2],
                    below[2] != below[0],
                )
                left, right = 0, RENDER_WIDTH - 1
                for (a, b, c), on in zip(edges, active):
                    if not on:
                        continue
                    d = a * 8 + b * sy + c
                    if a > 0:
                        left = max(left, -(d // (16 * a)))
                    elif a < 0:
                        right = min(right, d // (-16 * a))
                if left > right:
                    continue
                for (a, b, c), on in zip(edges, active):
                    if not on:
                        self.assertGreaterEqual(
                            a * (16 * (left if a >= 0 else right) + 8)
                            + b * sy
                            + c,
                            0,
                            (xy, line, edges, active),
                        )
        self.assertGreater(accepted, 100)

    def test_material_descriptors(self):
        vertices = (Vertex(1, 2, 0.2), Vertex(31, 2, 0.2), Vertex(1, 22, 0.2))
        for texture in (None, 0):
            for level in range(129):
                tri = Triangle(
                    vertices, texture, color=0xF81F, light=level / 128
                )
                raw = pack_triangles([tri])[0]
                self.assertEqual(len(raw), 50)
                desc = struct.unpack("<24I", prepare_record(raw))
                self.assertEqual((desc[17] & 3) == 3, texture is None)
                gain = (desc[17] >> 24) - 1 if desc[17] >> 24 else 128
                self.assertEqual(gain, level)
                if texture is None:
                    self.assertEqual(desc[13], 0xF81F)
                    self.assertEqual(desc[3:5], (0, 0))
                if texture is None or level != 128:
                    self.assertTrue(
                        prepare_scene([tri]).features & FEATURE_MATERIAL
                    )
        for light in (-0.1, 1.1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                pack_triangles([Triangle(vertices, light=light)])
        with self.assertRaises(ValueError):
            pack_triangles([Triangle(vertices, None, color=65536)])
        client = Client.__new__(Client)
        client._features = 7
        client.command = lambda *args: self.fail(
            "material capability must be checked before upload"
        )
        for tri in (Triangle(vertices, None), Triangle(vertices, light=0.5)):
            with self.assertRaises(RuntimeError):
                client.present([tri])

    def test_host_face_lighting(self):
        face = ((0, 0, 0), (1, 0, 0), (0, 1, 0))
        self.assertEqual(face_light(face, (0, 0, 1)), 1)
        self.assertEqual(face_light(face, (0, 0, -1)), 0.2)
        self.assertEqual(face_light(face, (1, 0, 0)), 0.2)
        self.assertEqual(face_light(face, (0, 0, -1), two_sided=True), 1)
        self.assertAlmostEqual(
            face_light(face, (0, 1, 1)), 0.2 + 0.8 / math.sqrt(2)
        )
        for bad in ((0, 0, 0), (float("nan"), 0, 1)):
            with self.assertRaises(ValueError):
                face_light(face, bad)
        with self.assertRaises(ValueError):
            face_light(((0, 0, 0),) * 3)
        triangles = cube(0.63, lighting=True, materials="mixed")
        self.assertTrue(any(t.texture is None for t in triangles))
        self.assertTrue(any(t.texture is not None for t in triangles))
        self.assertTrue(all(0 <= t.light <= 1 for t in triangles))
        self.assertTrue(any(t.light < 1 for t in triangles))
        prepare_scene(triangles)

    def test_gouraud_descriptor_and_feature_negotiation(self):
        vertices = (
            Vertex(20, 20, 0.2, light=0),
            Vertex(120, 20, 0.2, light=1),
            Vertex(20, 120, 0.2, light=0.5),
        )
        for texture, material in ((0, 1), (None, 2)):
            triangle = Triangle(vertices, texture, color=0xF81F, gouraud=True)
            record = pack_triangles([triangle])[0]
            self.assertEqual(record[0] & 3, material)
            words = struct.unpack("<24I", prepare_record(record))
            self.assertEqual(words[17] & 3, material)
            packed = sum((words[2 + i] >> 18) << (14 * i) for i in range(3))
            packed |= (
                (words[17] >> 4) << 42
                | ((words[1] >> 14) & 3) << 70
                | ((words[1] >> 29) & 3) << 72
            )
            signed = lambda v, b: v - (1 << b) if v & (1 << (b - 1)) else v
            c = signed(packed & 0xFFFFFFFF, 32)
            gx = signed((packed >> 32) & 0x1FFFFF, 21)
            gy = signed((packed >> 53) & 0x1FFFFF, 21)
            for v in vertices:
                value = c + (
                    (gx * round(v.x * 16) + gy * round(v.y * 16)) >> 4
                )
                self.assertAlmostEqual(value / 65536, v.light, delta=0.003)
            self.assertEqual(words[1] & 16383, 320)
            self.assertEqual((words[1] >> 16) & 8191, 320)
            if texture is None:
                self.assertEqual(words[13], 0xF81F)
            self.assertTrue(
                prepare_scene([triangle]).features & FEATURE_GOURAUD
            )
            client = Client.__new__(Client)
            client._features = 31
            client.command = lambda *args: self.fail(
                "Gouraud requires feature negotiation before upload"
            )
            with self.assertRaises(RuntimeError):
                client.present([triangle])
        for level in (-0.1, 1.1, float("nan")):
            bad = (Vertex(20, 20, 0.2, light=level), *vertices[1:])
            with self.assertRaises(ValueError):
                pack_triangles([Triangle(bad, gouraud=True)])
        with self.assertRaises(ValueError):
            pack_triangles([Triangle(vertices, rectangle=True, gouraud=True)])
        steep = (
            Vertex(0, 0, 0.2, light=0),
            Vertex(0.0625, 0, 0.2, light=1),
            Vertex(0, 1, 0.2, light=0),
        )
        # Edge-on projected faces must retain geometry and average lighting,
        # without rejecting the frame or flattening the other triangles.
        for texture, material in ((0, 0), (None, 3)):
            records = pack_triangles(
                [
                    Triangle(steep, texture, color=0x07E0, gouraud=True),
                    Triangle(vertices, texture, gouraud=True),
                ]
            )
            self.assertEqual(records[0][0] & 3, material)
            self.assertEqual(records[1][0] & 3, 1 if texture == 0 else 2)
            words = struct.unpack("<24I", prepare_record(records[0]))
            self.assertEqual(
                words[17] >> 24, 44
            )  # round((0+128+0)/3) + code bias
            expected = pack_triangles(
                [Triangle(steep, texture, color=0x07E0, light=43 / 128)]
            )[0]
            self.assertEqual(records[0], expected)
            prepare_scene([Triangle(steep, texture, gouraud=True)])
        # Direct malformed Gouraud records still fail validation.
        invalid = bytearray(pack_triangles([Triangle(steep)])[0])
        invalid[0] = 1
        struct.pack_into(
            "<I",
            invalid,
            22,
            struct.unpack_from("<I", invalid, 22)[0] | (128 << 18),
        )
        with self.assertRaisesRegex(GouraudRangeError, "Gouraud gradient"):
            prepare_record(invalid)

    def test_wrapped_uvs_and_compact_descriptors(self):
        vertices = (
            Vertex(10, 20, 0.2, -0.25, -1.25, 0.25),
            Vertex(110, 20, 0.12, 4.75, -1.25, 1),
            Vertex(10, 120, 0.18, -0.25, 2.75, 0.75),
        )
        for region in (
            (32, 128, 32, 32),
            (1, 159, 1, 1),
            (64, 0, 64, 128),
            (0, 0, 128, 128),
        ):
            x, y, w, h = region
            code = (
                x
                | (y << 7)
                | ((7 - int(math.log2(w))) << 15)
                | ((7 - int(math.log2(h))) << 18)
            )
            for gouraud in (False, True):
                tri = Triangle(
                    vertices, wrap=region, gouraud=gouraud, light=0.5
                )
                raw = pack_triangles([tri])[0]
                desc = prepare_record(raw)
                words = struct.unpack("<24I", desc)
                self.assertEqual(len(desc), 96)
                self.assertTrue(words[1] >> 31)
                decoded = words[0] >> 29
                for edge in range(3):
                    decoded |= (words[6 + 2 * edge] >> 29) << (3 + 3 * edge)
                    decoded |= ((words[5 + 2 * edge] >> 14) & 3) << (
                        12 + 2 * edge
                    )
                    decoded |= (words[5 + 2 * edge] >> 31) << (18 + edge)
                self.assertEqual(decoded, code)
                points = [
                    struct.unpack_from("<hhIII", raw, 2 + 16 * i)
                    for i in range(3)
                ]
                self.assertTrue(
                    any(u > (q & 262143) for px, py, q, u, v in points)
                )
                for edge, (a, b) in enumerate(((0, 1), (1, 2), (2, 0))):
                    sign = lambda v, n: (
                        v - (1 << n) if v & (1 << (n - 1)) else v
                    )
                    self.assertEqual(
                        sign(words[5 + 2 * edge] & 16383, 14),
                        points[a][1] - points[b][1],
                    )
                    self.assertEqual(
                        sign((words[5 + 2 * edge] >> 16) & 32767, 15),
                        points[b][0] - points[a][0],
                    )
                moved = tuple(
                    Vertex(v.x, v.y, v.inv_z, v.u + 8, v.v - 7, v.light)
                    for v in vertices
                )
                self.assertEqual(
                    raw,
                    pack_triangles(
                        [
                            Triangle(
                                moved, wrap=region, gouraud=gouraud, light=0.5
                            )
                        ]
                    )[0],
                )
                masks = struct.unpack("<240H", prepare_bins([desc]))
                for band in range(60):
                    self.assertEqual(
                        bool(masks[band * 4] & 1), 2 <= band <= 14
                    )
                self.assertTrue(prepare_scene([tri]).features & FEATURE_WRAP)
                client = Client.__new__(Client)
                client._features = 63
                client.command = lambda *args: self.fail(
                    "wrap feature must be checked before upload"
                )
                with self.assertRaises(RuntimeError):
                    client.present([tri])
        for region in (
            (33, 128, 32, 32),
            (0, 128, 64, 64),
            (0, 160, 1, 1),
            (0, 0, 48, 32),
            (0, 0, 0, 32),
            (0, 0, 32),
        ):
            with self.assertRaises(ValueError):
                pack_triangles([Triangle(vertices, wrap=region)])
        with self.assertRaises(ValueError):
            pack_triangles([Triangle(vertices, None, wrap=(0, 0, 32, 32))])

    def test_indexed_atlas_upload(self):
        indices = bytes(range(256)) * 80
        palette = struct.pack("<256H", *range(256))
        client = Client.__new__(Client)
        client._features = 31
        calls = []
        client.command = lambda op, payload: calls.append((op, payload))
        client.upload_atlas(indices, palette)
        self.assertEqual(len(calls), 85)
        assembled = [bytearray(20480), bytearray(512)]
        for op, payload in calls:
            self.assertEqual(op, WRITE_TEXTURE)
            self.assertLessEqual(len(payload), 256)
            target, offset, count = struct.unpack_from("<BHB", payload)
            stride = 2 if target else 1
            self.assertEqual(len(payload), 4 + count * stride)
            assembled[target][offset * stride : (offset + count) * stride] = (
                payload[4:]
            )
        self.assertEqual(assembled, [indices, palette])
        for a, p in ((indices[:-1], palette), (indices, palette[:-1])):
            with self.assertRaises(ValueError):
                client.upload_atlas(a, p)
        client._features = 15
        client.command = lambda *args: self.fail(
            "reject old firmware before texture upload"
        )
        with self.assertRaises(RuntimeError):
            client.upload_atlas(indices, palette)
        vertices = (Vertex(1, 2, 0.2), Vertex(31, 2, 0.2), Vertex(1, 22, 0.2))
        for material in (1, 2):
            with self.assertRaises(ValueError):
                pack_triangles([Triangle(vertices, material)])

    def test_feature_negotiation(self):
        for supported in (False, True):
            client = Client.__new__(Client)
            client._features = None
            calls = []

            def command(op, payload=b""):
                calls.append(op)
                if supported:
                    return b"\0\x03\0"
                raise DeviceError(1, b"\x01")

            client.command = command
            self.assertEqual(client.get_features(), 3 if supported else 0)
            self.assertEqual(client.get_features(), 3 if supported else 0)
            self.assertEqual(calls, [GET_FEATURES])
            if not supported:
                v = Vertex(1, 1, 0.2, 0, 0)
                with self.assertRaises(RuntimeError):
                    client.present([Triangle((v,) * 3, color_key=True)])
                self.assertEqual(calls, [GET_FEATURES])

    def test_invalid_vertices(self):
        for vertex in (
            Vertex(-1, 0, 0.2, 0, 0),
            Vertex(0, 0, 0, 0, 0),
            Vertex(float("nan"), 0, 0.2, 0, 0),
        ):
            with self.assertRaises(ValueError):
                pack_triangles([Triangle((vertex,) * 3)])
        with self.assertRaises(ValueError):
            pack_triangles([Triangle((Vertex(0, 0, 0.2, 0, 0),) * 3, 3)])

    def test_common_depth_scale(self):
        records = pack_triangles(
            [
                Triangle(
                    (
                        Vertex(0, 0, 1, 0, 0),
                        Vertex(100, 0, 0.5, 1, 0),
                        Vertex(0, 100, 0.25, 0, 1),
                    )
                )
            ]
        )
        depths = [
            struct.unpack_from("<I", records[0], 6 + 16 * i)[0]
            for i in range(3)
        ]
        self.assertEqual(depths, [262143, 131072, 65536])

    def test_clipping(self):
        polygon = clip_polygon([(-1, 0), (1, 0), (1, 1)], lambda p: p[0])
        self.assertTrue(all(x >= 0 for x, y in polygon))
        self.assertEqual(len(polygon), 4)

    def test_prepared_scene_submission_requires_stream(self):
        client = Client.__new__(Client)
        client._features = 31
        with self.assertRaisesRegex(RuntimeError, "frame streaming"):
            client.present_prepared(prepare_scene(cube(0.2), 0x1234))

    def test_chunked_serial_reply(self):
        class FakeSerial:
            port = "test"

            def __init__(self):
                self.buffer = bytearray()

            @property
            def in_waiting(self):
                return len(self.buffer)

            def write(self, data):
                op, seq, _ = decode_packet(data[1:])
                self.buffer.extend(encode_packet(op | 0x80, seq, b"\0"))

            def read(self, count):
                result = bytes(self.buffer[:count])
                del self.buffer[:count]
                return result

        client = Client.__new__(Client)
        client.serial = FakeSerial()
        client.sequence = 0
        client.timeout = 0.01
        client.retries = 1
        self.assertEqual(client.command(HELLO), b"\0")

    def test_retry_uses_identical_sequence(self):
        class FakeSerial:
            port = "test"

            def __init__(self):
                self.writes = []
                self.buffer = bytearray()

            def write(self, data):
                self.writes.append(data)
                op, seq, payload = decode_packet(data[1:])
                if len(self.writes) == 2:
                    self.buffer.extend(encode_packet(op | 0x80, seq, b"\0"))

            def read(self, count):
                if not self.buffer:
                    return b""
                value = bytes(self.buffer[:count])
                del self.buffer[:count]
                return value

        client = Client.__new__(Client)
        client.serial = FakeSerial()
        client.sequence = 123
        client.timeout = 0.001
        client.retries = 3
        self.assertEqual(client.command(HELLO), b"\0")
        self.assertEqual(client.serial.writes[0], client.serial.writes[1])
        self.assertEqual(client.sequence, 124)


if __name__ == "__main__":
    unittest.main()
