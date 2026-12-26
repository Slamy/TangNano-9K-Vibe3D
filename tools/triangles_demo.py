#!/usr/bin/env python3
"""Eighty independently rotating, vertex-coloured triangles."""

import argparse
import colorsys
from concurrent.futures import ProcessPoolExecutor
import math
import multiprocessing
from pathlib import Path
import statistics
import time

from demo_timing import uses_ack_pacing
from display_aspect import (
    add_aspect_argument,
    horizontal_factor,
    preview_width,
)
from frame_codec import prepare_transfer, transfer_payload
from vibe3d import (
    BAUD,
    RENDER_WIDTH,
    FEATURE_STREAM,
    FEATURE_VERTEX_COLOR,
    FEATURE_PREPARED,
    FEATURE_ATLAS,
    FEATURE_MATERIAL,
    FEATURE_GOURAUD,
    FEATURE_PRIMITIVES_80,
    FRAME_STREAM,
    Client,
    Triangle,
    Vertex,
    encode_packet,
    pack_triangles,
    prepare_scene,
    GPU_80,
    gpu_config,
)

COUNT = 80
PERIOD = 12.0
BACKGROUND = 0x0843


def rgb565(hue):
    r, g, b = colorsys.hsv_to_rgb(hue % 1.0, 0.85, 1.0)
    return (round(r * 31) << 11) | (round(g * 63) << 5) | round(b * 31)


