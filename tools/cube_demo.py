#!/usr/bin/env python3
"""Host-transformed cube: python3 tools/cube_demo.py --port /dev/ttyUSB1."""

import argparse
import math
from pathlib import Path
import struct
import time
from atlas import diagnostic_uv, encode as encode_atlas
from clipping import clip_polygon
from demo_timing import uses_ack_pacing
from display_aspect import (
    add_aspect_argument,
    horizontal_factor,
    preview_width,
)
from vibe3d import (
    face_light,
    RENDER_WIDTH,
    Client,
    DeviceError,
    Triangle,
    Vertex,
    image_texture,
    gpu_config,
    pack_triangles,
    prepare_scene,
)

FACES = (
    (0, 2, 3, 1),
    (4, 5, 7, 6),
    (0, 4, 6, 2),
    (1, 3, 7, 5),
    (0, 1, 5, 4),
    (2, 6, 7, 3),
)


def cube(
    seconds,
    lighting=False,
    materials="textured",
    atlas_height=160,
    aspect="4:3",
):
    x_factor = horizontal_factor(aspect)
    ax = seconds * 2 * math.pi / (512 / 59.94006)
    ay = 3 * ax
    sx, cx, sy, cy = math.sin(ax), math.cos(ax), math.sin(ay), math.cos(ay)
    points = []
    for i in range(8):
        x, y, z = (1 if i >> k & 1 else -1 for k in range(3))
        tx = x * cy + z * sy
        tz = z * cy - x * sy
        points.append((tx, y * cx - tz * sx, y * sx + tz * cx + 5))
    triangles = []
    for face, quad in enumerate(FACES):
        gain = face_light([points[i] for i in quad[:3]]) if lighting else 1.0
        solid = materials == "solid" or (
            materials == "mixed" and face % 2 == 0
        )
        color = (0xF800, 0x07E0, 0x001F, 0xFFE0, 0xF81F, 0x07FF)[face]
        polygon = [
            (
                *points[i],
                *diagnostic_uv(*uv, face % 3, atlas_height=atlas_height),
            )
            for i, uv in zip(quad, ((0, 0), (1, 0), (1, 1), (0, 1)))
        ]
        polygon = clip_polygon(polygon, lambda p: p[2] - 0.1)
        if len(polygon) < 3:
            continue
        # Screen-space clipping interpolates q, uq, vq rather than affine UV.
        polygon = [
            (
                RENDER_WIDTH / 2
                + (400 * RENDER_WIDTH / 640) * x_factor * x / z,
                240 - 400 * y / z,
                1 / z,
                u / z,
                v / z,
            )
            for x, y, z, u, v in polygon
        ]
        a, b, c = polygon[:3]
        if (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]) <= 0:
            continue
        for distance in (
            lambda p: p[0],
            lambda p: RENDER_WIDTH - p[0],
            lambda p: p[1],
            lambda p: 480 - p[1],
        ):
            if polygon:
                polygon = clip_polygon(polygon, distance)
        for i in range(1, len(polygon) - 1):
            triangles.append(
                Triangle(
                    tuple(
                        Vertex(x, y, q, uq / q, vq / q)
                        for x, y, q, uq, vq in (
                            polygon[0],
                            polygon[i],
                            polygon[i + 1],
                        )
                    ),
                    None if solid else 0,
                    color=color,
                    light=gain,
                )
            )
    return triangles


def build_atlas(texture_paths, atlas_height):
    import numpy as np
    from PIL import Image
    from atlas import rgb565

    diagnostics = [
        int(s, 16)
        for s in (Path(__file__).resolve().parents[1] / "assets/textures.hex")
        .read_text()
        .split()
    ]
    for slot in range(3):
        data = (
            image_texture(texture_paths[slot])
            if slot < len(texture_paths)
            else struct.pack(
                "<4096H", *diagnostics[slot * 4096 : (slot + 1) * 4096]
            )
        )
        if slot == 0:
            colors = np.zeros((atlas_height, 128), dtype=np.uint16)
        x, y = (slot % 2) * 64, (slot // 2) * 64
        colors[y : y + 64, x : x + 64] = np.frombuffer(
            data, dtype="<u2"
        ).reshape(64, 64)
    # Quantize user images together on the host when they exceed 256 colours.
    rgb = np.stack(
        (
            (colors >> 11) * 255 // 31,
            ((colors >> 5) & 63) * 255 // 63,
            (colors & 31) * 255 // 31,
        ),
        axis=-1,
    ).astype(np.uint8)
    if len(np.unique(colors)) > 256:
        colors = rgb565(
            Image.fromarray(rgb).quantize(colors=256, dither=Image.Dither.NONE)
        )
    return encode_atlas(colors, atlas_height)


def preview(path, seconds, lighting, materials, texture_paths, config, aspect):
    import numpy as np
    from PIL import Image
    from atlas import decode
    from serial_fixtures import raster

    indices, palette = build_atlas(texture_paths, config.atlas_height)
    atlas = decode(indices, palette, config.atlas_height)
    triangles = cube(seconds, lighting, materials, config.atlas_height, aspect)
    pixels = raster(pack_triangles(triangles, config=config), atlas=atlas)
    rgb = np.stack(
        (
            (pixels >> 11) * 255 // 31,
            ((pixels >> 5) & 63) * 255 // 63,
            (pixels & 31) * 255 // 31,
        ),
        axis=-1,
    ).astype(np.uint8)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb).resize(
        (preview_width(aspect), 480), Image.Resampling.NEAREST
    ).save(path)


