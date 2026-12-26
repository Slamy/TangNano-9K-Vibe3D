#!/usr/bin/env python3
"""Wireframe slug frames through the UART and pixel pipeline."""

import argparse
from pathlib import Path
from atlas import decode
from frame_codec import prepare_transfer, transfer_payload
import serial_fixtures as reference
from slug_demo import Slug
from vibe3d import (
    gpu_config,
    atlas_packets,
    pack_triangles,
    prepare_scene,
    encode_packet,
    GET_FEATURES,
    GET_STATUS,
    WRITE_TEXTURE,
    FRAME_STREAM,
)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--gpu-config", choices=("80", "106"), required=True)
    config = gpu_config(p.parse_args().gpu_config)
    out = (
        Path("build")
        / f"gpu-{config.capacity}"
        / f"width-{reference.RENDER_WIDTH}"
        / "slug-wireframe"
    )
    out.mkdir(parents=True, exist_ok=True)
    model = Slug(wireframe=True, config=config)
    reference.ATLAS = decode(*model.atlas(), height=config.atlas_height)
    lines = []
    seq = generation = 0
    base = None

    def command(op, body=b"", capture="-"):
        nonlocal seq
        lines.append(
            f"0 {encode_packet(op, seq, body).hex()} {capture} -1 {generation}"
        )
        seq += 1

    command(GET_FEATURES)
    for packet in atlas_packets(*model.atlas(), config=config):
        command(WRITE_TEXTURE, packet)
    for i, seconds in enumerate((0.0, 5 / 3, 4.0, 10.0, 17.0)):
        triangles = model.triangles(seconds)
        scene = prepare_scene(triangles, 0, config=config)
        payload = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        capture = str(out / f"scene{i}.rgb565")
        reference.raster(
            pack_triangles(triangles, config=config), background=0
        ).astype("<u2").tofile(capture)
        command(FRAME_STREAM, payload, capture)
        base = scene
    command(GET_STATUS)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(f"{config.capacity}-slot preset: five X-ray wireframe slug views")


if __name__ == "__main__":
    main()
