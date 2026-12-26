#!/usr/bin/env python3
"""Slug UART fixtures and a conservative offline scanline workload estimate."""

from pathlib import Path
import struct
import numpy as np
from slug_demo import Slug, BACKGROUND, DEFAULT_SCALE
from vibe3d import *


def subframe_budget_times():
    """Dense expensive-angle samples across differing animation phases."""
    for orbit in range(0, 41, 5):
        for i in range(240):
            yield orbit * 30 + 19.5 + i / 120 + 0.0037


def budget_bound(records):
    """Conservative sampled workload estimate, including bin misses.

    This is only an offline profiling aid; the FPGA's cycle-exact validator
    remains authoritative. Preparation and fragment issue run concurrently;
    spans preserve order and leave twelve clocks for shader depth writes.
    """
    sy = np.arange(480) * 16 + 8
    cost = np.full(480, 15, dtype=np.int64)
    # Clearing starts with the line request and overlaps bin/descriptor work.
    # Include dispatch/counter handoff and the FPGA admission margin.
    fragment_ready = np.full(480, RENDER_WIDTH // 2 + 4, dtype=np.int64)
    fetch_time = np.full(480, 14, dtype=np.int64)
    highest = np.full(480, -1, dtype=np.int64)
    for index, record in enumerate(records):
        x, y, *_ = np.array(
            [
                struct.unpack_from("<hhIII", record, 2 + 16 * i)
                for i in range(3)
            ]
        ).T
        if (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0]) < 16:
            continue
        first = (min(y) + 7) // 16
        last = (max(y) - 8) // 16
        if first > last:
            continue
        binned = (np.arange(480) // 8 >= first // 8) & (
            np.arange(480) // 8 <= last // 8
        )
        # Fetch scans candidate bits independently and has one buffered slot.
        fetch_time += binned * (index - highest - 1)
        highest[binned] = index
        rect = bool(record[1] & 2)
        active = binned & (sy >= min(y)) & (sy < max(y))
        fetch_time += 6 * (binned & ~active)
        lo = np.zeros(480, dtype=np.int64)
        hi = np.full(480, RENDER_WIDTH - 1, dtype=np.int64)
        if rect:
            lo[:] = (x[0] + 7) // 16
            hi[:] = (x[1] - 9) // 16
            overhead = 11
        else:
            overhead = np.full(480, 12, dtype=np.int64)
            for a, b in ((0, 1), (1, 2), (2, 0)):
                A = int(y[a] - y[b])
                B = int(x[b] - x[a])
                C = int(x[a] * y[b] - x[b] * y[a])
                inclusive = y[b] < y[a] or (y[b] == y[a] and x[b] > x[a])
                d = B * sy + C + A * 8 - (not inclusive)
                if A > 0:
                    lo = np.maximum(lo, -(d // (A * 16)))
                elif A < 0:
                    hi = np.minimum(hi, d // (-A * 16))
                crossing = (sy >= y[a]) != (sy >= y[b])
                overhead += np.where(crossing, 12, 2)
        span = np.maximum(0, hi - lo + 1)
        drawing = active & (span > 0)
        # A completed read needs one clock before consumption, but a
        # descriptor already buffered can be taken on the first ready clock.
        take = np.maximum(cost, fetch_time + 28)
        fetch_time = np.where(active, take + 1, fetch_time)
        dispatch = np.maximum(
            take + overhead - (4 if (record[0] & 3) in (2, 3) else 0),
            fragment_ready,
        )
        cost = np.where(
            drawing, dispatch + 2, np.where(active, take + overhead - 8, cost)
        )
        fragment_ready = np.where(
            drawing, dispatch + span + 13, fragment_ready
        )
    # Include end-of-fetch handoff, final drain and admission counter margin.
    cost = np.maximum(np.maximum(cost, fragment_ready), fetch_time) + 7
    return int(max(cost))


def main():
    import serial_fixtures as reference
    from frame_codec import prepare_transfer, transfer_payload

    slug = Slug()
    indices, palette = slug.atlas()
    from atlas import decode

    reference.ATLAS = decode(indices, palette)
    commands = []
    sequence = 20000
    generation = 0
    base = None

    def command(op, payload=b"", status=0, capture="-"):
        nonlocal sequence
        commands.append(
            f"{status} {encode_packet(op, sequence, payload).hex()} {capture}"
        )
        sequence += 1

    command(GET_FEATURES)
    for payload in atlas_packets(indices, palette):
        command(WRITE_TEXTURE, payload)
    times = [i / 20 for i in range(720)] + list(subframe_budget_times())
    poses = sorted(
        (
            (budget_bound(pack_triangles(slug.triangles(seconds))), seconds)
            for seconds in times
        ),
        reverse=True,
    )
    worst = poses[0]
    print(
        f"Sampled estimate over {len(times)} poses / multiple animation phases: {worst[0]} clocks at {worst[1]:.6f}s"
    )
    selected = (0, worst[1], 1.068, 4.2, 4.34, 20.1287)
    selected = [(seconds, DEFAULT_SCALE) for seconds in selected]
    selected += [(seconds, 0.30) for seconds in (0, worst[1], 4.2, 4.34)]

    for i, (seconds, scale) in enumerate(selected):
        if slug.eyes is not None:
            command(
                WRITE_TEXTURE,
                palette_payload(
                    slug.eyes.palette_start, slug.eye_palette(seconds)
                ),
            )
            reference.ATLAS = decode(*slug.atlas(seconds))
        triangles = slug.triangles(seconds, scale=scale)
        records = pack_triangles(triangles)
        scene = prepare_scene(triangles, BACKGROUND)
        payload = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        base = scene
        capture = f"build/slug_{i}.rgb565"
        reference.raster(records, BACKGROUND).astype("<u2").tofile(capture)
        # Check admission as well as pixels; modified assets or settings can
        # still exceed the budget even though the default sampled orbit fits.
        command(FRAME_STREAM, payload, capture=capture)
        print(
            f"Fixture {i}: {seconds:.2f}s, {len(records)} primitives, bound {budget_bound(records)} clocks"
        )
    Path("build/slug.commands").write_text("\n".join(commands) + "\n")
    slug.preview("build/slug.png")


if __name__ == "__main__":
    main()
