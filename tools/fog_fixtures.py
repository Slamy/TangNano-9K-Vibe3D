#!/usr/bin/env python3
"""Independent per-pixel fog references and atomic scene-switch checks."""

from pathlib import Path
from dataclasses import replace
from atlas import decode, uv
from slug_demo import Slug
from vibe3d import *
from frame_codec import prepare_transfer, transfer_payload
import serial_fixtures as reference


def main():
    out = Path("build/fog")
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    sequence = 0
    generation = 0
    base = None

    def command(op, body=b"", capture="-", status=0):
        nonlocal sequence
        lines.append(
            f"{status} {encode_packet(op, sequence, body).hex()} {capture} -1 {generation}"
        )
        sequence += 1

    command(GET_FEATURES)
    slug = Slug(floor_scale=4, fog=Fog())
    for data in atlas_packets(*slug.atlas()):
        command(WRITE_TEXTURE, data)
    for i, seconds in enumerate((0, 3.75, 24, 7.5)):
        slug.lighting = i != 3
        colors = slug.eye_palette(seconds)
        command(
            WRITE_TEXTURE, palette_payload(slug.eyes.palette_start, colors)
        )
        reference.ATLAS = decode(*slug.atlas(seconds))
        triangles = slug.triangles(seconds)
        scene = prepare_scene(triangles, slug.background, fog=slug.fog)
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        capture = str(out / f"scene{i}.rgb565")
        reference.raster(
            pack_triangles(triangles),
            scene.background,
            fog_table=scene.fog_table,
            fog_shift=scene.fog_shift,
        ).astype("<u2").tofile(capture)
        command(FRAME_STREAM, body, capture)
        base = scene
    # Mix textured/solid triangles, Gouraud lighting and keyed rectangles.
    vertices = (
        Vertex(20, 40, 0.5, 0, 0, 0.4),
        Vertex(300, 40, 0.25, 1, 0, 1),
        Vertex(20, 330, 0.1, 0, 1, 0.6),
    )
    eye_uv = [uv(u, v, 0, 128, 32, 32) for u, v in ((0, 0), (1, 0), (0, 1))]
    rect = Triangle(
        tuple(
            Vertex(x, y, 0.2, u, v)
            for (x, y), (u, v) in zip(
                ((340, 40), (620, 40), (340, 330)), eye_uv
            )
        ),
        color_key=True,
        rectangle=True,
    )
    back = Triangle(
        (Vertex(320, 20, 0.05), Vertex(640, 20, 0.05), Vertex(320, 400, 0.05)),
        texture=None,
        color=0x07E0,
    )
    solid = Triangle(
        tuple(
            Vertex(v.x + 280, v.y + 90, v.inv_z, v.u, v.v, v.light)
            for v in vertices
        ),
        texture=None,
        color=0xF800,
        gouraud=True,
    )
    vertex_rgb = Triangle(
        (
            Vertex(360, 360, 0.4, color=0xF800),
            Vertex(600, 360, 0.25, color=0x07E0),
            Vertex(360, 470, 0.12, color=0x001F),
        ),
        texture=None,
    )
    triangles = [
        back,
        Triangle(vertices, gouraud=True),
        rect,
        solid,
        vertex_rgb,
    ]
    scene = prepare_scene(triangles, fog=Fog(2, 10))
    body = transfer_payload(prepare_transfer(scene, base, generation))
    generation += 1
    capture = str(out / "materials.rgb565")
    reference.raster(
        pack_triangles(triangles),
        fog_table=scene.fog_table,
        fog_shift=scene.fog_shift,
    ).astype("<u2").tofile(capture)
    command(FRAME_STREAM, body, capture)
    base = scene
    # Confirm a rejected fog table cannot affect the displayed scene.
    invalid = bytearray(
        transfer_payload(prepare_transfer(scene, base, generation))
    )
    invalid[9 + 32] = 129
    command(FRAME_STREAM, bytes(invalid), status=2)
    invalid[9 + 32] = scene.fog_table[32]
    invalid[8] = 13
    command(FRAME_STREAM, bytes(invalid), status=2)
    command(GET_STATUS, capture=capture)
    # Disable fog and then re-enable a distinct all-black table. Both changes
    # must switch atomically with the scene, without changing descriptors.
    for name, fog in (
        ("disabled", None),
        ("black", Fog(1, 1.1)),
        ("restored", Fog(2, 10)),
    ):
        scene = prepare_scene(triangles, fog=fog)
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        capture = str(out / f"{name}.rgb565")
        reference.raster(
            pack_triangles(triangles),
            fog_table=scene.fog_table,
            fog_shift=scene.fog_shift,
        ).astype("<u2").tofile(capture)
        command(FRAME_STREAM, body, capture)
        base = scene
    # Exercise exact colored blends at several visibilities, switching the
    # scene background atomically while retaining all material types.
    for i, (background, visibility) in enumerate(
        ((0xF81F, 0), (0xF800, 32), (0x07E0, 64), (0x001F, 96), (0xFFFF, 128))
    ):
        scene = replace(
            prepare_scene(triangles, background=background, fog=Fog(2, 10)),
            fog_table=bytes([visibility] * 64),
        )
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        capture = str(out / f"colored{i}.rgb565")
        reference.raster(
            pack_triangles(triangles),
            background=background,
            fog_table=scene.fog_table,
            fog_shift=scene.fog_shift,
        ).astype("<u2").tofile(capture)
        command(FRAME_STREAM, body, capture)
        base = scene
        if i == 0:
            invalid = bytearray(
                transfer_payload(prepare_transfer(scene, base, generation))
            )
            invalid[0] |= 32  # Higher flag bits remain reserved.
            command(FRAME_STREAM, bytes(invalid), status=2)
            invalid[0] |= 64
            command(FRAME_STREAM, bytes(invalid), status=2)
            command(GET_STATUS, capture=capture)
    # Background and fog colors switch together at the scene boundary.
    for i, (background, fog_color, visibility) in enumerate(
        ((0xF800, 0x001F, 0), (0x001F, 0x07E0, 64))
    ):
        scene = replace(
            prepare_scene(
                triangles,
                background=background,
                fog=Fog(2, 10),
                fog_color=fog_color,
            ),
            fog_table=bytes([visibility] * 64),
        )
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        capture = str(out / f"separate-fog{i}.rgb565")
        reference.raster(
            pack_triangles(triangles),
            background=background,
            fog_table=scene.fog_table,
            fog_shift=scene.fog_shift,
            fog_color=fog_color,
        ).astype("<u2").tofile(capture)
        command(FRAME_STREAM, body, capture)
        base = scene
        invalid = bytearray(
            transfer_payload(prepare_transfer(scene, base, generation))
        )
        invalid[9] = 129
        command(FRAME_STREAM, bytes(invalid), status=2)
        command(GET_STATUS, capture=capture)
        legacy = bytearray(
            transfer_payload(prepare_transfer(scene, base, generation))
        )
        legacy[0] &= ~16
        command(FRAME_STREAM, bytes(legacy), status=2)
        command(GET_STATUS, capture=capture)
    # The marker is host-side detection only; it does not select an FPGA mode.
    scene = replace(
        prepare_scene(triangles, background=0xF81F, fog=Fog(2, 10)),
        fog_table=bytes([0] * 64),
        colored_fog=False,
    )
    body = transfer_payload(prepare_transfer(scene, base, generation))
    generation += 1
    capture = str(out / "unmarked-colored.rgb565")
    reference.raster(
        pack_triangles(triangles),
        background=scene.background,
        fog_table=scene.fog_table,
        fog_shift=scene.fog_shift,
    ).astype("<u2").tofile(capture)
    command(FRAME_STREAM, body, capture)
    base = scene
    command(GET_STATUS)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(
        f"{len(lines)} commands; four slug fog views and mixed fogged materials"
    )


if __name__ == "__main__":
    main()