class RotatingTriangles:
    def __init__(self, config=GPU_80, aspect="4:3"):
        self.config = gpu_config(config)
        self.aspect = aspect
        self.x_factor = horizontal_factor(aspect)

    def triangles(self, seconds):
        if not math.isfinite(seconds):
            raise ValueError("seconds must be finite")
        phase = 2 * math.pi * (seconds % PERIOD) / PERIOD
        triangles = []
        for i in range(self.config.capacity):
            columns = 10 if self.config.capacity == 80 else 14
            radius = 22 if columns == 10 else 17
            col, row = i % columns, i // columns
            cx, cy = (col + 0.5) * 640 / columns, 30 + row * 60
            # Integer multiples give a repeatable 12-second loop. Both
            # directions and different phases make each triangle distinct.
            speed = (1 + i % 3) * (-1 if (i // 3) % 2 else 1)
            angle = phase * speed + i * 2.399963229728653
            vertices = []
            for corner in range(3):
                theta = angle + corner * 2 * math.pi / 3
                x = (
                    (cx + self.x_factor * radius * math.cos(theta))
                    * RENDER_WIDTH
                    / 640
                )
                y = cy + radius * math.sin(theta)
                color = rgb565(i / self.config.capacity + corner / 3)
                vertices.append(Vertex(x, y, 0.125, color=color))
            triangles.append(
                Triangle(
                    tuple(vertices),
                    texture=None,
                    cache_key=("rotating-triangle", i),
                )
            )
        return triangles

    def preview(self, path, seconds):
        import numpy as np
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
    started = time.perf_counter()
    cpu = time.process_time()
    scene = prepare_scene(
        RotatingTriangles(config, aspect).triangles(seconds),
        BACKGROUND,
        config=config,
    )
    transfer = (
        None
        if generation is None
        else prepare_transfer(scene, base, generation)
    )
    return (
        scene,
        transfer,
        (time.perf_counter() - started) * 1000,
        (time.process_time() - cpu) * 1000,
    )


def benchmark(config=GPU_80, aspect="4:3"):
    base = None
    times, sizes = [], []
    for i in range(720):
        scene, transfer, elapsed, _ = prepare_frame(
            i / 60, base, i, config, aspect
        )
        sizes.append(
            len(encode_packet(FRAME_STREAM, i, transfer_payload(transfer))) + 1
        )
        times.append(elapsed)
        base = scene
    steady = sorted(sizes[1:])
    print(
        f"720 frames; {config.capacity} primitives/frame; {PERIOD:g}-second loop"
    )
    print(
        f"Preparation + patch: mean {statistics.mean(times):.2f} ms; max {max(times):.2f} ms"
    )
    print(
        f"Steady stream: mean {statistics.mean(steady):.0f} B; p95 {steady[int(0.95 * (len(steady) - 1))]} B; max {max(steady)} B; keyframe {sizes[0]} B"
    )
    print(
        f"Request wire at 3 Mbaud: mean {statistics.mean(steady) / 300:.2f} ms; max {max(steady) / 300:.2f} ms"
    )
    print(
        "Excludes USB, ACK, FPGA validation and VBlank; board rate requires a live measurement."
    )


def check_capabilities(client):
    if client.primitive_limit not in (80, 106):
        raise RuntimeError(
            f"This demo requires 80 or 106 primitive slots; FPGA reports {client.primitive_limit}."
        )
    required = (
        FEATURE_STREAM
        | FEATURE_VERTEX_COLOR
        | FEATURE_PREPARED
        | FEATURE_ATLAS
        | FEATURE_MATERIAL
        | FEATURE_GOURAUD
        | FEATURE_PRIMITIVES_80
    )
    if client.get_features() & required != required:
        raise RuntimeError(
            "This demo requires streaming and RGB vertex-colour support; update the FPGA bitstream."
        )
    # Also gives the standard error for missing streaming support.
    return client.transport_name


def select_live_config(client, requested=None):
    """Use the connected preset and explain when it limits the showcase."""
    config = client.config
    if requested is not None and gpu_config(requested) != config:
        print(
            f"Warning: requested GPU preset {requested}, but the FPGA reports preset {config.capacity}; using {config.capacity} triangles."
        )
    elif config.capacity < 106:
        print(
            f"Warning: the FPGA supports {config.capacity} triangles; using {config.capacity} instead of 106."
        )
    return config


def print_profile(samples):
    avg = lambda name: statistics.mean(s.get(name, 0) for s in samples)
    print(
        f"Timing averages (ms): prepare {avg('prepare_ms'):.2f} (CPU {avg('prepare_cpu_ms'):.2f}, "
        f"exposed wait {avg('prepare_wait_ms'):.2f}); submit {avg('submit_ms'):.2f}; "
        f"request wire {avg('wire_min_ms'):.2f}; write {avg('write_ms'):.2f}; "
        f"ACK wait {avg('ack_wait_ms'):.2f}; TX {avg('tx_bytes'):.0f} B; "
        f"retries {avg('retries'):.2f}"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_aspect_argument(parser)
    parser.add_argument("--port")
    parser.add_argument("--baud", type=int, default=BAUD)
    parser.add_argument("--fps", type=float, default=60)
    parser.add_argument(
        "--duration",
        type=float,
        default=0,
        help="seconds; zero runs until interrupted",
    )
    parser.add_argument(
        "--seconds", type=float, default=0, help="initial animation time"
    )
    parser.add_argument("--profile", action="store_true")
    parser.add_argument(
        "--gpu-config",
        choices=("80", "106"),
        help="GPU preset for offline use; live connections auto-detect",
    )
    parser.add_argument(
        "--preview",
        type=Path,
        help="write one PNG without connecting to a board",
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="measure a full animation loop offline",
    )
    args = parser.parse_args(argv)
    if (
        args.baud <= 0
        or not math.isfinite(args.fps)
        or args.fps <= 0
        or not math.isfinite(args.duration)
        or args.duration < 0
        or not math.isfinite(args.seconds)
    ):
        parser.error(
            "require positive baud/fps, finite seconds and finite duration >= 0"
        )
    if args.preview and args.benchmark:
        parser.error("--preview and --benchmark cannot be combined")
    if args.preview:
        RotatingTriangles(
            gpu_config(args.gpu_config or 80), args.aspect
        ).preview(args.preview, args.seconds)
        print(f"Wrote {args.preview}")
        return
    if args.benchmark:
        benchmark(gpu_config(args.gpu_config or 80), args.aspect)
        return
    with Client(args.port, args.baud) as client:
        transport = check_capabilities(client)
        config = select_live_config(client, args.gpu_config)
        print(
            "Connected:",
            client.capabilities,
            "GPU preset:",
            config.capacity,
            "transport:",
            transport,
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
                            f"{frames / (now - last):.1f} scene updates/s; {len(scene.records)} primitives; "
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
