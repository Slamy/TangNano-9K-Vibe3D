#!/usr/bin/env python3
"""64-triangle Gouraud landscape, streamed to the existing Tang Nano bitstream."""

import argparse
from demo_timing import uses_ack_pacing
from display_aspect import (
    add_aspect_argument,
    horizontal_factor,
    preview_width,
)
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import math
import multiprocessing
from pathlib import Path
import statistics
import struct
import time

from frame_codec import prepare_transfer, transfer_payload
from vibe3d import (
    BAUD,
    RENDER_WIDTH,
    Client,
    DeviceError,
    PreparedScene,
    Triangle,
    Vertex,
    encode_packet,
    FRAME_STREAM,
    prepare_scene,
    GPU_80,
    gpu_config,
)

PERIOD = 12.0
BACKGROUND = 0x0843
DEFAULT_SCALE = 1.0
SOLID_COLOR = 0x6FED


def unit(v):
    length = math.sqrt(sum(x * x for x in v))
    return tuple(x / length for x in v)


def surface(x, z, seconds):
    """Height and analytic derivatives; bounds are |h|<=.5, |hz|<=.64."""
    phase = 2 * math.pi * (seconds % PERIOD) / PERIOD
    a = 0.9 * x + 1.1 * z - phase
    b = 1.7 * z + 2 * phase
    return (
        0.35 * math.sin(a) + 0.15 * math.sin(b),
        0.315 * math.cos(a),
        0.385 * math.cos(a) + 0.255 * math.cos(b),
    )


