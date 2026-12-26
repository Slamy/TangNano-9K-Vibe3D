"""Palette-lit sphere impostors; all lighting work stays on the host."""

import math
import numpy as np

EYE_RECT = (0, 128, 32, 32)
NORMAL_COUNT = 24


class SphereEyes:
    def __init__(self, indices, palette):
        source = np.frombuffer(indices, dtype=np.uint8).reshape(160, 128)
        colors = np.frombuffer(palette, dtype="<u2")[source]
        x, y, w, h = EYE_RECT
        outside = np.ones(source.shape, dtype=bool)
        outside[y : y + h, x : x + w] = False
        opaque = colors[y : y + h, x : x + w] != 0
        # Compact only the immutable body/grass colours. Eye normals need
        # exclusive indices, even when two normals currently have equal RGB.
        fixed = np.union1d(np.array([0], dtype=np.uint16), colors[outside])
        self.palette_start = len(fixed)
        if self.palette_start + NORMAL_COUNT > 256:
            raise ValueError(
                "atlas has insufficient palette space for 24 eye normals"
            )
        self.base_palette = np.zeros(256, dtype="<u2")
        self.base_palette[: len(fixed)] = fixed
        atlas = np.zeros(source.shape, dtype=np.uint8)
        atlas[outside] = np.searchsorted(fixed, colors[outside]).astype(
            np.uint8
        )

        rows, cols = np.indices((h, w))
        nx = (cols + 0.5) * 2 / w - 1
        ny = 1 - (rows + 0.5) * 2 / h
        radius = np.sqrt(nx * nx + ny * ny)
        nx /= np.maximum(1, radius)
        ny /= np.maximum(1, radius)
        normals = np.stack(
            (nx, ny, np.sqrt(np.maximum(0, 1 - nx * nx - ny * ny))), axis=-1
        )[opaque]
        # Deterministic farthest-point seeds, followed by spherical k-means.
        centers = [normals[np.argmax(normals[:, 2])]]
        for _ in range(NORMAL_COUNT - 1):
            centers.append(
                normals[
                    np.argmin(np.max(normals @ np.array(centers).T, axis=1))
                ]
            )
        centers = np.array(centers)
        for _ in range(24):
            groups = np.argmax(normals @ centers.T, axis=1)
            updated = np.array(
                [normals[groups == i].sum(axis=0) for i in range(NORMAL_COUNT)]
            )
            lengths = np.linalg.norm(updated, axis=1)
            updated[lengths == 0] = centers[lengths == 0]
            lengths[lengths == 0] = 1
            updated /= lengths[:, None]
            if np.allclose(updated, centers, atol=1e-8):
                break
            centers = updated
        self.normals = centers
        nearest = np.argsort(-(normals @ centers.T), axis=1)[:, :2]
        a, b = centers[nearest[:, 0]], centers[nearest[:, 1]]
        delta = b - a
        blend = np.clip(
            np.sum((normals - a) * delta, axis=1)
            / np.maximum(np.sum(delta * delta, axis=1), 1e-30),
            0,
            1,
        )
        bayer = np.array(
            ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
        )
        threshold = ((bayer[rows % 4, cols % 4] + 0.5) / 16)[opaque]
        groups = np.where(blend > threshold, nearest[:, 1], nearest[:, 0])
        tile = atlas[y : y + h, x : x + w]
        tile[opaque] = (self.palette_start + groups).astype(np.uint8)
        self.indices = atlas.tobytes()

    def shades(self, light, ambient, diffuse, enabled=True):
        if enabled:
            light = np.asarray(light, dtype=float)
            light = light / np.linalg.norm(light)
            ndotl = np.maximum(0, self.normals @ light)
            half = light + np.array((0, 0, 1.0))
            half /= max(float(np.linalg.norm(half)), 1e-30)
            specular = (
                0.15 * np.maximum(0, self.normals @ half) ** 16 * (ndotl > 0)
            )
            intensity = np.clip(ambient + diffuse * ndotl + specular, 0, 1)
        else:
            intensity = np.ones(NORMAL_COUNT)
        # RGB565 zero is the hardware colour key. Opaque normals must stay
        # nonzero even with zero ambient light or a light behind the eye.
        gray = np.clip(np.rint(intensity * 255), 8, 255).astype(np.uint16)
        return (
            (((gray >> 3) << 11) | ((gray >> 2) << 5) | (gray >> 3))
            .astype("<u2")
            .tobytes()
        )

    def atlas(self, shades):
        if len(shades) != 2 * NORMAL_COUNT:
            raise ValueError("eye palette needs 24 RGB565 entries")
        palette = self.base_palette.copy()
        palette[self.palette_start : self.palette_start + NORMAL_COUNT] = (
            np.frombuffer(shades, dtype="<u2")
        )
        return self.indices, palette.tobytes()


class EyePaletteUpdates:
    """Rate-limit palette uploads by animation-time buckets, without drift."""

    def __init__(self, start, initial, rate=30.0):
        if not math.isfinite(rate) or rate < 0:
            raise ValueError(
                "eye light update rate must be finite and nonnegative"
            )
        self.start, self.previous, self.rate = start, initial, rate
        self.bucket = None

    def apply(self, client, seconds, shades):
        if not self.rate or not shades:
            return False
        bucket = math.floor(seconds * self.rate + 1e-8)
        if bucket == self.bucket:
            return False
        if shades != self.previous:
            client.upload_palette(self.start, shades)
            self.previous = shades
            self.bucket = bucket
            return True
        self.bucket = bucket
        return False