def print_profile(samples):
    def average(key):
        return sum(p.get(key, 0) for p in samples) / len(samples)

    print(
        "Timing averages (ms): "
        f"prepare {average('prepare_ms'):.2f} (CPU {average('prepare_cpu_ms'):.2f}, "
        f"pack {average('pack_ms'):.2f}); "
        f"submit {average('submit_ms'):.2f} (patch {average('encode_ms'):.2f}); "
        f"request wire {average('wire_min_ms'):.2f}; "
        f"write {average('write_ms'):.2f}; ACK wait {average('ack_wait_ms'):.2f}; "
        f"TX {average('tx_bytes'):.0f} B; RX {average('rx_bytes'):.0f} B; "
        f"retries {average('retries'):.2f}; pacing {average('pacing_ms'):.2f}; "
        f"transport {samples[-1].get('transport', 'stream')}"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_aspect_argument(parser)
    parser.add_argument("--port")
    parser.add_argument(
        "--preview", type=Path, help="write an offline preview image"
    )
    parser.add_argument(
        "--seconds",
        "--time",
        type=float,
        default=0,
        help="animation time for the preview",
    )
    parser.add_argument(
        "--gpu-config",
        choices=("80", "106"),
        help="GPU preset for offline preview; live connections auto-detect",
    )
    parser.add_argument(
        "--lighting",
        action="store_true",
        help="host-calculated flat ambient/diffuse lighting",
    )
    parser.add_argument(
        "--materials",
        choices=("textured", "solid", "mixed"),
        default="textured",
    )
    parser.add_argument(
        "--baud", type=int, default=3000000, help="must match FPGA build"
    )
    parser.add_argument(
        "--texture",
        action="append",
        default=[],
        help="image for slots 0,1,2; repeat up to three times",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=60,
        help="maximum submission rate; serial transport may be slower",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0,
        help="seconds; zero runs until Ctrl-C",
    )
    parser.add_argument(
        "--profile",
        action="store_true",
        help="report preparation, serial and pacing timings",
    )
    parser.add_argument(
        "--transport", choices=("auto", "stream"), default="auto"
    )
    parser.add_argument(
        "--pacing",
        choices=("auto", "host"),
        default="auto",
        help="auto: streamed ACKs pace 60 FPS; host: use the previous timer for comparison",
    )
    args = parser.parse_args(argv)
    if len(args.texture) > 3 or not math.isfinite(args.fps) or args.fps <= 0:
        parser.error("use up to three textures and finite positive --fps")
    if not math.isfinite(args.duration) or args.duration < 0 or args.baud <= 0:
        parser.error("require finite duration >=0 and positive baud")
    if not math.isfinite(args.seconds):
        parser.error("preview time must be finite")
    if args.preview:
        preview(
            args.preview,
            args.seconds,
            args.lighting,
            args.materials,
            args.texture,
            gpu_config(args.gpu_config or 80),
            args.aspect,
        )
        print(f"Wrote {args.preview}")
        return
    with Client(args.port, args.baud, transport=args.transport) as client:
        stream = client.transport_name == "stream"
        ack_paced = uses_ack_pacing(args.fps, stream, args.pacing)
        print(
            "Connected:",
            client.capabilities,
            "GPU preset:",
            client.config.capacity,
            "transport:",
            client.transport_name,
        )
        if args.profile:
            print("Pacing:", "VBlank ACK" if ack_paced else "host timer")
        client.upload_atlas(
            *build_atlas(args.texture, client.config.atlas_height)
        )
        initial_errors = client.status()["protocol_errors"]
        start = time.monotonic()
        last_report = start
        frames = 0
        samples = []
        try:
            while (
                not args.duration or time.monotonic() - start < args.duration
            ):
                frame_start = time.monotonic()
                preparing = time.perf_counter()
                cpu = time.thread_time()
                scene = prepare_scene(
                    cube(
                        frame_start - start,
                        args.lighting,
                        args.materials,
                        client.config.atlas_height,
                        args.aspect,
                    ),
                    config=client.config,
                )
                prepare_ms = (time.perf_counter() - preparing) * 1000
                prepare_cpu_ms = (time.thread_time() - cpu) * 1000
                try:
                    result = client.present_prepared(scene)
                except DeviceError as error:
                    if error.status != 6:
                        raise
                    print("Scene rejected:", error)
                    continue
                pacing_started = time.monotonic()
                if not ack_paced:
                    time.sleep(
                        max(0, 1 / args.fps - (pacing_started - frame_start))
                    )
                if args.profile:
                    samples.append(
                        dict(
                            client.last_profile,
                            prepare_ms=prepare_ms,
                            prepare_cpu_ms=prepare_cpu_ms,
                            pacing_ms=(time.monotonic() - pacing_started)
                            * 1000,
                        )
                    )
                frames += 1
                if time.monotonic() - last_report >= 2:
                    now = time.monotonic()
                    if result["cycles"] is None:
                        current = client.status()
                        cost = f"measured peak {current['measured_max']}/2000 clocks (since reset)"
                    else:
                        cost = f"estimated {result['cycles']} clocks"
                    print(
                        f"{frames / (now - last_report):.1f} scene updates/s; {cost}; HDMI 60 Hz"
                    )
                    if samples:
                        print_profile(samples)
                        samples.clear()
                    frames = 0
                    last_report = now
        except KeyboardInterrupt:
            pass
        if samples:
            print_profile(samples)
        final = client.status()
        print("Final status:", final)
        print(
            "Protocol errors during run:",
            (final["protocol_errors"] - initial_errors) & 65535,
        )


if __name__ == "__main__":
    main()
