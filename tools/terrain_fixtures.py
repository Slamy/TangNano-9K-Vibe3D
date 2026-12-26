#!/usr/bin/env python3
"""Terrain UART pixels and continuous 60 Hz updates through unchanged RTL."""

from pathlib import Path
import argparse
from terrain_demo import BACKGROUND, Terrain, prepare_frame
from vibe3d import *
from frame_codec import transfer_payload
from atlas import decode
import serial_fixtures as reference


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--frames",
        type=int,
        default=5,
        help="steady frames per sampled window",
    )
    args = p.parse_args()
    if args.frames < 2:
        p.error("need at least two continuous frames")
    out = Path("build/terrain")
    out.mkdir(parents=True, exist_ok=True)
    terrain = Terrain()
    reference.ATLAS = decode(*terrain.atlas())
    lines = []
    generation = 0
    sequence = 0
    base = None

    def command(op, body=b"", capture="-", limit=0, tag="startup", count=-1):
        nonlocal sequence
        lines.append(
            f"0 {encode_packet(op, sequence, body).hex()} {capture} {count} {generation} {limit} -1 {tag}"
        )
        sequence += 1

    command(GET_FEATURES)
    for data in atlas_packets(*terrain.atlas()):
        command(WRITE_TEXTURE, data)

    def frame(model, seconds, capture="-", limit=0, tag="comparison"):
        nonlocal generation, base
        f = prepare_frame(model, seconds, base, generation)
        generation += 1
        if capture != "-":
            reference.raster(
                pack_triangles(model.triangles(seconds)), BACKGROUND
            ).astype("<u2").tofile(capture)
        command(
            FRAME_STREAM, transfer_payload(f.transfer), capture, limit, tag
        )
        base = f.scene

    # Wave extrema and opposing light phases; four warmed timing windows.
    for window, seconds in enumerate((0, 3, 4.4, 9)):
        frame(
            terrain,
            seconds - 1 / 60,
            tag=f"warmup:{window}:{seconds - 1 / 60:.6f}",
        )
        for i in range(args.frames):
            t = seconds + i / 60
            capture = (
                str(out / f"window{window}.rgb565")
                if i == args.frames - 1
                else "-"
            )
            frame(terrain, t, capture, 17, f"sample:{window}:{t:.6f}")
    for name, model in (
        ("flat", Terrain(shading="flat")),
        ("solid", Terrain(solid=True)),
        ("solid-flat", Terrain(solid=True, shading="flat")),
    ):
        frame(model, 0, str(out / f"{name}.rgb565"))
    command(GET_STATUS, count=64)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(
        f"{len(lines)} commands; four pixel/timing windows, exactly 64 primitives, flat/solid comparisons"
    )


if __name__ == "__main__":
    main()
