#!/usr/bin/env python3
"""Exercise live eye-palette writes after scene ACKs, with pixel references."""

from pathlib import Path
from atlas import decode
from eye_lighting import EyePaletteUpdates
from frame_codec import prepare_transfer, transfer_payload
from slug_demo import Slug, BACKGROUND
from vibe3d import *
import serial_fixtures as reference


def main():
    out = Path("build/eyes")
    out.mkdir(parents=True, exist_ok=True)
    slug = Slug()
    indices, palette = slug.atlas()
    lines = []
    sequence = 0
    generation = 0
    base = None

    def command(op, body=b"", capture="-", limit=0):
        nonlocal sequence
        packet = encode_packet(op, sequence, body)
        sequence += 1
        lines.append(f"0 {packet.hex()} {capture} -1 {generation} {limit} -1")
        return len(lines) - 1

    class PalettePort:
        def upload_palette(self, start, colors):
            command(WRITE_TEXTURE, palette_payload(start, colors))

    port = PalettePort()
    updates = EyePaletteUpdates(
        slug.eyes.palette_start, slug.eye_palette(0), 30
    )
    command(GET_FEATURES)
    for data in atlas_packets(indices, palette):
        command(WRITE_TEXTURE, data)
    times = [0, 3.75, 7.5, 24 - 1 / 60] + [24 + i / 60 for i in range(12)]
    for i, seconds in enumerate(times):
        triangles = slug.triangles(seconds)
        scene = prepare_scene(triangles, BACKGROUND)
        data = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        frame_command = command(FRAME_STREAM, data, limit=17 if i > 4 else 0)
        changed = updates.apply(port, seconds, slug.eye_palette(seconds))
        if i < 3:
            reference.ATLAS = decode(*slug.eyes.atlas(updates.previous))
            capture = str(out / f"frame{i}.rgb565")
            reference.raster(pack_triangles(triangles), BACKGROUND).astype(
                "<u2"
            ).tofile(capture)
            index = len(lines) - 1 if changed else frame_command
            fields = lines[index].split()
            fields[2] = capture
            lines[index] = " ".join(fields)
        base = scene
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(
        f"{len(lines)} commands; three independent pixel comparisons and 60 Hz frames with 30 Hz palette updates"
    )


if __name__ == "__main__":
    main()