class Terrain:
    def __init__(
        self,
        solid=False,
        shading="gouraud",
        scale=DEFAULT_SCALE,
        vertex_colors=False,
        columns=8,
        config=GPU_80,
        aspect="4:3",
    ):
        if columns not in (8, 10):
            raise ValueError(
                "columns must be 8 (64 triangles) or 10 (80 triangles)"
            )
        self.aspect = aspect
        self.x_factor = horizontal_factor(aspect)
        self.columns = columns
        if shading not in ("flat", "gouraud"):
            raise ValueError("invalid shading")
        if not math.isfinite(scale) or not 0 < scale <= 1:
            raise ValueError("scale must be in (0,1]")
        if vertex_colors and (solid or shading != "gouraud"):
            raise ValueError(
                "vertex colors require Gouraud shading and cannot combine with --solid"
            )
        self.vertex_colors = vertex_colors
        self.set_config(config)
        self.solid = solid
        self.shading = shading
        self.scale = scale
        self.grid = tuple(
            (-4 + 8 * i / columns, j * 1.5 - 3)
            for j in range(5)
            for i in range(columns + 1)
        )
        self.faces = tuple(
            face
            for j in range(4)
            for i in range(columns)
            for a in (j * (columns + 1) + i,)
            for face in (
                (a, a + 1, a + columns + 2),
                (a, a + columns + 2, a + columns + 1),
            )
        )
        # Eye=(0,10,9), looking at the origin. Frame the complete height
        # envelope once, so animation never clips or changes triangle count.
        envelope = [
            self.camera(x, h, z)
            for x in (-4, 4)
            for h in (-0.5, 0.5)
            for z in (-3, 3)
        ]
        xs = [x / depth for x, y, depth in envelope]
        ys = [y / depth for x, y, depth in envelope]
        self.center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        # Fit in HDMI display pixels; the optional 256-sample mode repeats X
        # samples and must retain the same projected aspect ratio.
        self.focal = (
            min(576 / (max(xs) - min(xs)), 416 / (max(ys) - min(ys))) * scale
        )

    def set_config(self, config):
        self.config = gpu_config(config)
        self.colors = (
            struct.unpack("<256H", self.atlas(self.config.atlas_height)[1])
            if self.vertex_colors
            else None
        )

    @staticmethod
    def camera(x, h, z):
        radius = math.sqrt(181)
        return x, (9 * h - 10 * z) / radius, radius - (10 * h + 9 * z) / radius

    @staticmethod
    def light_direction(seconds):
        angle = 2 * math.pi * (seconds % 6) / 6
        return unit((math.cos(angle), 0.65, math.sin(angle)))

    def triangles(self, seconds):
        if not math.isfinite(seconds):
            raise ValueError("seconds must be finite")
        light = self.light_direction(seconds)
        points = []
        vertices = []
        for x, z in self.grid:
            h, hx, hz = surface(x, z, seconds)
            normal = unit((-hx, 1, -hz))
            gain = 0.18 + 0.82 * max(
                0, sum(n * l for n, l in zip(normal, light))
            )
            cx, cy, depth = self.camera(x, h, z)
            points.append((x, h, z))
            # A row-colour atlas makes height continuous across shared edges.
            v = (
                0.5 + (h + 0.5) * (self.config.atlas_height - 1)
            ) / self.config.atlas_height
            vertices.append(
                Vertex(
                    (
                        320
                        + self.x_factor
                        * self.focal
                        * (cx / depth - self.center[0])
                    )
                    * RENDER_WIDTH
                    / 640,
                    240 - self.focal * (cy / depth - self.center[1]),
                    1 / depth,
                    0.5,
                    v,
                    gain,
                    self.colors[
                        max(
                            0,
                            min(
                                self.config.atlas_height - 1,
                                round(
                                    (h + 0.5) * (self.config.atlas_height - 1)
                                ),
                            ),
                        )
                    ]
                    if self.vertex_colors
                    else None,
                )
            )
        triangles = []
        for index, face in enumerate(self.faces):
            gain = 1.0
            if self.shading == "flat":
                a, b, c = (points[i] for i in face)
                u = tuple(c[i] - a[i] for i in range(3))
                v = tuple(b[i] - a[i] for i in range(3))
                normal = unit(
                    (
                        u[1] * v[2] - u[2] * v[1],
                        u[2] * v[0] - u[0] * v[2],
                        u[0] * v[1] - u[1] * v[0],
                    )
                )
                gain = 0.18 + 0.82 * max(
                    0, sum(n * l for n, l in zip(normal, light))
                )
            triangles.append(
                Triangle(
                    tuple(vertices[i] for i in face),
                    texture=None if self.solid or self.vertex_colors else 0,
                    color=SOLID_COLOR,
                    light=gain,
                    gouraud=self.shading == "gouraud",
                    cache_key=("terrain", index),
                )
            )
        return triangles

    @staticmethod
    def atlas(height=160):
        stops = (
            (0, (12, 48, 75)),
            (0.35, (15, 100, 95)),
            (0.65, (93, 172, 78)),
            (1, (236, 202, 105)),
        )
        colors = []
        for row in range(height):
            t = row / (height - 1)
            for (lo, a), (hi, b) in zip(stops, stops[1:]):
                if t <= hi:
                    rgb = [
                        round(x + (y - x) * (t - lo) / (hi - lo))
                        for x, y in zip(a, b)
                    ]
                    colors.append(
                        ((rgb[0] >> 3) << 11)
                        | ((rgb[1] >> 2) << 5)
                        | (rgb[2] >> 3)
                    )
                    break
        return b"".join(
            bytes([row]) * 128 for row in range(height)
        ), struct.pack("<256H", *(colors + [0] * (256 - height)))

    def preview(self, path, seconds=0, dither=True):
        import numpy as np
        from PIL import Image
        import serial_fixtures as reference
        from atlas import decode
        from vibe3d import pack_triangles

        reference.ATLAS = decode(
            *self.atlas(self.config.atlas_height),
            height=self.config.atlas_height,
        )
        pixels = reference.raster(
            pack_triangles(self.triangles(seconds), config=self.config),
            BACKGROUND,
            dither=dither,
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


@dataclass(frozen=True)
class Frame:
    scene: PreparedScene
    seconds: float
    prepare_ms: float
    cpu_ms: float
    transfer: object


def prepare_frame(terrain, seconds, base=None, generation=None):
    started = time.perf_counter()
    cpu = time.process_time()
    scene = prepare_scene(
        terrain.triangles(seconds), BACKGROUND, config=terrain.config
    )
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
    )


def init_worker(terrain):
    global _terrain
    _terrain = terrain


def worker_frame(seconds, base, generation):
    return prepare_frame(_terrain, seconds, base, generation)


def print_profile(samples):
    avg = lambda k: statistics.mean(s.get(k, 0) for s in samples)
    print(
        f"Timing averages (ms): prepare {avg('prepare_ms'):.2f} (CPU {avg('prepare_cpu_ms'):.2f}, "
        f"pack {avg('pack_ms'):.2f}, exposed wait {avg('prepare_wait_ms'):.2f}); "
        f"submit {avg('submit_ms'):.2f}; request wire {avg('wire_min_ms'):.2f}; "
        f"write {avg('write_ms'):.2f}; ACK wait {avg('ack_wait_ms'):.2f}; "
        f"TX {avg('tx_bytes'):.0f} B; retries {avg('retries'):.2f}"
    )


