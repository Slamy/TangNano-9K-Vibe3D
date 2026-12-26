#!/usr/bin/env python3
"""Generate and summarize UART RTL timing samples across the slug orbit.

These are simulated FPGA clocks, not measurements of USB or PC scheduling.
"""

import argparse
import csv
from pathlib import Path
import statistics

from frame_codec import prepare_transfer, transfer_payload
from slug_demo import Slug, prepare_frame, DEFAULT_SCALE
from vibe3d import (
    FRAME_STREAM,
    GET_FEATURES,
    WRITE_TEXTURE,
    atlas_packets,
    encode_packet,
)
from vibe3d import palette_payload, Fog
from eye_lighting import EyePaletteUpdates


def generate(
    path,
    times,
    frames,
    fps,
    scale=DEFAULT_SCALE,
    eye_lighting=True,
    eye_hz=30.0,
    floor_scale=1.0,
    fog=None,
):
    slug = Slug(eye_lighting=eye_lighting, floor_scale=floor_scale, fog=fog)
    lines = []
    sequence = 0
    generation = 0
    base = None

    def command(op, body=b"", tag="startup"):
        nonlocal sequence
        packet = encode_packet(op, sequence, body)
        lines.append(f"0 {packet.hex()} - -1 {generation} 0 -1 {tag}")
        sequence = (sequence + 1) & 65535

    command(GET_FEATURES)
    for payload in atlas_packets(*slug.atlas()):
        command(WRITE_TEXTURE, payload)

    class PalettePort:
        def upload_palette(self, start, colors):
            command(WRITE_TEXTURE, palette_payload(start, colors), "eye")

    port = PalettePort()
    updates = (
        EyePaletteUpdates(slug.eyes.palette_start, slug.eye_palette(0), eye_hz)
        if slug.eyes is not None
        else None
    )
    for window, seconds in enumerate(times):
        # Prime the baseline immediately before each sampled window. Exclude
        # the jump/keyframe from the steady-state statistics.
        for i in range(-1, frames):
            frame = prepare_frame(slug, seconds + i / fps, 44, scale)
            transfer = prepare_transfer(frame.scene, base, generation)
            generation = (generation + 1) & 65535
            command(
                FRAME_STREAM,
                transfer_payload(transfer),
                f"{'warmup' if i < 0 else 'sample'}:{window}:{seconds + i / fps:.6f}",
            )
            if updates:
                updates.apply(port, frame.seconds, frame.eye_palette)
            base = frame.scene
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    print(
        f"{len(times)} windows, {frames} adjacent frames/window, scale {scale:g}; wrote {path}"
    )


def read_samples(path):
    rows = []
    for line in path.read_text().splitlines():
        if not line.startswith("PROFILE "):
            continue
        fields = dict(
            item.split("=", 1) for item in line.split()[1:] if "=" in item
        )
        tag = fields.get("tag", "").split(":")
        if len(tag) != 3 or tag[0] != "sample":
            continue
        row = {
            key: float(value) for key, value in fields.items() if key != "tag"
        }
        required = (
            "request_ms",
            "range_ms",
            "admission_ms",
            "present_wait_ms",
            "ack_ms",
            "total_ms",
            "wire_ms",
            "bytes",
        )
        if any(key not in row or row[key] < 0 for key in required):
            raise ValueError(
                "incomplete timing sample; rebuild the serial harness and run it with --profile"
            )
        row.update(window=int(tag[1]), seconds=float(tag[2]))
        period = row.get("frame_interval_ms", row["total_ms"])
        if period <= 0:
            period = row["total_ms"]
        row["period_ms"] = period
        row["preceding_gap_ms"] = max(0, period - row["total_ms"])
        # Earliest commit readiness, before waiting for VBlank. Keep UART
        # receive time separate from host write time, which can overlap it.
        row["ready_ms"] = (
            row["request_ms"] + row["range_ms"] + row["admission_ms"]
        )
        row["deadline_slack_ms"] = (
            1000 / 60
            - row["ready_ms"]
            - row["ack_ms"]
            - row["preceding_gap_ms"]
        )
        rows.append(row)
    if not rows:
        raise ValueError(
            f"no tagged timing samples in {path}; run the harness with --profile"
        )
    return rows


def summarize(rows, output=None):
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(
        "Simulated FPGA + UART only; excludes USB, host CPU and host pacing."
    )
    print(
        "orbit s  bytes  wire ms  range ms  prediction ms  VBlank ms  ACK ms  updates/s"
    )
    print(
        "ACK ms is encoding/transmission after commit, not the host's entire ACK wait."
    )
    for window in dict.fromkeys(r["window"] for r in rows):
        samples = [r for r in rows if r["window"] == window]
        avg = lambda key: statistics.mean(r[key] for r in samples)
        print(
            f"{samples[0]['seconds']:7.2f} {avg('bytes'):6.0f} {avg('wire_ms'):8.3f} "
            f"{avg('range_ms'):9.3f} {avg('admission_ms'):13.3f} "
            f"{avg('present_wait_ms'):10.3f} {avg('ack_ms'):7.3f} {1000 / avg('period_ms'):10.2f}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    g = sub.add_parser("generate")
    g.add_argument(
        "--output", type=Path, default=Path("build/profiling/orbit.commands")
    )
    g.add_argument(
        "--times",
        type=float,
        nargs="+",
        default=(0, 5, 10, 15, 20, 22, 24, 26, 28),
    )
    g.add_argument("--frames", type=int, default=6)
    g.add_argument("--fps", type=float, default=60)
    g.add_argument("--scale", type=float, default=DEFAULT_SCALE)
    g.add_argument(
        "--eye-lighting", action=argparse.BooleanOptionalAction, default=True
    )
    g.add_argument("--eye-light-hz", type=float, default=30.0)
    g.add_argument("--floor-scale", type=float, default=1.0)
    g.add_argument(
        "--fog", action=argparse.BooleanOptionalAction, default=False
    )
    g.add_argument("--fog-near", type=float, default=24.0)
    g.add_argument("--fog-far", type=float, default=64.0)
    s = sub.add_parser("summarize")
    s.add_argument("log", type=Path)
    s.add_argument("--csv", type=Path)
    args = parser.parse_args()
    if args.action == "generate":
        import math

        if (
            args.frames < 2
            or not math.isfinite(args.fps)
            or args.fps <= 0
            or not 0 < args.scale <= 1.5
            or any(not math.isfinite(t) or t < 0 for t in args.times)
        ):
            parser.error(
                "require at least two frames, positive finite fps, scale in (0,1.5] and nonnegative finite sample times"
            )
        if not math.isfinite(args.eye_light_hz) or args.eye_light_hz < 0:
            parser.error("eye light rate must be finite and nonnegative")
        try:
            generate(
                args.output,
                args.times,
                args.frames,
                args.fps,
                args.scale,
                args.eye_lighting,
                args.eye_light_hz,
                args.floor_scale,
                Fog(args.fog_near, args.fog_far) if args.fog else None,
            )
        except ValueError as error:
            parser.error(str(error))
    else:
        summarize(read_samples(args.log), args.csv)


if __name__ == "__main__":
    main()
