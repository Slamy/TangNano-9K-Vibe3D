#!/usr/bin/env python3
"""Animated solid objects casting host-projected shadows on a floor."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import math
import multiprocessing
from pathlib import Path
import time
import numpy as np

from demo_timing import uses_ack_pacing
from display_aspect import (
    add_aspect_argument,
    horizontal_factor,
    preview_width,
)
from frame_codec import prepare_transfer
from clipping import clip_polygon
from triangles_demo import print_profile
from vibe3d import (
    BAUD,
    RENDER_WIDTH,
    Client,
    Triangle,
    Vertex,
    GPU_80,
    gpu_config,
    pack_triangles,
    prepare_scene,
)

BACKGROUND = 0x0843
FLOOR = 0xB596
SHADOW = 0x4228
LIGHT_COLOR = 0xFFE9
PERIOD = 12.0
FLOOR_HALF = 6.6
SHADOW_HEIGHT = 0.008
CAMERA = np.array([0.0, 5.0, 16.0])
CAMERA_TARGET = np.array([0.0, 1.0, 0.0])
CAMERA_TOWARD = (CAMERA - CAMERA_TARGET) / np.linalg.norm(
    CAMERA - CAMERA_TARGET
)
CAMERA_UP = np.array([0.0, CAMERA_TOWARD[2], -CAMERA_TOWARD[1]])
# Outward-facing quad corners of a cube.
FACES = (
    (0, 1, 3, 2),
    (4, 6, 7, 5),
    (0, 4, 5, 1),
    (2, 3, 7, 6),
    (0, 2, 6, 4),
    (1, 5, 7, 3),
)
CORNERS = np.array(
    [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], dtype=float
)
PYRAMID_CORNERS = np.array(
    [(-1, -1, -1), (1, -1, -1), (1, -1, 1), (-1, -1, 1), (0, 1.4, 0)],
    dtype=float,
)
PYRAMID_FACES = ((0, 1, 2, 3), (0, 4, 1), (1, 4, 2), (2, 4, 3), (3, 4, 0))
MESHES = ((CORNERS, FACES), (PYRAMID_CORNERS, PYRAMID_FACES))


def light_position(seconds):
    a = 2 * math.pi * (seconds % PERIOD) / PERIOD
    return np.array([3.0 * math.cos(a), 5.0, 3.0 * math.sin(a)])


def project_shadow(points, light):
    """Project rays from the point light through each vertex onto the floor."""
    points = np.asarray(points, dtype=float)
    if np.any(points[:, 1] >= light[1]):
        raise ValueError("shadow caster must be below the light")
    return light + (points - light) * (
        (light[1] - SHADOW_HEIGHT) / (light[1] - points[:, 1:2])
    )


def hull(points):
    # Each object is convex, so its hull avoids overlapping shadow faces.
    p = sorted(set((float(x), float(z)) for x, _, z in points))

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def half(seq):
        out = []
        for v in seq:
            while len(out) >= 2 and cross(out[-2], out[-1], v) <= 0:
                out.pop()
            out.append(v)
        return out

    return half(p)[:-1] + half(reversed(p))[:-1]


def object_vertices(seconds, index):
    a = seconds * (0.7 if index == 0 else -0.9) + index
    b = 0.36 * math.sin(seconds * 0.75 + index)
    ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
    rot = np.array([[ca, 0, sa], [0, 1, 0], [-sa, 0, ca]]) @ np.array(
        [[cb, -sb, 0], [sb, cb, 0], [0, 0, 1]]
    )
    center = np.array(
        [
            -1.45 if index == 0 else 1.45,
            1.35 + 0.24 * math.sin(seconds * 1.1 + index),
            0.0,
        ]
    )
    return MESHES[index][0] * 0.58 @ rot.T + center


class ShadowScene:
    def __init__(self, config=GPU_80, aspect="4:3"):
        self.config = gpu_config(config)
        self.aspect = aspect
        self.x_factor = horizontal_factor(aspect)

    def vertex(self, point):
        relative = np.asarray(point) - CAMERA_TARGET
        depth = (
            np.linalg.norm(CAMERA - CAMERA_TARGET) - relative @ CAMERA_TOWARD
        )
        return Vertex(
            (320 + 540 * self.x_factor * relative[0] / depth)
            * RENDER_WIDTH
            / 640,
            240 - 540 * (relative @ CAMERA_UP) / depth,
            1 / depth,
        )

    def triangles(self, seconds):
        if not math.isfinite(seconds):
            raise ValueError("seconds must be finite")
        light = light_position(seconds)
        objects = []
        shadows = []

        def append_clipped(output, points, color, key, gain=1.0):
            polygon = [(v.x, v.y, v.inv_z) for v in map(self.vertex, points)]
            for boundary in (
                lambda p: p[0],
                lambda p: RENDER_WIDTH - p[0],
                lambda p: p[1],
                lambda p: 480 - p[1],
            ):
                if polygon:
                    polygon = clip_polygon(polygon, boundary)
            for i in range(1, len(polygon) - 1):
                output.append(
                    Triangle(
                        tuple(
                            Vertex(*p)
                            for p in (polygon[0], polygon[i], polygon[i + 1])
                        ),
                        texture=None,
                        color=color,
                        light=gain,
                        cache_key=(*key, i - 1),
                    )
                )

        for obj, color in enumerate((0xFD20, 0x3DFF)):
            points = object_vertices(seconds, obj)
            for i, face in enumerate(MESHES[obj][1]):
                a, b, c = (points[j] for j in face[:3])
                normal = np.cross(b - a, c - a)
                normal /= np.linalg.norm(normal)
                center = np.mean(points[list(face)], axis=0)
                if np.dot(normal, CAMERA - center) <= 0:
                    continue
                light_vector = light - center
                light_vector /= np.linalg.norm(light_vector)
                gain = 0.25 + 0.75 * max(0.0, float(normal @ light_vector))
                for j in range(1, len(face) - 1):
                    append_clipped(
                        objects,
                        [points[face[k]] for k in (0, j, j + 1)],
                        color,
                        ("object", obj, i, j - 1),
                        gain,
                    )
            ring = hull(project_shadow(points, light))
            for boundary in (
                lambda p: p[0] + FLOOR_HALF,
                lambda p: FLOOR_HALF - p[0],
                lambda p: p[1] + FLOOR_HALF,
                lambda p: FLOOR_HALF - p[1],
            ):
                if ring:
                    ring = clip_polygon(ring, boundary)
            for j in range(1, len(ring) - 1):
                p = [
                    (x, SHADOW_HEIGHT, z)
                    for x, z in (ring[0], ring[j], ring[j + 1])
                ]
                append_clipped(shadows, p, SHADOW, ("shadow", obj, j))
        f = FLOOR_HALF
        floor = [(-f, 0.0, -f), (f, 0.0, -f), (f, 0.0, f), (-f, 0.0, f)]
        ground = []
        for i, face in enumerate(((0, 1, 2), (0, 2, 3))):
            append_clipped(
                ground, [floor[k] for k in face], FLOOR, ("floor", i)
            )
        # A camera-facing diamond marks the actual light position, with full
        # brightness and ordinary depth testing. It does not cast a shadow.
        marker = []
        r = 0.18
        right = np.array([1.0, 0.0, 0.0])
        diamond = [
            light + CAMERA_UP * r,
            light + right * r,
            light - CAMERA_UP * r,
            light - right * r,
        ]
        for i, face in enumerate(((0, 1, 2), (0, 2, 3))):
            append_clipped(
                marker, [diamond[k] for k in face], LIGHT_COLOR, ("light", i)
            )
        return marker + objects + shadows + ground

    def preview(self, path, seconds=0):
        from PIL import Image
        from serial_fixtures import raster

        pixels = raster(
            pack_triangles(self.triangles(seconds), config=self.config),
            BACKGROUND,
        )
        rgb = np.stack(
            (
                (pixels >> 11) * 255 // 31,
                ((pixels >> 5) & 63) * 255 // 63,
                (pixels & 31) * 255 // 31,
            ),
            axis=-1,
        ).astype("uint8")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(rgb).resize(
            (preview_width(self.aspect), 480), Image.Resampling.NEAREST
        ).save(path)


def prepare_frame(
    seconds, base=None, generation=None, config=GPU_80, aspect="4:3"
):
    start = time.perf_counter()
    cpu = time.process_time()
    model = ShadowScene(config, aspect)
    scene = prepare_scene(
        model.triangles(seconds), BACKGROUND, config=model.config
    )
    transfer = (
        None
        if generation is None
        else prepare_transfer(scene, base, generation)
    )
    return (
        scene,
        transfer,
        (time.perf_counter() - start) * 1000,
        (time.process_time() - cpu) * 1000,
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    add_aspect_argument(p)
    p.add_argument("--port")
    p.add_argument("--baud", type=int, default=BAUD)
    p.add_argument("--fps", type=float, default=60)
    p.add_argument("--duration", type=float, default=0)
    p.add_argument("--seconds", type=float, default=0)
    p.add_argument("--profile", action="store_true")
    p.add_argument("--gpu-config", choices=("80", "106"))
    p.add_argument("--preview", type=Path)
    args = p.parse_args(argv)
    if (
        args.baud <= 0
        or not math.isfinite(args.fps)
        or args.fps <= 0
        or not math.isfinite(args.duration)
        or args.duration < 0
        or not math.isfinite(args.seconds)
    ):
        p.error(
            "require positive baud/fps, finite seconds and finite duration >= 0"
        )
    if args.preview:
        ShadowScene(gpu_config(args.gpu_config or 80), args.aspect).preview(
            args.preview, args.seconds
        )
        print(f"Wrote {args.preview}")
        return
    with Client(args.port, args.baud) as client:
        config = client.config
        if args.gpu_config and gpu_config(args.gpu_config) != config:
            raise ValueError("GPU preset does not match FPGA")
        first = prepare_frame(args.seconds, config=config, aspect=args.aspect)[
            0
        ]
        if client.get_features() & first.features != first.features:
            raise RuntimeError("FPGA lacks features required by this demo")
        print(
            "Connected:",
            client.capabilities,
            "GPU preset:",
            config.capacity,
            "transport:",
            client.transport_name,
        )
        initial = client.status()
        start = last = time.monotonic()
        frames = 0
        pending = None
        samples = []
        period = 1 / args.fps
        with ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        ) as worker:
            try:
                while (
                    not args.duration
                    or time.monotonic() - start < args.duration
                ):
                    tick = time.monotonic()
                    waiting = time.perf_counter()
                    base, generation = client.stream_context()
                    expected = (generation + 1) & 65535
                    if pending is None:
                        pending = worker.submit(
                            prepare_frame,
                            tick - start + args.seconds,
                            base,
                            generation,
                            config,
                            args.aspect,
                        )
                    scene, transfer, elapsed, cpu = pending.result()
                    pending = worker.submit(
                        prepare_frame,
                        time.monotonic() - start + period + args.seconds,
                        scene,
                        expected,
                        config,
                        args.aspect,
                    )
                    wait_ms = (time.perf_counter() - waiting) * 1000
                    result = client.present_prepared(scene, transfer)
                    if result["generation"] != expected:
                        pending.cancel()
                        pending = None
                    if not uses_ack_pacing(args.fps, True):
                        time.sleep(max(0, period - (time.monotonic() - tick)))
                    if args.profile:
                        samples.append(
                            dict(
                                client.last_profile,
                                prepare_ms=elapsed,
                                prepare_cpu_ms=cpu,
                                prepare_wait_ms=wait_ms,
                            )
                        )
                    frames += 1
                    if time.monotonic() - last >= 2:
                        status = client.status()
                        now = time.monotonic()
                        print(
                            f"{frames / (now - last):.1f} scene updates/s; {len(scene.records)} primitives; measured peak {status['measured_max']}/2000 clocks (since reset); HDMI 60 Hz"
                        )
                        if samples:
                            print_profile(samples)
                            samples.clear()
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
