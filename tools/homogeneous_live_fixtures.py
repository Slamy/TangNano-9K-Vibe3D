#!/usr/bin/env python3
"""UART-to-video fixtures using the actual negotiated tunnel encoder."""

from pathlib import Path
import numpy as np
import struct
from atlas import decode
from frame_codec import transfer_payload
from homogeneous_reference import render_tunnel
import serial_fixtures as reference
from tunnel_demo import GUARD_PADDING, Tunnel, prepare_frame
from vibe3d import (
    Vertex,
    Triangle,
    pack_triangles,
    atlas_packets,
    encode_packet,
    FRAME_STREAM,
    GET_FEATURES,
    GET_STATUS,
    WRITE_TEXTURE,
    FEATURE_HOMOGENEOUS,
    cobs_encode,
    cobs_decode,
    BEGIN_SCENE,
    DRAW_PREPARED,
    WRITE_BINS,
    PRESENT,
    prepare_scene,
)


def main():
    out = Path("build/homogeneous-production")
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    generation = 0
    base = None

    def command(op, body=b"", capture="-", status=0, packet=None):
        packet = (
            encode_packet(op, len(lines), body) if packet is None else packet
        )
        lines.append(f"{status} {packet.hex()} {capture} -1 {generation}")
        return packet

    model = Tunnel(segments=4)
    atlas_bytes, palette = model.atlas()
    atlas = decode(atlas_bytes, palette)
    reference.ATLAS = atlas
    command(GET_FEATURES)
    for packet in atlas_packets(atlas_bytes, palette):
        command(WRITE_TEXTURE, packet)
    configurations = (
        (0.0, False, True, False, True),
        (0.0, True, True, False, True),
        (0.0, False, True, False, True),
        (3.0, True, False, False, True),
        (3.0, True, True, False, True),
        (0.0, False, True, True, True),
        (0.0, True, True, True, True),
        (3.0, True, False, True, True),
        (0.0, False, True, False, False),
        (0.0, True, True, False, False),
        (3.0, True, False, True, False),
    )
    old_capture = None
    for i, (seconds, enabled, fog, solid, gouraud) in enumerate(
        configurations
    ):
        model.homogeneous = enabled
        model.fog = Tunnel(segments=4).fog if fog else None
        model.solid = solid
        model.gouraud = gouraud
        model.background = 0xF81F if i in (8, 9) else 0
        frame = prepare_frame(model, seconds, base, generation)
        scene = frame.scene
        triangles = model.triangles(seconds)
        empty = Vertex(0, 0, 0.001)
        triangles.extend(
            Triangle(
                (empty, empty, empty),
                texture=None,
                color=0,
                cache_key=("tunnel-empty", j),
            )
            for j in range(max(0, 65 - len(triangles)))
        )
        raw = pack_triangles(triangles)
        pixels = render_tunnel(scene, triangles, raw, atlas)
        if not enabled:
            expected = reference.raster(
                raw,
                background=scene.background,
                fog_table=scene.fog_table,
                fog_shift=scene.fog_shift,
                fog_color=scene.fog_color,
                guard_padding=GUARD_PADDING,
            )
            if not np.array_equal(pixels, expected):
                raise RuntimeError("normal prepared reference differs")
        capture = str(out / f"live{i}.rgb565")
        pixels.tofile(capture)
        payload = transfer_payload(frame.transfer)
        if bool(payload[0] & 4) != bool(scene.features & FEATURE_HOMOGENEOUS):
            raise RuntimeError("homogeneous flag mismatch")
        if i == 1:
            bad = bytearray(payload)
            bad[0] |= 32
            command(FRAME_STREAM, bytes(bad), status=2)
            raw = bytearray(
                cobs_decode(
                    encode_packet(FRAME_STREAM, len(lines), payload)[:-1]
                )
            )
            raw[-1] ^= 1
            command(FRAME_STREAM, status=8, packet=cobs_encode(raw) + b"\0")
            command(GET_STATUS, capture=old_capture)
        generation += 1
        packet = command(FRAME_STREAM, payload, capture)
        base = scene
        old_capture = capture
        if i == 1:
            command(FRAME_STREAM, capture=capture, packet=packet)
        print(
            f"scene {i}: homogeneous={bool(scene.features & FEATURE_HOMOGENEOUS)}, fog={fog}, solid={solid}, gouraud={gouraud}, "
            f"visible={frame.visible_primitives}, slots={len(scene.records)}",
            flush=True,
        )
    # Removed upload commands must be rejected without changing the displayed frame.
    for opcode in (BEGIN_SCENE, DRAW_PREPARED, WRITE_BINS, PRESENT, 0x13):
        command(opcode, status=1)
    command(GET_STATUS, capture=old_capture)
    (out / "live.commands").write_text("\n".join(lines) + "\n")
    print(
        f"{len(lines)} commands; stream and fog transitions; old commands rejected with rejected frame"
    )


if __name__ == "__main__":
    main()
