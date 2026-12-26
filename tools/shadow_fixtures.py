#!/usr/bin/env python3
"""Generate projected-shadow UART and pixel fixtures for a GPU preset."""

import argparse
from pathlib import Path
from frame_codec import prepare_transfer, transfer_payload
import serial_fixtures as reference
from shadow_demo import ShadowScene, BACKGROUND
from vibe3d import (
    gpu_config,
    pack_triangles,
    prepare_scene,
    encode_packet,
    GET_FEATURES,
    GET_STATUS,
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
        / "shadow"
    )
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    generation = 0
    base = None

    def command(op, body=b"", capture="-"):
        lines.append(
            f"0 {encode_packet(op, len(lines), body).hex()} {capture} -1 {generation}"
        )

    command(GET_FEATURES)
    for i, seconds in enumerate((0.0, 2.4166666667, 4.0, 7.0)):
        triangles = ShadowScene(config).triangles(seconds)
        scene = prepare_scene(triangles, BACKGROUND, config=config)
        payload = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        capture = str(out / f"scene{i}.rgb565")
        reference.raster(
            pack_triangles(triangles, config=config), BACKGROUND
        ).astype("<u2").tofile(capture)
        command(FRAME_STREAM, payload, capture)
        base = scene
    command(GET_STATUS)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(f"{config.capacity}-slot preset: four projected-shadow views")


if __name__ == "__main__":
    main()
