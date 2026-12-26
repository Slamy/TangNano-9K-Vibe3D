#!/usr/bin/env python3
"""Generate anamorphic shadow and tunnel frames for UART/scanout tests."""

import argparse
from pathlib import Path
from atlas import decode
from frame_codec import prepare_transfer, transfer_payload
from homogeneous_reference import render_tunnel
import serial_fixtures as reference
from shadow_demo import ShadowScene, BACKGROUND
from tunnel_demo import Tunnel, prepare_frame
from vibe3d import (
    gpu_config,
    atlas_packets,
    pack_triangles,
    prepare_scene,
    Triangle,
    Vertex,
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
        / "aspect"
    )
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    generation = 0

    def command(op, body=b"", capture="-"):
        lines.append(
            f"0 {encode_packet(op, len(lines), body).hex()} {capture} -1 {generation}"
        )

    def frame(scene, pixels, index):
        nonlocal generation
        payload = transfer_payload(prepare_transfer(scene, None, generation))
        generation += 1
        capture = str(out / f"scene{index}.rgb565")
        pixels.astype("<u2").tofile(capture)
        command(FRAME_STREAM, payload, capture)

    command(GET_FEATURES)
    model = ShadowScene(config, "16:9")
    triangles = model.triangles(0)
    scene = prepare_scene(triangles, BACKGROUND, config=config)
    frame(
        scene,
        reference.raster(pack_triangles(triangles, config=config), BACKGROUND),
        0,
    )
    for homogeneous in (
        (False, True) if reference.RENDER_WIDTH == 640 else (False,)
    ):
        model = Tunnel(
            segments=4, homogeneous=homogeneous, aspect="16:9", config=config
        )
        if not homogeneous:
            for packet in atlas_packets(
                *model.atlas(config.atlas_height), config=config
            ):
                command(WRITE_TEXTURE, packet)
        for t in (0.0, 2.5):
            triangles = model.triangles(t)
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
            scene = prepare_frame(model, t).scene
            raw = pack_triangles(triangles, config=config)
            atlas = decode(
                *model.atlas(config.atlas_height), height=config.atlas_height
            )
            if reference.RENDER_WIDTH == 640:
                pixels = render_tunnel(scene, triangles, raw, atlas)
            else:
                reference.ATLAS = atlas
                pixels = reference.raster(
                    raw,
                    scene.background,
                    fog_table=scene.fog_table,
                    fog_shift=scene.fog_shift,
                    guard_padding=2,
                )
            frame(scene, pixels, generation)
    command(GET_STATUS)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(f"{config.capacity}-slot preset: anamorphic shadow and tunnel views")


if __name__ == "__main__":
    main()
