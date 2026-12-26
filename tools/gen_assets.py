#!/usr/bin/env python3
"""Deterministic initialization files; run from the project root."""

import math
from pathlib import Path


def emit(name, values, width):
    Path("assets").mkdir(exist_ok=True)
    Path("assets", name).write_text(
        "".join(
            f"{v & ((1 << width) - 1):0{(width + 3) // 4}x}\n" for v in values
        )
    )


emit(
    "sine.hex",
    [round(math.sin(2 * math.pi * i / 512) * 16384) for i in range(512)],
    16,
)
# Midpoint sampling of normalized q in [2**17, 2**18).
emit(
    "reciprocal.hex",
    [round((1 << 34) / ((1 << 17) + 128 * i + 64)) for i in range(1024)],
    18,
)
texture = []
for y in range(64):
    for x in range(64):
        rgb = (210, 210, 210) if ((x // 8) ^ (y // 8)) & 1 else (48, 64, 96)
        if x % 8 == 0 or y % 8 == 0:
            rgb = (12, 16, 24)
        if x < 3 or y < 3:
            rgb = (240, 180, 32)
        if x > 60 or y > 60:
            rgb = (24, 180, 230)
        if x < 12 and y < 12:
            rgb = (240, 40, 40)
        if x > 51 and y < 12:
            rgb = (40, 230, 60)
        r, g, b = rgb
        texture.append(((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3))
emit("texture.hex", texture, 16)

# Three persistent diagnostic textures, each exactly 4096 RGB565 texels.
emit(
    "textures.hex",
    texture
    + [((c & 31) << 11) | (c & 2016) | ((c >> 11) & 31) for c in texture]
    + [c ^ 0x7BEF for c in texture],
    16,
)

all_textures = [
    int(s, 16) for s in Path("assets/textures.hex").read_text().split()
]
for slot in range(3):
    emit(
        f"texture_{slot}.hex",
        all_textures[slot * 4096 : (slot + 1) * 4096],
        16,
    )

# One shared indexed atlas. Three diagnostic tiles are only host-side regions.
from atlas import encode
import numpy as np

colors = np.zeros((160, 128), dtype=np.uint16)
for slot in range(3):
    x, y = (slot % 2) * 64, (slot // 2) * 64
    colors[y : y + 64, x : x + 64] = np.array(
        all_textures[slot * 4096 : (slot + 1) * 4096]
    ).reshape(64, 64)
indices, palette = encode(colors)
emit("atlas.hex", indices, 8)
emit("palette.hex", np.frombuffer(palette, dtype="<u2"), 16)
for bank in range(5):
    emit(f"atlas_{bank}.hex", indices[bank * 4096 : (bank + 1) * 4096], 8)
