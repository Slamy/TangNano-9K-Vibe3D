#!/usr/bin/env python3
"""Check tunnel pixels, ring recycling and continuous streamed updates in RTL."""

from pathlib import Path
import argparse
from atlas import decode
from frame_codec import transfer_payload
from tunnel_demo import Tunnel, SPACING, SPEED, prepare_frame
from vibe3d import (
    HELLO,
    GET_FEATURES,
    GET_STATUS,
    WRITE_TEXTURE,
    FRAME_STREAM,
    atlas_packets,
    encode_packet,
    pack_triangles,
    FEATURE_HOMOGENEOUS,
    Vertex,
    Triangle,
)
import serial_fixtures as reference


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--peak-only",
        action="store_true",
        help="sample the default benchmark peak at 11.25 seconds",
    )
    p.add_argument("--segments", type=int, choices=(3, 4), default=3)
    args = p.parse_args()
    name = "peak" if args.peak_only else "final"
    if args.segments == 4:
        name = "dense-peak" if args.peak_only else "dense"
    out = Path("build/tunnel") / name
    out.mkdir(parents=True, exist_ok=True)
    model = Tunnel(segments=args.segments)
    reference.ATLAS = decode(*model.atlas())
    lines = []
    generation = 0
    sequence = 0
    base = None

    def command(op, body=b"", capture="-", tag="startup"):
        nonlocal sequence
        lines.append(
            f"0 {encode_packet(op, sequence, body).hex()} {capture} -1 {generation} 0 -1 {tag}"
        )
        sequence += 1

    command(HELLO)
    command(GET_FEATURES)
    for data in atlas_packets(*model.atlas()):
        command(WRITE_TEXTURE, data)

    def frame(seconds, name=None, tag="comparison", variant=None):
        nonlocal generation, base
        chosen = model if variant is None else variant
        result = prepare_frame(chosen, seconds, base, generation)
        generation += 1
        capture = "-"
        if name:
            capture = str(out / f"{name}.rgb565")
            triangles = chosen.triangles(seconds)
            if chosen.segments == 4:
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
            raw = pack_triangles(triangles)
            from homogeneous_reference import render_tunnel

            pixels = render_tunnel(
                result.scene, triangles, raw, reference.ATLAS
            )
            pixels.astype("<u2").tofile(capture)
        command(FRAME_STREAM, transfer_payload(result.transfer), capture, tag)
        base = result.scene

    windows = (
        (11.25,)
        if args.peak_only
        else (0.0, model.spacing / model.speed, 4.3, 15.7)
    )
    if args.segments == 4 and not args.peak_only:
        windows = (0.0, model.spacing / model.speed, 4.3, 7.5, 10.5, 15.7)
    for window, seconds in enumerate(windows):
        frame(seconds - 1 / 60, tag=f"warmup:{window}:{seconds - 1 / 60:.6f}")
        for i in range(3):
            t = seconds + i / 60
            frame(
                t,
                f"window{window}" if i == 2 else None,
                f"sample:{window}:{t:.6f}",
            )
    if not args.peak_only:
        for index, offset in enumerate((-0.00001, 0.0, 0.00001)):
            frame(model.spacing / model.speed + offset, f"crossing{index}")
        if args.segments == 3:
            frame(0.0, "detailed", variant=Tunnel(segments=4))
        for speed in (30, -30):
            frame(
                3.0,
                f"rotation-{speed}",
                variant=Tunnel(segments=args.segments, rotation_speed=speed),
            )
    command(GET_STATUS)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    captures = len(windows) + (
        0 if args.peak_only else 5 + int(args.segments == 3)
    )
    print(
        f"{len(lines)} commands; {len(windows)} flythrough windows; {captures} reference captures"
    )


if __name__ == "__main__":
    main()
