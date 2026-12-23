#!/usr/bin/env python3
"""Host-transformed cube: python3 tools/serial_demo.py --port /dev/ttyUSB1."""

import argparse
import math
from pathlib import Path
import struct
import time
from atlas import diagnostic_uv, encode as encode_atlas
from vibe3d import face_light, RENDER_WIDTH, Client, DeviceError, Triangle, Vertex, image_texture

FACES = (
    (0, 2, 3, 1),
    (4, 5, 7, 6),
    (0, 4, 6, 2),
    (1, 3, 7, 5),
    (0, 1, 5, 4),
    (2, 6, 7, 3),
)


def clip_polygon(points, distance):
    result = []
    previous = points[-1]
    dp = distance(previous)
    for point in points:
        d = distance(point)
        if (dp >= 0) != (d >= 0):
            t = dp / (dp - d)
            result.append(tuple(a + t * (b - a) for a, b in zip(previous, point)))
        if d >= 0:
            result.append(point)
        previous, dp = point, d
    return result


def cube(seconds,lighting=False,materials="textured"):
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
        gain=face_light([points[i] for i in quad[:3]]) if lighting else 1.
        solid=materials=="solid" or (materials=="mixed" and face%2==0)
        color=(0xf800,0x07e0,0x001f,0xffe0,0xf81f,0x07ff)[face]
        polygon = [
            (*points[i], *diagnostic_uv(*uv,face%3)) for i, uv in zip(quad, ((0, 0), (1, 0), (1, 1), (0, 1)))
        ]
        polygon = clip_polygon(polygon, lambda p: p[2] - 0.1)
        if len(polygon) < 3:
            continue
        # Screen-space clipping interpolates q, uq, vq rather than affine UV.
        polygon = [
            (RENDER_WIDTH/2 + (400*RENDER_WIDTH/640) * x / z, 240 - 400 * y / z, 1 / z, u / z, v / z)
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
                        for x, y, q, uq, vq in (polygon[0], polygon[i], polygon[i + 1])
                    ),
                    None if solid else 0,
                    color=color,light=gain,
                )
            )
    return triangles


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port")
    parser.add_argument("--lighting",action="store_true",help="host-calculated flat ambient/diffuse lighting")
    parser.add_argument("--materials",choices=("textured","solid","mixed"),default="textured")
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
        "--duration", type=float, default=0, help="seconds; zero runs until Ctrl-C"
    )
    args = parser.parse_args()
    if len(args.texture) > 3 or args.fps <= 0:
        parser.error("use up to three textures and positive --fps")
    with Client(args.port, args.baud) as client:
        print("Connected:", client.capabilities)
        diagnostics = [
            int(s, 16)
            for s in (Path(__file__).resolve().parents[1] / "assets/textures.hex")
            .read_text()
            .split()
        ]
        for slot in range(3):
            data = (
                image_texture(args.texture[slot])
                if slot < len(args.texture)
                else struct.pack(
                    "<4096H", *diagnostics[slot * 4096 : (slot + 1) * 4096]
                )
            )
            import numpy as np
            if slot==0: colors=np.zeros((160,128),dtype=np.uint16)
            x,y=(slot%2)*64,(slot//2)*64
            colors[y:y+64,x:x+64]=np.frombuffer(data,dtype='<u2').reshape(64,64)
        # Quantize user images together on the host when they exceed 256 colours.
        from PIL import Image
        rgb=np.stack(((colors>>11)*255//31,((colors>>5)&63)*255//63,(colors&31)*255//31),axis=-1).astype(np.uint8)
        from atlas import rgb565
        if len(np.unique(colors))>256: colors=rgb565(Image.fromarray(rgb).quantize(colors=256,dither=Image.Dither.NONE))
        client.upload_atlas(*encode_atlas(colors))
        start = time.monotonic()
        last_report = start
        frames = 0
        try:
            while not args.duration or time.monotonic() - start < args.duration:
                frame_start = time.monotonic()
                try:
                    result = client.present(cube(frame_start - start,args.lighting,args.materials))
                except DeviceError as error:
                    if error.status != 6:
                        raise
                    print("Scene rejected:", error)
                    continue
                frames += 1
                if time.monotonic() - last_report >= 2:
                    now = time.monotonic()
                    if result['cycles'] is None:
                        current=client.status()
                        cost=f'measured peak {current["measured_max"]}/2000 clocks (since reset)'
                    else: cost=f'estimated {result["cycles"]} clocks'
                    print(
                        f'{frames/(now-last_report):.1f} scene updates/s; {cost}; HDMI 60 Hz'
                    )
                    frames = 0
                    last_report = now
                time.sleep(max(0, 1 / args.fps - (time.monotonic() - frame_start)))
        except KeyboardInterrupt:
            pass
        print("Final status:", client.status())


if __name__ == "__main__":
    main()
