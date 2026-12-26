#!/usr/bin/env python3
"""Streaming UART fixtures, independently rasterized from the source triangles."""

from pathlib import Path
import dataclasses
import argparse
import struct
import serial_fixtures as reference
from slug_demo import Slug, BACKGROUND
from vibe3d import *
from frame_codec import *
from atlas import decode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("build/stream.commands")
    )
    parser.add_argument("--continuous-frames", type=int, default=60)
    args = parser.parse_args()
    if args.continuous_frames < 0:
        parser.error("continuous frame count must be nonnegative")
    slug = Slug()
    indices, palette = slug.atlas()
    reference.ATLAS = decode(indices, palette)
    lines = []
    seq = 30000
    generation = 0
    base = None

    def command(
        op,
        payload=b"",
        status=0,
        capture="-",
        expected_gen=None,
        packet=None,
        limit_ms=0,
        flags=-1,
    ):
        nonlocal seq
        packet = encode_packet(op, seq, payload) if packet is None else packet
        lines.append(
            f"{status} {packet.hex()} {capture} -1 {generation if expected_gen is None else expected_gen} {limit_ms} {flags}"
        )
        seq = (seq + 1) & 65535
        return packet

    command(GET_FEATURES)
    for payload in atlas_packets(indices, palette):
        command(WRITE_TEXTURE, payload)

    def scene(seconds):
        return prepare_scene(slug.triangles(seconds), BACKGROUND)

    def payload(s, b=...):
        return transfer_payload(
            prepare_transfer(s, base if b is ... else b, generation)
        )

    def commit(s, key=False):
        nonlocal generation, base
        seconds = s_seconds[generation]
        if slug.eyes is not None:
            command(
                WRITE_TEXTURE,
                palette_payload(
                    slug.eyes.palette_start, slug.eye_palette(seconds)
                ),
            )
            reference.ATLAS = decode(*slug.atlas(seconds))
        p = payload(s, None if key else base)
        generation += 1
        capture = f"build/stream_{generation}.rgb565"
        # Reference consumes original projected triangles, never decoded descriptors.
        reference.raster(
            pack_triangles(slug.triangles(s_seconds[generation - 1])),
            BACKGROUND,
        ).astype("<u2").tofile(capture)
        packet = command(FRAME_STREAM, p, capture=capture)
        base = s
        return packet, capture

    s_seconds = [0, 1 / 60, 4.2, 4.34]
    packet, capture = commit(scene(0), True)
    command(
        FRAME_STREAM, packet=packet, capture=capture
    )  # Lost ACK: same sequence, no new generation.
    raw = bytearray(cobs_decode(packet[:-1]))
    raw[-1] ^= 1
    command(FRAME_STREAM, status=8, packet=cobs_encode(raw) + b"\0")
    command(
        FRAME_STREAM, packet=packet, capture=capture
    )  # Lost ACK followed by a corrupted retry.
    command(GET_STATUS, flags=1)
    packet, capture = commit(scene(1 / 60))
    command(FRAME_STREAM, packet=packet, capture=capture)
    next_scene = scene(4.2)
    valid = payload(next_scene)
    # Good header and CRC, invalid codec control/source/run or extra bytes.
    command(FRAME_STREAM, valid[:8] + b"\x7f" + valid[9:], 2)
    command(FRAME_STREAM, valid[:8] + b"\x80\x00\x00", 2)
    command(FRAME_STREAM, valid[:8] + b"\x80\x00\x09", 2)
    command(FRAME_STREAM, valid + b"\x01", 2)
    command(FRAME_STREAM, valid[:-4], 2)
    bad = bytearray(valid)
    bad[4] ^= 1
    command(FRAME_STREAM, bytes(bad), 7)
    bad = bytearray(valid)
    bad[6] ^= 8
    command(FRAME_STREAM, bytes(bad), 7)
    # Correctly framed packet with a wrong CRC must return error 8 and allow retry.
    raw = bytearray(cobs_decode(encode_packet(FRAME_STREAM, seq, valid)[:-1]))
    raw[-1] ^= 1
    command(FRAME_STREAM, status=8, packet=cobs_encode(raw) + b"\0")
    # Truncated COBS packet: delimiter recovery and the 100 ms timeout path.
    truncated = encode_packet(FRAME_STREAM, seq, valid)[:90]
    command(FRAME_STREAM, status=-1, packet=truncated + b"\0")
    command(FRAME_STREAM, status=-2, packet=truncated)
    command(
        GET_STATUS, capture=capture
    )  # Every rejected upload preserves visible pixels.
    # A range-invalid descriptor and a bin referring to a missing triangle.
    records = list(next_scene.records)
    r = bytearray(records[0])
    struct.pack_into("<I", r, 8, 0)
    records[0] = bytes(r)
    command(
        FRAME_STREAM,
        payload(dataclasses.replace(next_scene, records=tuple(records))),
        5,
    )
    bins = bytearray(bins_image(next_scene))
    struct.pack_into("<H", bins, 6, 0x8000)
    badscene = dataclasses.replace(
        next_scene,
        bins=(bytes((0, 127)) + bins[:254], bytes((127, 113)) + bins[254:]),
    )
    command(FRAME_STREAM, payload(badscene), 5)
    commit(next_scene)
    commit(scene(4.34), True)
    # Continuous adjacent frames expose transport/validation throughput at 60 Hz.
    for i in range(args.continuous_frames):
        s = scene(5 + i / 60)
        p = payload(s)
        generation += 1
        command(FRAME_STREAM, p, limit_ms=17 if i else 0)
        base = s
    # Tiny static deltas while the renderer stays near its scanline limit.
    # Idle-slot baseline reads must drain the FIFO without stalling pixels.
    rect = lambda width, q, color, key: Triangle(
        (
            Vertex(0, 0, q, 0, 0),
            Vertex(width, 0, q, 0, 0),
            Vertex(0, 480, q, 0, 0),
        ),
        texture=None,
        rectangle=True,
        color=color,
        cache_key=key,
    )
    empty_face = Triangle(
        (Vertex(0, 0, 0.1, 0, 0),) * 3, texture=None, color=0
    )
    dense = [
        rect(RENDER_WIDTH, 0.1, 0x001F, "dense0"),
        rect(RENDER_WIDTH, 0.2, 0x07E0, "dense1"),
        rect(min(128, RENDER_WIDTH), 0.3, 0xF800, "dense2"),
    ]
    dense += [
        dataclasses.replace(empty_face, cache_key=("empty", i))
        for i in range(61)
    ]
    s = prepare_scene(dense, BACKGROUND)
    p = payload(s)
    generation += 1
    capture = f"build/stream_dense.rgb565"
    reference.raster(pack_triangles(dense), BACKGROUND).astype("<u2").tofile(
        capture
    )
    command(FRAME_STREAM, p, capture=capture)
    base = s
    lines.append(f"-4 delay - 126000 {generation}")
    for i in range(3):
        p = payload(s)
        generation += 1
        command(FRAME_STREAM, p, limit_ms=17 if i else 0)
    # Overloaded scenes commit; scanout truncates unfinished work safely.
    tri = Triangle(
        (
            Vertex(100, 100, 0.2, 0, 0),
            Vertex(180, 100, 0.16, 1, 0),
            Vertex(100, 160, 0.18, 0, 1),
        )
    )
    overloaded = prepare_scene([tri] * 32)
    p = payload(overloaded)
    generation += 1
    command(FRAME_STREAM, p)
    base = overloaded
    # All descriptor RAM banks, reordered source indices including index 63.
    tiny = [
        Triangle(
            (
                Vertex(4 + i % 8 * 28, 4 + i * 7, 0.2, 0, 0),
                Vertex(24 + i % 8 * 28, 4 + i * 7, 0.198, 1, 0),
                Vertex(4 + i % 8 * 28, 9 + i * 7, 0.199, 0, 1),
            ),
            cache_key=i,
        )
        for i in range(64)
    ]
    for ts in (tiny, list(reversed(tiny))):
        s = prepare_scene(ts, BACKGROUND)
        p = payload(s)
        generation += 1
        capture = f"build/stream_{generation}.rgb565"
        reference.raster(pack_triangles(ts), BACKGROUND).astype("<u2").tofile(
            capture
        )
        command(FRAME_STREAM, p, capture=capture)
        base = s
    # Reset during an unfinished stream, then recover with a complete keyframe.
    partial = encode_packet(FRAME_STREAM, seq, payload(scene(0)))[:90]
    command(FRAME_STREAM, status=-1, packet=partial)
    lines.append("-3 reset - -1 0")
    generation = 0
    base = None
    # Empty keyframe, then delta, exercise descriptor-free bin patches.
    empty = prepare_scene([], BACKGROUND)
    p = payload(empty, None)
    generation += 1
    command(FRAME_STREAM, p)
    base = empty
    p = payload(empty)
    generation += 1
    command(FRAME_STREAM, p)
    command(GET_STATUS, flags=1)
    args.output.write_text("\n".join(lines) + "\n")
    print(
        f"{len(lines)} commands; final generation {generation}, malformed/retry/delta/keyframe cases"
    )


if __name__ == "__main__":
    main()
