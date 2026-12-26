#!/usr/bin/env python3
"""Fly through a procedurally textured, Gouraud-lit rocky tunnel."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import math
import multiprocessing
from pathlib import Path
import statistics
import time

from demo_timing import uses_ack_pacing, usb_latency_timer
from display_aspect import (
    add_aspect_argument,
    horizontal_factor,
    preview_width,
)
from frame_codec import prepare_transfer, transfer_payload
from clipping import clip_polygon
from vibe3d import (
    BAUD,
    RENDER_WIDTH,
    Client,
    Fog,
    PreparedScene,
    Triangle,
    Vertex,
    FRAME_STREAM,
    encode_packet,
    prepare_scene,
    guard_band_order,
    FEATURE_HOMOGENEOUS,
    prepare_record,
    GPU_80,
    gpu_config,
)

BACKGROUND = 0
SOLID_GREY = 0xBDF7
GUARD_PADDING = 2  # 2/16 pixel per axis; fills shared-edge rounding gaps.
SECTORS = 8
CELLS = 3
SPACING = 6.0
SPEED = 2.4
NEAR = 1.0


def unit(v):
    length = math.sqrt(sum(x * x for x in v))
    return tuple(x / length for x in v)


def cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def center(z):
    return (
        0.55 * math.sin(z * 0.19) + 0.2 * math.sin(z * 0.43),
        0.32 * math.cos(z * 0.23),
    )


def noise(ring, sector, salt=0):
    # Stable world-space detail, including negative ring indices.
    value = (
        (ring & 0xFFFFFFFF) * 0x45D9F3B
        + sector * 0x119DE1F3
        + salt * 0x27D4EB2D
    ) & 0xFFFFFFFF
    value = ((value ^ (value >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    return (value ^ (value >> 16)) / 0xFFFFFFFF


def parse_background(value):
    """Convert a named colour or #RRGGBB colour to RGB565."""
    from PIL import ImageColor

    try:
        r, g, b = ImageColor.getcolor(value, "RGB")
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "use a colour name or #RRGGBB"
        ) from error
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


