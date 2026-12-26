#!/usr/bin/env python3
"""CPU and exact UART request sizes for an unchanged slug orbit; no board needed."""

import argparse
import csv
from pathlib import Path
import statistics
from slug_demo import Slug, prepare_frame, DEFAULT_SCALE
from vibe3d import *
from frame_codec import transfer_payload
from eye_lighting import EyePaletteUpdates


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--frames", type=int, default=1800)
    p.add_argument("--fps", type=float, default=60)
    p.add_argument(
        "--csv",
        type=Path,
        help="write per-frame CPU stages and wire sizes across the orbit",
    )
    p.add_argument("--scale", type=float, default=DEFAULT_SCALE)
    p.add_argument(
        "--eye-lighting", action=argparse.BooleanOptionalAction, default=True
    )
    p.add_argument("--eye-light-hz", type=float, default=30.0)
    p.add_argument("--floor-scale", type=float, default=1.0)
    p.add_argument(
        "--fog", action=argparse.BooleanOptionalAction, default=False
    )
    p.add_argument("--fog-near", type=float, default=24.0)
    p.add_argument("--fog-far", type=float, default=64.0)
    args = p.parse_args()
    if args.frames < 2 or args.fps <= 0 or not 0 < args.scale <= 1.5:
        p.error("need at least two frames, positive fps and scale in (0,1.5]")
    try:
        slug = Slug(
            eye_lighting=args.eye_lighting,
            floor_scale=args.floor_scale,
            fog=Fog(args.fog_near, args.fog_far) if args.fog else None,
        )
    except ValueError as error:
        p.error(str(error))
    base = None
    stream = []
    legacy = []
    prepare = []
    rows = []
    sequence = 0

    class PalettePort:
        frame_bytes = 0

        def upload_palette(self, start, colors):
            nonlocal sequence
            self.frame_bytes += 1 + len(
                encode_packet(
                    WRITE_TEXTURE,
                    sequence & 65535,
                    palette_payload(start, colors),
                )
            )
            sequence += 1

    port = PalettePort()
    updates = (
        EyePaletteUpdates(
            slug.eyes.palette_start, slug.eye_palette(0), args.eye_light_hz
        )
        if slug.eyes is not None
        else None
    )
    for i in range(args.frames):
        frame = prepare_frame(
            slug, i / args.fps, 44, args.scale, base, i & 65535
        )
        s = frame.scene
        frame_bytes = 1 + len(
            encode_packet(
                FRAME_STREAM,
                sequence & 65535,
                transfer_payload(frame.transfer),
            )
        )
        sequence += 1
        port.frame_bytes = 0
        changed = bool(
            updates and updates.apply(port, frame.seconds, frame.eye_palette)
        )
        stream.append(frame_bytes + port.frame_bytes)
        requests = [(BEGIN_SCENE, struct.pack("<H", s.background))]
        requests.extend(
            (DRAW_PREPARED, b"".join(s.records[j : j + 2]))
            for j in range(0, len(s.records), 2)
        )
        requests.extend((WRITE_BINS, b) for b in s.bins)
        requests.append((PRESENT, b""))
        legacy.append(
            sum(1 + len(encode_packet(op, 0, b)) for op, b in requests)
            + port.frame_bytes
        )
        prepare.append(frame.prepare_ms)
        base = s
        rows.append(
            dict(
                seconds=i / args.fps,
                primitives=len(s.records),
                prepare_ms=frame.prepare_ms,
                cpu_ms=frame.cpu_ms,
                geometry_ms=frame.geometry_ms,
                pack_ms=s.packing_ms,
                patch_ms=frame.patch_ms,
                stream_bytes=stream[-1],
                legacy_bytes=legacy[-1],
                eye_palette_bytes=port.frame_bytes,
                eye_palette_updates=int(changed),
                wire_ms=stream[-1] * 10000 / BAUD,
            )
        )

    def summary(xs):
        return f"mean {statistics.mean(xs):.2f}, p95 {sorted(xs)[int(0.95 * (len(xs) - 1))]:.2f}, max {max(xs):.2f}"

    print(
        f"{args.frames} frames at {args.fps:g} FPS; full width {RENDER_WIDTH}, body LOD 44, scale {args.scale:g}, Gouraud, wrapped grass"
    )
    print(
        f"Floor scale {args.floor_scale:g}; black fog "
        + (f"{args.fog_near:g}..{args.fog_far:g}" if args.fog else "off")
    )
    print("Stream request bytes:", summary(stream))
    print("Legacy request bytes:", summary(legacy))
    print(
        "Stream request wire ms:", summary([b * 10000 / BAUD for b in stream])
    )
    print("Preparation + patch ms:", summary(prepare))
    print(
        f"Eye palette: {sum(r['eye_palette_updates'] for r in rows)} updates, {sum(r['eye_palette_bytes'] for r in rows)} request bytes; extra ACK/USB latency excluded"
    )
    for key in ("geometry_ms", "pack_ms", "patch_ms"):
        print(key + ":", summary([r[key] for r in rows]))
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(
        "Wire sizes include COBS, CRC and delimiters; timings exclude USB, ACK and FPGA validation/VBlank."
    )


if __name__ == "__main__":
    main()