def benchmark(terrain):
    base = None
    samples = []
    sizes = []
    for i in range(720):
        frame = prepare_frame(terrain, i / 60, base, i)
        sizes.append(
            len(
                encode_packet(
                    FRAME_STREAM, i, transfer_payload(frame.transfer)
                )
            )
            + 1
        )
        samples.append(frame.prepare_ms)
        base = frame.scene
    steady = sorted(sizes[1:])
    print(
        f"720 frames; exactly {len(base.records)} primitives/frame; 12-second loop at 60 FPS"
    )
    print(
        f"Preparation + patch: mean {statistics.mean(samples):.2f} ms; max {max(samples):.2f} ms"
    )
    print(
        f"Steady stream: mean {statistics.mean(steady):.0f} B; p95 {steady[int(0.95 * (len(steady) - 1))]} B; max {max(steady)} B"
    )
    print(
        f"Request wire at 3 Mbaud: mean {statistics.mean(steady) / 300:.2f} ms; max {max(steady) / 300:.2f} ms; keyframe {sizes[0]} B"
    )
    print(
        "Excludes USB, ACK and FPGA validation/VBlank; board rate requires a live measurement."
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    add_aspect_argument(p)
    p.add_argument(
        "--columns",
        type=int,
        choices=(8, 10),
        default=8,
        help="8 columns = 64 triangles; 10 columns = 80",
    )
    p.add_argument("--port")
    p.add_argument("--baud", type=int, default=BAUD)
    p.add_argument("--fps", type=float, default=60)
    p.add_argument("--duration", type=float, default=0)
    p.add_argument("--profile", action="store_true")
    p.add_argument("--preview", type=Path)
    p.add_argument(
        "--gpu-config",
        choices=("80", "106"),
        help="offline preset; live connections auto-detect",
    )
    p.add_argument("--seconds", type=float, default=0)
    p.add_argument("--solid", action="store_true")
    p.add_argument(
        "--vertex-colors",
        action="store_true",
        help="untextured RGB vertex gradients; requires the vertex-colour bitstream",
    )
    p.add_argument("--shading", choices=("gouraud", "flat"), default="gouraud")
    p.add_argument(
        "--scale",
        type=float,
        default=DEFAULT_SCALE,
        help="fixed framing scale in (0,1]; geometry count is unchanged",
    )
    p.add_argument(
        "--preview-no-dither",
        action="store_true",
        help="show the undithered comparison; requires --preview",
    )
    p.add_argument(
        "--benchmark",
        action="store_true",
        help="profile a full animation loop without a board",
    )
    args = p.parse_args(argv)
    if (
        not math.isfinite(args.fps)
        or args.fps <= 0
        or not math.isfinite(args.duration)
        or args.duration < 0
        or not math.isfinite(args.seconds)
        or args.baud <= 0
    ):
        p.error(
            "require positive baud/fps, finite seconds and finite duration >=0"
        )
    try:
        terrain = Terrain(
            args.solid,
            args.shading,
            args.scale,
            args.vertex_colors,
            args.columns,
            aspect=args.aspect,
        )
    except ValueError as error:
        p.error(str(error))
    terrain.set_config(gpu_config(args.gpu_config or 80))
    if args.preview_no_dither and not args.preview:
        p.error("--preview-no-dither requires --preview")
    if args.preview:
        terrain.preview(args.preview, args.seconds, not args.preview_no_dither)
        print(f"Wrote {args.preview}")
        return
    if args.benchmark:
        benchmark(terrain)
        return
    with Client(args.port, args.baud) as client:
        if args.gpu_config and gpu_config(args.gpu_config) != client.config:
            raise ValueError("GPU preset does not match FPGA")
        terrain.set_config(client.config)
        # Check material/shading support before uploading the atlas.
        first = prepare_frame(terrain, args.seconds)
        if (
            client.get_features() & first.scene.features
            != first.scene.features
        ):
            raise RuntimeError(
                "Terrain requires prepared materials, atlas and selected shading support; update the FPGA bitstream"
            )
        print(
            "Connected:",
            client.capabilities,
            "GPU preset:",
            client.config.capacity,
            "transport:",
            client.transport_name,
        )
        if not terrain.solid and not terrain.vertex_colors:
            client.upload_atlas(*terrain.atlas(terrain.config.atlas_height))
        initial = client.status()
        stream = client.transport_name == "stream"
        start = last = time.monotonic()
        frames = 0
        pending = None
        samples = []
        period = 1 / args.fps
        # Spawn keeps preparation independent of serial I/O and avoids passing
        # an open serial handle to the worker. Retain only one future.
        with ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=init_worker,
            initargs=(terrain,),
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
                    try:
                        result = client.present_prepared(
                            frame.scene, frame.transfer
                        )
                    except DeviceError as error:
                        if error.status != 6:
                            raise
                        raise RuntimeError(
                            f"{error}; All triangles retained. Try --scale {terrain.scale * 0.95:.3f}"
                        ) from error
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
                            f"{frames / (now - last):.1f} scene updates/s; {len(frame.scene.records)} primitives; "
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