class Tunnel:
    def __init__(
        self,
        speed=SPEED,
        segments=CELLS,
        fog=True,
        guard_band=True,
        homogeneous=False,
        solid=False,
        gouraud=True,
        background=BACKGROUND,
        fog_color=None,
        config=GPU_80,
        aspect="4:3",
        rotation_speed=0.0,
    ):
        if not math.isfinite(speed) or not 0 < speed <= 20:
            raise ValueError("speed must be finite in (0,20]")
        if not math.isfinite(rotation_speed):
            raise ValueError("rotation speed must be finite")
        if segments not in (3, 4):
            raise ValueError("segments must be 3 or 4")
        if not isinstance(background, int) or not 0 <= background <= 65535:
            raise ValueError("background must be RGB565")
        self.aspect = aspect
        self.x_factor = horizontal_factor(aspect)
        self.config = gpu_config(config)
        self.speed = speed
        self.rotation_speed = rotation_speed
        self.segments = segments
        self.spacing = 18.0 / segments
        self.fog = Fog(8.0, 12.0) if fog else None
        self.guard_band = guard_band
        self.homogeneous = homogeneous and RENDER_WIDTH == 640
        self.solid = solid
        self.gouraud = gouraud
        self.background = background
        if fog_color is not None and (
            not isinstance(fog_color, int) or not 0 <= fog_color <= 65535
        ):
            raise ValueError("fog color must be RGB565")
        self.fog_color = fog_color

    @staticmethod
    def ring(index, spacing=SPACING):
        z = index * spacing
        cx, cy = center(z)
        points = []
        for j in range(SECTORS):
            angle = j * 2 * math.pi / SECTORS + 0.09 * (
                noise(index, j, 1) - 0.5
            )
            radius = 3.05 + 0.9 * (noise(index, j) - 0.5)
            points.append(
                (
                    cx + radius * math.cos(angle),
                    cy + radius * math.sin(angle),
                    z,
                )
            )
        return points

    def triangles(self, seconds, *, return_faces=False):
        if not math.isfinite(seconds):
            raise ValueError("seconds must be finite")
        travel = seconds * self.speed
        first = math.floor(travel / self.spacing)
        cx, cy = center(travel)
        eye = (
            cx + 0.09 * math.sin(seconds * 0.73),
            cy + 0.07 * math.sin(seconds * 0.91),
            travel,
        )
        forward = unit(
            (
                0.55 * 0.19 * math.cos(travel * 0.19)
                + 0.2 * 0.43 * math.cos(travel * 0.43),
                -0.32 * 0.23 * math.sin(travel * 0.23),
                1.0,
            )
        )
        right = unit(cross((0, 1, 0), forward))
        up = cross(forward, right)
        roll = (
            0.045 * math.sin(seconds * 0.47)
            + math.radians(self.rotation_speed) * seconds
        )
        right, up = (
            tuple(
                right[i] * math.cos(roll) + up[i] * math.sin(roll)
                for i in range(3)
            ),
            tuple(
                up[i] * math.cos(roll) - right[i] * math.sin(roll)
                for i in range(3)
            ),
        )
        lamp = tuple(
            eye[i] + forward[i] * 1.3 + right[i] * 0.35 + up[i] * 0.45
            for i in range(3)
        )
        rings = [
            self.ring(first + k, self.spacing)
            for k in range(self.segments + 1)
        ]
        vertices = []
        for k, ring in enumerate(rings):
            row = []
            rc = center((first + k) * self.spacing)
            for j, p in enumerate(ring):
                normal = unit((rc[0] - p[0], rc[1] - p[1], 0))
                toward = unit(tuple(lamp[i] - p[i] for i in range(3)))
                gain = 0.19 + 0.81 * max(
                    0.0, sum(a * b for a, b in zip(normal, toward))
                )
                relative = tuple(p[i] - eye[i] for i in range(3))
                camera = tuple(
                    sum(a * b for a, b in zip(relative, axis))
                    for axis in (right, up, forward)
                )
                # The duplicate seam vertex keeps U continuous across a face.
                row.append((*camera, j * 0.75, (first + k) * 0.8, gain))
            row.append((*row[0][:3], SECTORS * 0.75, row[0][4], row[0][5]))
            vertices.append(row)
        triangles = []
        near_faces = {}
        material = (
            dict(texture=None, color=SOLID_GREY)
            if self.solid
            else dict(wrap=(0, 0, 128, 128))
        )
        for k in range(self.segments):
            for j in range(SECTORS):
                a, b = vertices[k][j : j + 2]
                d, c = vertices[k + 1][j : j + 2]
                for half, face in enumerate(((a, c, b), (a, d, c))):
                    lighting = dict(
                        gouraud=self.gouraud,
                        light=1.0
                        if self.gouraud
                        else sum(p[5] for p in face) / 3,
                    )
                    # Keep one interpolation model throughout a face's
                    # lifetime, including before it reaches the near plane.
                    if return_faces and max(p[2] for p in face) >= NEAR:
                        near_faces[(first + k, j, half)] = tuple(
                            (p[0] * self.x_factor, *p[1:]) for p in face
                        )
                    polygon = clip_polygon(face, lambda p: p[2] - NEAR)
                    polygon = [
                        (
                            RENDER_WIDTH / 2
                            + 320 * RENDER_WIDTH / 640 * self.x_factor * x / z,
                            240 - 320 * y / z,
                            1 / z,
                            u / z,
                            v / z,
                            gain,
                        )
                        for x, y, z, u, v, gain in polygon
                    ]
                    if len(polygon) < 3:
                        continue
                    a0, b0, c0 = polygon[:3]
                    if (b0[0] - a0[0]) * (c0[1] - a0[1]) - (c0[0] - a0[0]) * (
                        b0[1] - a0[1]
                    ) <= 0:
                        continue
                    if (
                        self.guard_band
                        and len(polygon) == 3
                        and any(
                            p[0] < 0
                            or p[0] > RENDER_WIDTH
                            or p[1] < 0
                            or p[1] > 480
                            for p in polygon
                        )
                    ):
                        # Keep a safe partially off-screen triangle intact; the
                        # FPGA bounds spans to the viewport. Other cases retain
                        # the original clipping and fan triangulation path.
                        candidate = tuple(
                            Vertex(
                                x,
                                y,
                                q,
                                uq / q,
                                vq / q,
                                min(1.0, max(0.0, gain)),
                            )
                            for x, y, q, uq, vq, gain in polygon
                        )
                        ordered = guard_band_order(
                            candidate, edge_padding=GUARD_PADDING
                        )
                        if ordered:
                            xy = [
                                (round(v.x * 16), round(v.y * 16))
                                for v in ordered
                            ]
                            area = (xy[1][0] - xy[0][0]) * (
                                xy[2][1] - xy[0][1]
                            ) - (xy[2][0] - xy[0][0]) * (xy[1][1] - xy[0][1])
                            if area >= 16:
                                triangles.append(
                                    Triangle(
                                        ordered,
                                        **lighting,
                                        **material,
                                        cache_key=(
                                            "tunnel",
                                            first + k,
                                            j,
                                            half,
                                            0,
                                        ),
                                        guard_band=True,
                                    )
                                )
                                continue
                    for distance in (
                        lambda p: p[0],
                        lambda p: RENDER_WIDTH - p[0],
                        lambda p: p[1],
                        lambda p: 480 - p[1],
                    ):
                        if polygon:
                            polygon = clip_polygon(polygon, distance)
                    for fan in range(1, len(polygon) - 1):
                        points = (polygon[0], polygon[fan], polygon[fan + 1])
                        # Quantized degenerate fragments have no samples.
                        xy = [
                            (round(p[0] * 16), round(p[1] * 16))
                            for p in points
                        ]
                        area = (xy[1][0] - xy[0][0]) * (
                            xy[2][1] - xy[0][1]
                        ) - (xy[2][0] - xy[0][0]) * (xy[1][1] - xy[0][1])
                        if area < 16:
                            continue
                        vs = tuple(
                            Vertex(
                                min(RENDER_WIDTH, max(0.0, x)),
                                min(480.0, max(0.0, y)),
                                q,
                                uq / q,
                                vq / q,
                                min(1.0, max(0.0, gain)),
                            )
                            for x, y, q, uq, vq, gain in points
                        )
                        triangles.append(
                            Triangle(
                                vs,
                                **lighting,
                                **material,
                                cache_key=("tunnel", first + k, j, half, fan),
                            )
                        )
        if len(triangles) > self.config.capacity:
            raise ValueError(
                f"clipped tunnel exceeds {self.config.capacity} primitives"
            )
        return (triangles, near_faces) if return_faces else triangles

    @staticmethod
    @lru_cache(maxsize=2)
    def atlas(height=160):
        import numpy as np
        from PIL import Image
        from atlas import encode, rgb565

        rng = np.random.default_rng(907)
        y, x = np.mgrid[:128, :128].astype(float)
        distances = []
        sites = []
        while len(sites) < 64:
            sx, sy = rng.uniform(0, 128, 2)
            if any(
                ((sx - a + 64) % 128 - 64) ** 2
                + ((sy - b + 64) % 128 - 64) ** 2
                < 100
                for a, b in sites
            ):
                continue
            sites.append((sx, sy))
            # Periodic domain warping makes irregular rock boundaries and
            # still permits seamless repeats at the atlas tile boundary.
            wx = (
                x
                + 2.2 * np.sin(y * 2 * np.pi / 32)
                + 1.4 * np.sin(y * 2 * np.pi / 128)
            )
            wy = y + 2.0 * np.sin(x * 2 * np.pi / 64)
            dx = (wx - sx + 64) % 128 - 64
            dy = (wy - sy + 64) % 128 - 64
            distances.append(dx * dx + dy * dy)
        distances = np.stack(distances)
        stone = np.argmin(distances, axis=0)
        nearest = np.partition(distances, 1, axis=0)[:2]
        edge = np.sqrt(nearest[1]) - np.sqrt(nearest[0])
        variation = rng.uniform(0.72, 1.18, 64)[stone]
        grain = rng.uniform(-9, 9, (128, 128))
        bevel = 0.48 + 0.52 * np.minimum(1.0, edge / 3.0)
        value = (163 * variation + grain) * bevel
        value = np.where(edge < 0.38, value * 0.35, value)
        rgb = (
            np.stack((value * 1.12, value * 0.96, value * 0.79), axis=-1)
            .clip(0, 255)
            .astype("uint8")
        )
        colors = np.zeros((height, 128), dtype=np.uint16)
        colors[:128] = rgb565(
            Image.fromarray(rgb).quantize(colors=128, dither=Image.Dither.NONE)
        )
        return encode(colors, height)

    def image(self, seconds=0):
        import numpy as np
        from PIL import Image
        import serial_fixtures as reference
        from atlas import decode
        from vibe3d import pack_triangles

        reference.ATLAS = decode(
            *self.atlas(self.config.atlas_height),
            height=self.config.atlas_height,
        )
        triangles = self.triangles(seconds)
        if self.segments == 4:
            empty = Vertex(0, 0, 0.001)
            triangles.extend(
                Triangle(
                    (empty, empty, empty),
                    texture=None,
                    color=0,
                    cache_key=("tunnel-empty", i),
                )
                for i in range(max(0, 65 - len(triangles)))
            )
        scene = prepare_frame(self, seconds).scene
        raw = pack_triangles(triangles, config=self.config)
        from homogeneous_reference import render_tunnel

        pixels = render_tunnel(scene, triangles, raw, reference.ATLAS)
        rgb = np.stack(
            (
                (pixels >> 11) * 255 // 31,
                ((pixels >> 5) & 63) * 255 // 63,
                (pixels & 31) * 255 // 31,
            ),
            axis=-1,
        ).astype("uint8")
        return Image.fromarray(rgb).resize(
            (preview_width(self.aspect), 480), Image.Resampling.NEAREST
        )

    def preview(self, path, seconds=0):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() == ".gif":
            frames = [self.image(seconds + i / 12) for i in range(24)]
            frames[0].save(
                path,
                save_all=True,
                append_images=frames[1:],
                duration=83,
                loop=0,
            )
        else:
            self.image(seconds).save(path)

    def preview_frames(self, directory, seconds=0, fps=60, duration=0):
        """Render numbered PNGs at fixed animation intervals until stopped."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        index = 0
        try:
            while not duration or index / fps < duration:
                path = directory / f"frame_{index:06d}.png"
                if path.exists():
                    raise FileExistsError(
                        f"refusing to overwrite {path}; choose an empty directory"
                    )
                frame = self.image(seconds + index / fps)
                with path.open("xb") as output:
                    try:
                        frame.save(output, format="PNG")
                    except BaseException:
                        output.close()
                        path.unlink(missing_ok=True)
                        raise
                print(f"Wrote {path}", flush=True)
                index += 1
        except KeyboardInterrupt:
            print(f"\nStopped after {index} frames.")
        return index


@dataclass(frozen=True)
class Frame:
    scene: PreparedScene
    seconds: float
    prepare_ms: float
    cpu_ms: float
    transfer: object
    visible_primitives: int


def prepare_frame(tunnel, seconds, base=None, generation=None):
    started = time.perf_counter()
    cpu = time.process_time()
    if tunnel.homogeneous:
        triangles, near_faces = tunnel.triangles(seconds, return_faces=True)
    else:
        triangles = tunnel.triangles(seconds)
        near_faces = {}
    visible = len(triangles)
    # Crossing 64 slots would force a streamed keyframe. Empty descriptors
    # retain five bin words per band; their zero area adds no renderer work.
    empty = Vertex(0, 0, 0.001)
    if tunnel.segments == 4:
        triangles.extend(
            Triangle(
                (empty, empty, empty),
                texture=None,
                color=0,
                cache_key=("tunnel-empty", i),
            )
            for i in range(max(0, 65 - visible))
        )
    removed = 0

    def build_records(quantized, scale):
        nonlocal removed
        if not near_faces:
            records = tuple(
                prepare_record(
                    p, guard_padding=GUARD_PADDING if t.guard_band else 0
                )
                for t, p in zip(triangles, quantized)
            )
            return records, tuple(t.cache_key for t in triangles), 0
        from homogeneous import encode_geometry, source_planes, copy_planes

        counts = Counter(
            tuple(t.cache_key[1:4])
            for t in triangles
            if t.cache_key[0] == "tunnel"
        )
        groups = {}
        for triangle, packed in zip(triangles, quantized):
            if triangle.cache_key[0] == "tunnel":
                groups.setdefault(tuple(triangle.cache_key[1:4]), []).append(
                    packed
                )
        records = []
        keys = []
        handled = set()
        failed = set()
        empty_record = None
        planes = {}
        for triangle, packed in zip(triangles, quantized):
            if triangle.cache_key[0] != "tunnel":
                descriptor = prepare_record(packed)
                empty_record = descriptor
                records.append(descriptor)
                keys.append(triangle.cache_key)
                continue
            key = tuple(triangle.cache_key[1:4])
            if key in handled:
                continue
            descriptor = prepare_record(
                packed,
                guard_padding=GUARD_PADDING if triangle.guard_band else 0,
            )
            if (
                key in near_faces
                and key not in planes
                and key not in failed
                and len({record[0] & 3 for record in groups[key]}) == 1
                and ((packed[0] & 3) in (1, 2)) == tunnel.gouraud
            ):
                try:
                    planes[key] = source_planes(
                        near_faces[key], descriptor, scale
                    )
                except (ValueError, OverflowError, ZeroDivisionError):
                    failed.add(key)
            if key in planes:
                descriptor = copy_planes(descriptor, planes[key])
            if (
                key in planes
                and counts[key] > 1
                and min(p[2] for p in near_faces[key])
                < NEAR
                <= max(p[2] for p in near_faces[key])
            ):
                try:
                    candidate = encode_geometry(
                        near_faces[key], descriptor, groups[key]
                    )
                except (ValueError, OverflowError, ZeroDivisionError):
                    pass
                else:
                    records.append(candidate)
                    keys.append(("homogeneous",) + key)
                    handled.add(key)
                    removed += counts[key] - 1
                    continue
            records.append(descriptor)
            keys.append(triangle.cache_key)
        if removed and tunnel.segments == 4:
            if empty_record is None:
                empty_record = prepare_scene(
                    [Triangle((empty, empty, empty), texture=None, color=0)],
                    config=tunnel.config,
                ).records[0]
            while len(records) < 65:
                keys.append(("homogeneous-empty", len(records)))
                records.append(empty_record)
        return (
            tuple(records),
            tuple(keys),
            FEATURE_HOMOGENEOUS if removed else 0,
        )

    scene = prepare_scene(
        triangles,
        tunnel.background,
        fog=tunnel.fog,
        fog_color=tunnel.fog_color,
        _record_builder=build_records,
        config=tunnel.config,
    )
    visible -= removed
    transfer = (
        None
        if generation is None
        else prepare_transfer(scene, base, generation)
    )
    return Frame(
        scene,
        seconds,
        (time.perf_counter() - started) * 1000,
        (time.process_time() - cpu) * 1000,
        transfer,
        visible,
    )


def init_worker(tunnel):
    global _tunnel
    _tunnel = tunnel


def worker_frame(seconds, base, generation):
    return prepare_frame(_tunnel, seconds, base, generation)


def print_profile(samples):
    avg = lambda key: statistics.mean(s.get(key, 0) for s in samples)
    print(
        f"Timing averages (ms): prepare {avg('prepare_ms'):.2f} "
        f"(CPU {avg('prepare_cpu_ms'):.2f}, pack {avg('pack_ms'):.2f}, "
        f"exposed wait {avg('prepare_wait_ms'):.2f}); "
        f"submit {avg('submit_ms'):.2f} (CPU {avg('submit_cpu_ms'):.2f}, "
        f"packet {avg('packet_ms'):.2f}, patch fallback {avg('encode_ms'):.2f}); "
        f"request wire {avg('wire_min_ms'):.2f}; write {avg('write_ms'):.2f}; "
        f"ACK wait {avg('ack_wait_ms'):.2f}; reads {avg('read_calls'):.1f}; TX {avg('tx_bytes'):.0f} B; "
        f"retries {avg('retries'):.2f}; transport {samples[-1].get('transport', 'stream')}"
    )


def benchmark(tunnel, fps=60):
    import json
    from slug_fixtures import budget_bound
    from vibe3d import pack_triangles

    base = None
    times = []
    sizes = []
    counts = []
    costs = []
    visible = []
    for i in range(720):
        seconds = i / fps
        frame = prepare_frame(tunnel, seconds, base, i)
        sizes.append(
            len(
                encode_packet(
                    FRAME_STREAM, i, transfer_payload(frame.transfer)
                )
            )
            + 1
        )
        times.append(frame.prepare_ms)
        counts.append(len(frame.scene.records))
        visible.append(frame.visible_primitives)
        costs.append(
            (
                budget_bound(
                    pack_triangles(
                        tunnel.triangles(seconds), config=tunnel.config
                    )
                ),
                seconds,
            )
        )
        base = frame.scene
    report = dict(
        frames=720,
        min_primitives=min(counts),
        max_primitives=max(counts),
        min_visible_primitives=min(visible),
        max_visible_primitives=max(visible),
        mean_prepare_ms=statistics.mean(times),
        max_prepare_ms=max(times),
        mean_steady_bytes=statistics.mean(sizes[1:]),
        max_steady_bytes=max(sizes[1:]),
        keyframe_bytes=sizes[0],
        worst_estimated_clocks=max(costs)[0],
        worst_seconds=max(costs)[1],
        speed=tunnel.speed,
        segments=tunnel.segments,
        sample_fps=fps,
        homogeneous=tunnel.homogeneous,
        excludes="USB and FPGA ACK scheduling; budget estimates clipped triangles, not homogeneous descriptors or RTL timing",
    )
    out = Path("build/tunnel")
    out.mkdir(parents=True, exist_ok=True)
    # Keep dense/adaptive-cadence runs separate from the documented default.
    name = (
        "benchmark.json"
        if tunnel.segments == CELLS and fps == 60
        else f"benchmark-{tunnel.segments}-{fps:g}fps.json"
    )
    (out / name).write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"720 frames / {720 / fps:g} seconds at {fps:g} FPS; {min(visible)}–{max(visible)} visible triangles; "
        f"{min(counts)}–{max(counts)} descriptor slots"
    )
    print(
        f"Preparation + patch: mean {statistics.mean(times):.2f} ms; max {max(times):.2f} ms"
    )
    print(
        f"Steady stream: mean {statistics.mean(sizes[1:]):.0f} B; max {max(sizes[1:])} B; "
        f"mean wire {statistics.mean(sizes[1:]) / 300:.2f} ms at 3 Mbaud; keyframe {sizes[0]} B"
    )
    print(
        f"Estimated peak {max(costs)[0]} clocks at {max(costs)[1]:.3f}s; "
        "clipped-triangle estimate; excludes USB and actual FPGA/VBlank scheduling."
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    add_aspect_argument(p)
    p.add_argument("--port")
    p.add_argument("--baud", type=int, default=BAUD)
    p.add_argument("--fps", type=float, default=60)
    p.add_argument(
        "--duration",
        type=float,
        default=0,
        help="seconds; zero runs until Ctrl-C",
    )
    p.add_argument(
        "--seconds",
        type=float,
        default=0,
        help="starting animation time / preview pose",
    )
    p.add_argument(
        "--speed",
        type=float,
        default=SPEED,
        help="forward speed in world units/second",
    )
    p.add_argument(
        "--rotate",
        "--rotation-speed",
        nargs="?",
        const=30.0,
        default=0.0,
        type=float,
        metavar="DEG_PER_SEC",
        help="rotate the view around the flight direction (default: 30 degrees/second when enabled; negative reverses)",
    )
    p.add_argument(
        "--segments",
        type=int,
        choices=(3, 4),
        default=CELLS,
        help="3: faster mesh (default); 4: denser mesh, requires 80 slots",
    )
    p.add_argument(
        "--guard-band",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="keep safely representable off-screen triangles intact (default)",
    )
    p.add_argument(
        "--homogeneous",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="experiment with homogeneous edges (may cause texture or lighting shimmer)",
    )
    p.add_argument(
        "--fog",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="enable distance fog (default); use --no-fog to disable",
    )
    p.add_argument(
        "--solid", action="store_true", help="use solid grey tunnel walls"
    )
    p.add_argument(
        "--gouraud",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="interpolate vertex lighting (default); --no-gouraud uses flat lighting",
    )
    p.add_argument(
        "--fog-color",
        type=parse_background,
        default=None,
        help="fog colour name or #RRGGBB (default: background colour)",
    )
    p.add_argument(
        "--background",
        type=parse_background,
        default=BACKGROUND,
        metavar="COLOR",
        help="background colour name or #RRGGBB (default: black)",
    )
    p.add_argument("--profile", action="store_true")
    p.add_argument(
        "--gpu-config",
        choices=("80", "106"),
        help="offline preset; live connections auto-detect",
    )
    p.add_argument("--transport", choices=("auto", "stream"), default="auto")
    p.add_argument(
        "--preview",
        type=Path,
        help="save a still image, or a two-second .gif, without a board",
    )
    p.add_argument(
        "--frames",
        type=Path,
        metavar="DIRECTORY",
        help="render numbered PNGs without a board until Ctrl-C",
    )
    p.add_argument(
        "--verilator",
        action="store_true",
        help="with --frames, capture simulated FPGA scanout instead of software previews",
    )
    p.add_argument(
        "--rtl-phase",
        type=int,
        choices=range(15),
        default=7,
        help="relative simulated pixel/render clock phase (0–14; default: 7)",
    )
    p.add_argument(
        "--rtl-capture",
        choices=("video", "scene"),
        default="video",
        help="capture every simulated refresh (default) or one image per submitted scene",
    )
    p.add_argument(
        "--benchmark",
        action="store_true",
        help="profile 720 host frames without a board",
    )
    args = p.parse_args(argv)
    if (
        not math.isfinite(args.fps)
        or args.fps <= 0
        or args.baud <= 0
        or not math.isfinite(args.duration)
        or args.duration < 0
        or not math.isfinite(args.seconds)
    ):
        p.error(
            "require positive baud/fps, finite seconds and finite duration >=0"
        )
    if args.frames is not None and (
        args.preview is not None or args.benchmark
    ):
        p.error("--frames cannot be combined with --preview or --benchmark")
    if args.verilator and args.frames is None:
        p.error("--verilator requires --frames")
    if args.verilator and args.baud != BAUD:
        p.error("Verilator capture uses 3 Mbaud frame-stream transport")
    try:
        tunnel = Tunnel(
            args.speed,
            args.segments,
            fog=args.fog,
            guard_band=args.guard_band,
            homogeneous=args.homogeneous,
            solid=args.solid,
            gouraud=args.gouraud,
            background=args.background,
            fog_color=args.fog_color,
            config=gpu_config(args.gpu_config or 80),
            aspect=args.aspect,
            rotation_speed=args.rotate,
        )
    except ValueError as error:
        p.error(str(error))
    if args.preview:
        tunnel.preview(args.preview, args.seconds)
        print(f"Wrote {args.preview}")
        return
    if args.frames is not None:
        try:
            if args.verilator:
                from tunnel_verilator import render_frames

                render_frames(
                    tunnel,
                    args.frames,
                    args.seconds,
                    args.fps,
                    args.duration,
                    args.rtl_phase,
                    args.rtl_capture,
                )
            else:
                tunnel.preview_frames(
                    args.frames, args.seconds, args.fps, args.duration
                )
        except (FileExistsError, RuntimeError) as error:
            p.error(str(error))
        return
    if args.benchmark:
        benchmark(tunnel, args.fps)
        return
    with Client(args.port, args.baud, transport=args.transport) as client:
        if args.gpu_config and gpu_config(args.gpu_config) != client.config:
            raise ValueError("GPU preset does not match FPGA")
        tunnel.config = client.config
        if tunnel.homogeneous and (
            client.transport_name != "stream"
            or not client.get_features() & FEATURE_HOMOGENEOUS
        ):
            tunnel.homogeneous = False
            print("Homogeneous edges unavailable; using clipped triangles.")
        first = prepare_frame(tunnel, args.seconds)
        required = 80 if tunnel.segments == 4 else 64
        if client.primitive_limit < required:
            raise RuntimeError(
                f"Tunnel clipping requires a {required}-primitive bitstream; rebuild/program the FPGA"
            )
        if (
            client.get_features() & first.scene.features
            != first.scene.features
        ):
            raise RuntimeError(
                "Tunnel requires atlas wrapping and Gouraud lighting; update the FPGA bitstream"
            )
        print(
            "Connected:",
            client.capabilities,
            "GPU preset:",
            client.config.capacity,
            "transport:",
            client.transport_name,
            "homogeneous edges:",
            "on" if tunnel.homogeneous else "off",
        )
        if args.profile:
            port = getattr(getattr(client, "serial", None), "port", args.port)
            latency = usb_latency_timer(port)
            if latency is not None:
                print(
                    f"USB serial latency timer: {latency} ms (driver setting; read only)"
                )
        if not tunnel.solid:
            client.upload_atlas(*tunnel.atlas(tunnel.config.atlas_height))
        initial = client.status()
        stream = client.transport_name == "stream"
        if args.profile:
            print(
                f"Peak before first tunnel frame: {initial['measured_max']}/2000 clocks "
                "(since FPGA reset; the demo does not clear this counter)"
            )
        start = last = time.monotonic()
        frames = 0
        pending = None
        samples = []
        period = 1 / args.fps
        with ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=init_worker,
            initargs=(tunnel,),
        ) as worker:
            try:
                while (
                    not args.duration
                    or time.monotonic() - start < args.duration
                ):
                    tick = time.monotonic()
                    waiting = time.perf_counter()
                    base, generation = (
                        client.stream_context() if stream else (None, None)
                    )
                    expected = (generation + 1) & 65535 if stream else None
                    if pending is None:
                        pending = worker.submit(
                            worker_frame,
                            tick - start + args.seconds,
                            base,
                            generation,
                        )
                    frame = pending.result()
                    pending = worker.submit(
                        worker_frame,
                        time.monotonic() - start + period + args.seconds,
                        frame.scene if stream else None,
                        expected,
                    )
                    wait_ms = (time.perf_counter() - waiting) * 1000
                    result = client.present_prepared(
                        frame.scene, frame.transfer
                    )
                    if stream and result["generation"] != expected:
                        pending.cancel()
                        pending = None
                    if not uses_ack_pacing(args.fps, stream):
                        time.sleep(max(0, period - (time.monotonic() - tick)))
                    if args.profile:
                        samples.append(
                            dict(
                                client.last_profile,
                                prepare_ms=frame.prepare_ms,
                                prepare_cpu_ms=frame.cpu_ms,
                                prepare_wait_ms=wait_ms,
                            )
                        )
                    frames += 1
                    if time.monotonic() - last >= 2:
                        status = client.status()
                        now = time.monotonic()
                        print(
                            f"{frames / (now - last):.1f} scene updates/s; {frame.visible_primitives} visible triangles; "
                            f"{len(frame.scene.records)} slots; "
                            f"measured peak {status['measured_max']}/2000 clocks (since reset); HDMI 60 Hz"
                        )
                        if samples:
                            print_profile(samples)
                            samples.clear()
                        print(
                            "Protocol errors since start:",
                            (
                                status["protocol_errors"]
                                - initial["protocol_errors"]
                            )
                            & 65535,
                        )
                        if status.get("scanline_clipped"):
                            print("Scanline clipping observed since reset")
                        frames = 0
                        last = now
            except KeyboardInterrupt:
                if pending is not None:
                    pending.cancel()
        if samples:
            print_profile(samples)
        final = client.status()
        print("Final status:", final)
        print(
            "Protocol errors during run:",
            (final["protocol_errors"] - initial["protocol_errors"]) & 65535,
        )


if __name__ == "__main__":
    main()
