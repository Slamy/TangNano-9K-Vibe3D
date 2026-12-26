#!/usr/bin/env python3
"""Animated PS1Slug showcase over UART, or an offline --preview image."""

import argparse
from demo_timing import uses_ack_pacing
from display_aspect import (
    add_aspect_argument,
    horizontal_factor,
    preview_width,
)
import csv
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
import multiprocessing
from dataclasses import dataclass
import json
import math
from pathlib import Path
import time
import numpy as np
from vibe3d import (
    RENDER_WIDTH,
    Client,
    DeviceError,
    FEATURE_COLOR_KEY,
    FEATURE_RECTANGLE,
    FEATURE_PREPARED,
    FEATURE_MATERIAL,
    FEATURE_ATLAS,
    FEATURE_GOURAUD,
    FEATURE_WRAP,
    FEATURE_PIXEL_FOG,
    FEATURE_FOG_DITHER,
    face_light,
    Triangle,
    Vertex,
    Fog,
    PreparedScene,
    prepare_scene,
    GPU_80,
    gpu_config,
)
from clipping import clip_polygon
from atlas import uv as atlas_uv, decode as decode_atlas, GRASS_RECT
from eye_lighting import SphereEyes, EyePaletteUpdates

ASSETS = Path(__file__).resolve().parents[1] / "assets/slug"
BACKGROUND = 0x1083
DEFAULT_SCALE = 0.60
WIREFRAME_BACK_LIGHT = 48 / 128
CAMERA_PERIOD = 30.0


def rotation(axis, angle):
    c, s = math.cos(angle), math.sin(angle)
    r = np.eye(4)
    a, b = ((1, 2), (2, 0), (0, 1))[axis]
    r[a, a] = r[b, b] = c
    r[a, b] = -s
    r[b, a] = s
    return r


def blink(seconds):
    # The PS1 animation squashes the 3D pupils, leaving the eye billboards round.
    t = seconds % 6
    if t < 4:
        return 1.0
    index = int((t - 4) * 15)
    return 2.0 ** -(0, 1, 2, 3, 3, 3, 2, 1, 0)[index] if index < 9 else 1.0


class Slug:
    def __init__(
        self,
        assets=ASSETS,
        lighting=True,
        light_direction=(0.6, -0.8, 1.0),
        ambient=0.25,
        diffuse=0.75,
        shading="gouraud",
        floor_repeat=4.0,
        light_speed=-2.0,
        eye_lighting=True,
        floor_scale=None,
        fog=None,
        wireframe=False,
        config=GPU_80,
        aspect="4:3",
    ):
        self.aspect = aspect
        self.x_factor = horizontal_factor(aspect)
        self.wireframe = bool(wireframe)
        self.config = gpu_config(config)
        if self.wireframe and fog is not None:
            raise ValueError("wireframe requires fog to be disabled")
        if not self.wireframe and self.config.atlas_height != 160:
            raise ValueError(
                "The textured slug demo requires the 80-slot GPU preset with its 128x160 atlas."
            )
        self.azimuth = 1.2
        self.elevation = 0.5
        self.roll = 0.0
        self.appendage_lod = 20
        self.lighting = lighting and not self.wireframe
        if fog is not None and not isinstance(fog, Fog):
            raise ValueError("fog must be a Fog configuration")
        self.fog = fog
        self.background = (
            0 if fog is not None or self.wireframe else BACKGROUND
        )
        if shading not in ("flat", "gouraud"):
            raise ValueError("shading must be flat or gouraud")
        self.shading = shading
        if not math.isfinite(floor_repeat) or floor_repeat < 0:
            raise ValueError("floor repeat must be finite and nonnegative")
        self.floor_repeat = floor_repeat
        if floor_scale is None:
            floor_scale = 0.55 if self.wireframe else 1.0
        if not math.isfinite(floor_scale) or floor_scale <= 0:
            raise ValueError("floor scale must be finite and positive")
        self.floor_scale = floor_scale
        self.light_direction = tuple(light_direction)
        if not math.isfinite(light_speed):
            raise ValueError("light speed must be finite")
        self.light_speed = light_speed
        self.ambient, self.diffuse = ambient, diffuse
        # Validate even when lighting is disabled; configuration errors should
        # be caught before a UART connection or texture upload.
        face_light(
            ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
            self.light_direction,
            ambient,
            diffuse,
        )
        self.assets = Path(assets)
        self.model = json.loads((self.assets / "model.json").read_text())
        self.local = np.array(self.model["local"])
        self.inverse_bind = np.array(self.model["inverse_bind"])
        self.meshes = {
            key: (
                np.c_[mesh["positions"], np.ones(len(mesh["positions"]))],
                np.array(mesh["weights"]),
                np.array(mesh["faces"]),
                np.array(
                    [
                        [atlas_uv(u, v, 0, 0, 128, 128) for u, v in faceuv]
                        for faceuv in mesh["uv"]
                    ]
                ),
            )
            for key, mesh in self.model["body"].items()
        }
        self._original_atlas = (
            (self.assets / "atlas.bin").read_bytes(),
            (self.assets / "palette.bin").read_bytes(),
        )
        self.eyes = (
            SphereEyes(*self._original_atlas)
            if eye_lighting and not self.wireframe
            else None
        )

    def camera_basis(self, seconds):
        azimuth = self.azimuth + seconds * 2 * math.pi / CAMERA_PERIOD
        toward = np.array(
            [
                math.cos(azimuth) * math.cos(self.elevation),
                math.sin(azimuth) * math.cos(self.elevation),
                math.sin(self.elevation),
            ]
        )
        right = np.cross([0, 0, 1], toward)
        right /= np.linalg.norm(right)
        up = np.cross(toward, right)
        return (
            right * math.cos(self.roll) + up * math.sin(self.roll),
            up * math.cos(self.roll) - right * math.sin(self.roll),
            toward,
        )

    def eye_palette(self, seconds):
        if self.eyes is None:
            return b""
        right, up, toward = self.camera_basis(seconds)
        light = np.array(self.light_direction_at(seconds))
        local = (light @ right, light @ up, light @ toward)
        return self.eyes.shades(
            local, self.ambient, self.diffuse, self.lighting
        )

    def light_direction_at(self, seconds):
        """Rotate the initial world-space direction about +Z using elapsed time."""
        angle = seconds * 2 * math.pi / CAMERA_PERIOD * self.light_speed
        c, s = math.cos(angle), math.sin(angle)
        x, y, z = self.light_direction
        return (c * x - s * y, s * x + c * y, z)

    def shade(self, world_points, seconds=0.0):
        return (
            face_light(
                world_points,
                self.light_direction_at(seconds),
                self.ambient,
                self.diffuse,
            )
            if self.lighting
            else 1.0
        )

    def vertex_lighting(self, points, faces, seconds=0.0):
        # Area-weighted shared normals smooth lighting across UV seams without
        # smoothing the geometry. Recompute after skinning and nonuniform scale.
        normals = np.zeros_like(points)
        face_normals = np.cross(
            points[faces[:, 1]] - points[faces[:, 0]],
            points[faces[:, 2]] - points[faces[:, 0]],
        )
        for corner in range(3):
            np.add.at(normals, faces[:, corner], face_normals)
        lengths = np.linalg.norm(normals, axis=1)
        normals /= np.maximum(lengths[:, None], 1e-30)
        light = np.array(self.light_direction_at(seconds))
        light /= np.linalg.norm(light)
        return np.clip(
            self.ambient + self.diffuse * np.maximum(0, normals @ light), 0, 1
        )

    def body_positions(self, seconds, lod):
        points, weights, _, _ = self.meshes[str(lod)]
        worlds = []
        for i, matrix in enumerate(self.local):
            if i:
                matrix = matrix @ rotation(0, 0.10 * math.sin(seconds * 1.1))
            worlds.append(matrix if not i else worlds[-1] @ matrix)
        matrices = np.array(worlds) @ self.inverse_bind
        transformed = np.einsum("jab,vb->vja", matrices, points)
        return np.einsum("vj,vja->va", weights, transformed)[:, :3]

    def triangles(self, seconds, lod=44, scale=DEFAULT_SCALE):
        # Natural model coordinates: +X is the head, +Z is up. Correct for
        # the 2.5:1 aspect of each render sample in 640x480 output.
        right, up, toward = self.camera_basis(seconds)
        center = np.array([-5.3, 0, 1.25])
        distance = 24.0
        focal = 1000.0 * scale
        stretch = math.sin(seconds * 2 * math.pi / (256 / 59.94006))
        deform = np.array([1.0, 1 + 0.125 * stretch, 1 - 0.125 * stretch])
        triangles = []

        def camera(points):
            relative = np.array(points) * deform - center
            return np.column_stack(
                (relative @ right, relative @ up, distance - relative @ toward)
            )

        def emit(
            points,
            uv,
            texture=0,
            key=False,
            cull=True,
            color=0xFFFF,
            light=1.0,
            vertex_lights=None,
            wrap=None,
            cache_key=None,
        ):
            wire_face = self.wireframe and (
                cache_key is None or cache_key[0] != "ground"
            )
            if wire_face:
                uv = self.wire_uvs()
                texture, key, color, vertex_lights, wrap = (
                    0,
                    True,
                    0xFFFF,
                    None,
                    None,
                )
            p = camera(points)
            if cull or wire_face:
                a, b = p[1] - p[0], p[2] - p[0]
                determinant = (
                    (a[1] * b[2] - a[2] * b[1]) * p[0, 0]
                    + (a[2] * b[0] - a[0] * b[2]) * p[0, 1]
                    + (a[0] * b[1] - a[1] * b[0]) * p[0, 2]
                )
                if wire_face:
                    if determinant == 0:
                        return
                    light = 1.0 if determinant > 0 else WIREFRAME_BACK_LIGHT
                elif determinant <= 0:
                    return
            polygon = clip_polygon(
                [
                    (*point, *tex, float(gain))
                    for point, tex, gain in zip(
                        p,
                        uv,
                        vertex_lights
                        if vertex_lights is not None
                        else (1, 1, 1),
                    )
                ],
                lambda a: a[2] - 0.1,
            )
            polygon = [
                (
                    RENDER_WIDTH / 2
                    + focal * (RENDER_WIDTH / 640) * self.x_factor * x / z,
                    240 - focal * y / z,
                    1 / z,
                    u / z,
                    v / z,
                    gain,
                )
                for x, y, z, u, v, gain in polygon
            ]
            for d in (
                lambda a: a[0],
                lambda a: RENDER_WIDTH - a[0],
                lambda a: a[1],
                lambda a: 480 - a[1],
            ):
                if polygon:
                    polygon = clip_polygon(polygon, d)
            for i in range(1, len(polygon) - 1):
                vertices = tuple(
                    Vertex(x, y, q, uq / q, vq / q, gain)
                    for x, y, q, uq, vq, gain in (
                        polygon[0],
                        polygon[i],
                        polygon[i + 1],
                    )
                )
                triangles.append(
                    Triangle(
                        vertices,
                        texture,
                        key,
                        color=color,
                        light=light,
                        gouraud=vertex_lights is not None,
                        wrap=wrap,
                        cache_key=(*cache_key, i - 1)
                        if cache_key is not None
                        else None,
                    )
                )

        ground = (
            np.array(
                [[-9, -9, 0], [9, -9, 0], [9, 9, 0], [-9, 9, 0]], dtype=float
            )
            * self.floor_scale
        )
        ground[:, 0] -= 5
        ground /= deform
        # Keep the tile anchored in world space as the ground grows.
        uv_offset = (1 - self.floor_scale) / 2
        tile = (
            (64, self.config.atlas_height - 32, 32, 32)
            if self.wireframe
            else GRASS_RECT
        )
        ground_uv = [
            (
                (u * self.floor_scale + uv_offset) * self.floor_repeat,
                (v * self.floor_scale + uv_offset) * self.floor_repeat,
            )
            if self.floor_repeat
            else atlas_uv(u, v, *tile, atlas_height=self.config.atlas_height)
            for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))
        ]
        for face in ((0, 1, 2), (0, 2, 3)):
            emit(
                ground[list(face)],
                [ground_uv[i] for i in face],
                0,
                self.wireframe,
                False,
                light=1.0
                if self.wireframe
                else self.shade(ground[list(face)] * deform, seconds),
                wrap=tile if self.floor_repeat else None,
                cache_key=("ground", face),
            )
        _, _, faces, uvs = self.meshes[str(lod)]
        if self.wireframe:
            uvs = [self.wire_uvs() for _ in faces]
        positions = self.body_positions(seconds, lod)
        gouraud = self.lighting and self.shading == "gouraud"
        vertex_lights = (
            self.vertex_lighting(positions * deform, faces, seconds)
            if gouraud
            else np.ones(len(positions))
        )
        body_camera = camera(positions)
        if np.all(body_camera[:, 2] >= 0.1):
            sx = (
                RENDER_WIDTH / 2
                + focal
                * (RENDER_WIDTH / 640)
                * self.x_factor
                * body_camera[:, 0]
                / body_camera[:, 2]
            )
            sy = 240 - focal * body_camera[:, 1] / body_camera[:, 2]
            inside = np.all(
                (sx >= 0) & (sx <= RENDER_WIDTH) & (sy >= 0) & (sy <= 480)
            )
        else:
            inside = False
        if inside:
            # Project shared vertices once. Most showcase poses need no clipping;
            # avoid 44 camera transforms and five polygon-clip passes per face.
            q = 1 / body_camera[:, 2]
            fx, fy = sx[faces], sy[faces]
            area = (fx[:, 1] - fx[:, 0]) * (fy[:, 2] - fy[:, 0]) - (
                fx[:, 2] - fx[:, 0]
            ) * (fy[:, 1] - fy[:, 0])
            for i in np.flatnonzero(area != 0 if self.wireframe else area < 0):
                vertices = tuple(
                    Vertex(
                        float(sx[v]),
                        float(sy[v]),
                        float(q[v]),
                        float(u * q[v] / q[v]),
                        float(w * q[v] / q[v]),
                        float(vertex_lights[v]),
                    )
                    for v, (u, w) in zip(faces[i], uvs[i])
                )
                light = (
                    (1.0 if area[i] < 0 else WIREFRAME_BACK_LIGHT)
                    if self.wireframe
                    else (
                        1.0
                        if gouraud
                        else self.shade(positions[faces[i]] * deform, seconds)
                    )
                )
                triangles.append(
                    Triangle(
                        vertices,
                        color_key=self.wireframe,
                        light=light,
                        gouraud=gouraud,
                        cache_key=("body", lod, int(i), 0),
                    )
                )
        else:
            for index, (face, uv) in enumerate(zip(faces, uvs)):
                emit(
                    positions[face],
                    uv,
                    light=1.0
                    if gouraud
                    else self.shade(positions[face] * deform, seconds),
                    vertex_lights=vertex_lights[face] if gouraud else None,
                    cache_key=("body", lod, index),
                )
        appendage_lod = self.appendage_lod
        for side in (-1, 1):
            upper = (rotation(0, -side * 0.460194) @ rotation(1, 0.306796))[
                :3, :3
            ]
            anchor = np.array([0, side * 0.5, 1.0])
            # Original octagonal stalk, reduced to four sides for the low LODs.
            if appendage_lod == 44:
                stalk = self.model["stalk"]
                sp = np.array(stalk["positions"]) * 1.25
                sf = stalk["faces"]
            else:
                original = np.array(self.model["stalk"]["positions"]) * 1.25
                radius = np.max(original[:, 0])
                low, high = original[:, 2].min(), original[:, 2].max()
                sp = np.array(
                    [
                        (radius * math.cos(a), radius * math.sin(a), z)
                        for z in (low, high)
                        for a in np.arange(4) * math.pi / 2
                    ]
                )
                sf = [
                    f
                    for j in range(4)
                    for f in (
                        (j, (j + 1) % 4, j + 4),
                        ((j + 1) % 4, (j + 1) % 4 + 4, j + 4),
                    )
                ]
            if appendage_lod <= 20:
                # Coarse stalk: a camera-facing ribbon at the original endpoints.
                low, high = sp[:, 2].min(), sp[:, 2].max()
                axis = upper[:, 2]
                across = np.cross(axis, toward)
                across /= np.linalg.norm(across)
                radius = np.max(np.linalg.norm(sp[:, :2], axis=1))
                ends = [anchor + axis * z for z in (low, high)]
                sp = np.array(
                    [
                        ends[0] - across * radius,
                        ends[0] + across * radius,
                        ends[1] + across * radius,
                        ends[1] - across * radius,
                    ]
                )
                sf = [(0, 1, 2), (0, 2, 3)]
            else:
                sp = sp @ upper.T + anchor
            for face in sf:
                points = sp[list(face)]
                brightness = (
                    1.0
                    if self.wireframe
                    else face_light(
                        points * deform,
                        light_direction=(0.2, -0.4, 0.8944),
                        ambient=7 / 15,
                        diffuse=7 / 15,
                    )
                )
                emit(
                    points,
                    [(0, 0)] * 3,
                    None,
                    cull=appendage_lod > 20,
                    color=0,
                    light=brightness,
                    cache_key=("stalk", side, appendage_lod, tuple(face)),
                )
            eye_center = upper @ np.array([0, 0, 2.15]) + anchor
            # Deform the center with the body but keep the billboard circular
            # in camera space. Undo deform on offsets before the common camera.
            corners = [
                eye_center + (right * x + up * y) / deform
                for x, y in (
                    (-0.9, 0.9),
                    (0.9, 0.9),
                    (0.9, -0.9),
                    (-0.9, -0.9),
                )
            ]
            p = camera(corners)
            # A single axis-aligned sprite avoids six per-line edge divisions.
            q = 1 / p[0, 2]
            x0, x1 = (
                RENDER_WIDTH / 2
                + focal
                * (RENDER_WIDTH / 640)
                * self.x_factor
                * p[[0, 1], 0]
                * q
            )
            y0, y1 = 240 - focal * p[[0, 3], 1] * q
            # Clip the rectangle by interpolating its UV endpoints.
            left, rect_right = max(0.0, x0), min(float(RENDER_WIDTH), x1)
            top, bottom = max(0.0, y0), min(480.0, y1)
            if left < rect_right and top < bottom:
                u0, u1 = (left - x0) / (x1 - x0), (rect_right - x0) / (x1 - x0)
                v0, v1 = (top - y0) / (y1 - y0), (bottom - y0) / (y1 - y0)
                if self.wireframe:
                    # The bottom-right tile lies outside every triangle's UV
                    # domain and supplies a transparent circular eye outline.
                    eye_x, eye_y = 96, self.config.atlas_height - 32
                    u0, v0 = atlas_uv(
                        u0,
                        v0,
                        eye_x,
                        eye_y,
                        32,
                        32,
                        atlas_height=self.config.atlas_height,
                    )
                    u1, v1 = atlas_uv(
                        u1,
                        v1,
                        eye_x,
                        eye_y,
                        32,
                        32,
                        atlas_height=self.config.atlas_height,
                    )
                else:
                    u0, v0 = atlas_uv(u0, v0, 0, 128, 32, 32)
                    u1, v1 = atlas_uv(u1, v1, 0, 128, 32, 32)
                triangles.append(
                    Triangle(
                        (
                            Vertex(left, top, q, u0, v0),
                            Vertex(rect_right, top, q, u1, v0),
                            Vertex(left, bottom, q, u0, v1),
                        ),
                        0,
                        True,
                        True,
                        cache_key=("eye", side),
                    )
                )
            pupil = self.model["pupil"]
            pp = np.array(pupil["positions"])
            if appendage_lod <= 20:
                # Replace the masked two-face diamond with a geometric
                # hexagon. Four triangles retain a compact rounded silhouette
                # and the same two-plane raised ridge, without UVs.
                low, high = pp[:, 0].min(), pp[:, 0].max()
                cy, cz = (
                    (pp[:, 1].min() + pp[:, 1].max()) / 2,
                    (pp[:, 2].min() + pp[:, 2].max()) / 2,
                )
                ry, rz = np.ptp(pp[:, 1]) / 2, np.ptp(pp[:, 2]) / 2
                angles = np.arange(6) * math.pi / 3
                heights = np.sin(angles) / math.sin(math.pi / 3)
                pp = np.column_stack(
                    (
                        high - (high - low) * np.abs(heights) / math.sqrt(2),
                        cy + ry * np.cos(angles),
                        cz + rz * heights,
                    )
                )
                pf = [(0, 1, 3), (1, 2, 3), (3, 4, 0), (4, 5, 0)]
            elif appendage_lod != 44:
                unique = np.unique(pp, axis=0)
                apex = unique[np.argmax(unique[:, 0])]
                ring = unique[unique[:, 0] < apex[0] - 0.01]
                ring = ring[
                    np.argsort(
                        np.arctan2(ring[:, 2] - apex[2], ring[:, 1] - apex[1])
                    )
                ][::2]
                pp = np.vstack((apex, ring))
                pf = [
                    (0, 1 + i, 1 + (i + 1) % len(ring))
                    for i in range(len(ring))
                ]
            else:
                pf = pupil["faces"]
            pp = pp * np.array(
                [
                    6000 / 4096,
                    6000 / 4096 - 0.25 * stretch,
                    (6000 / 4096 + 0.25 * stretch) * blink(seconds),
                ]
            )
            # Pupil meshes face the model's +X (head) direction. Their
            # orientation must remain fixed as the camera orbits; only the
            # white eye sprites are camera-facing. Preserve pupil dimensions
            # during the body's breathing deformation.
            pp = pp / deform + eye_center
            for face in pf:
                # Solid black is opaque: it needs no color key or texture mask.
                emit(
                    pp[list(face)],
                    [(0, 0)] * 3,
                    None,
                    color=0,
                    cache_key=("pupil", side, appendage_lod, tuple(face)),
                )
        if self.wireframe:
            # The FPGA consumes descriptors in order and may stop mid-line.
            # Protect the character first; the floor is expendable on overload.
            triangles.sort(key=lambda t: t.cache_key[0] == "ground")
        if len(triangles) > self.config.capacity:
            raise ValueError(
                f"{len(triangles)} visible triangles exceeds hardware capacity; choose a lower --lod or --appendage-lod"
            )
        return triangles

    def wire_uvs(self):
        height = self.config.atlas_height
        return tuple(
            atlas_uv(u, v, 0, 0, 128, height, atlas_height=height)
            for u, v in ((0, 0), (1, 0), (0, 1))
        )

    def atlas(self, seconds=0.0):
        if self.wireframe:
            height = self.config.atlas_height
            y, x = np.indices((height, 128))
            # Six-texel edges; black is color-keyed in wireframe mode.
            mask = (
                (x < 6)
                | (y < 6)
                | ((x / 127 + y / (height - 1)) >= 1 - 6 / 128)
            )
            eye_y, eye_x = np.indices((32, 32))
            radius = np.hypot(eye_x - 15.5, eye_y - 15.5)
            mask[height - 32 :, 96:] = (radius >= 13.0) & (radius <= 14.5)
            indices = mask.astype("uint8")
            tile_y, tile_x = np.indices((32, 32))
            # One texel on each side makes a complete square; adjacent tiles
            # form a two-texel-wide line when repeated.
            indices[height - 32 :, 64:96] = np.where(
                (tile_x == 0)
                | (tile_x == 31)
                | (tile_y == 0)
                | (tile_y == 31),
                2,
                0,
            )
            palette = np.zeros(256, dtype="<u2")
            palette[1] = 0xFFFF
            palette[2] = 0x07E0
            return indices.tobytes(), palette.tobytes()
        return (
            self.eyes.atlas(self.eye_palette(seconds))
            if self.eyes is not None
            else self._original_atlas
        )

    def preview(self, path, seconds=0, lod=44, scale=DEFAULT_SCALE):
        import serial_fixtures as reference
        from vibe3d import pack_triangles

        reference.ATLAS = decode_atlas(
            *self.atlas(seconds), height=self.config.atlas_height
        )
        from PIL import Image

        triangles = self.triangles(seconds, lod, scale)
        scene = prepare_scene(
            triangles, self.background, fog=self.fog, config=self.config
        )
        pixels = reference.raster(
            pack_triangles(triangles, config=self.config),
            self.background,
            fog_table=scene.fog_table,
            fog_shift=scene.fog_shift,
        )
        rgb = np.stack(
            (
                ((pixels >> 11) & 31) * 255 // 31,
                ((pixels >> 5) & 63) * 255 // 63,
                (pixels & 31) * 255 // 31,
            ),
            axis=2,
        ).astype("uint8")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(rgb).resize(
            (preview_width(self.aspect), 480), Image.Resampling.NEAREST
        ).save(path)


@dataclass(frozen=True)
class PreparedFrame:
    scene: PreparedScene
    prepare_ms: float
    seconds: float
    transfer: object = None
    cpu_ms: float = 0.0
    geometry_ms: float = 0.0
    patch_ms: float = 0.0
    eye_palette: bytes = b""


def prepare_frame(slug, seconds, lod, scale, base=None, generation=None):
    started = time.perf_counter()
    cpu = time.process_time()
    triangles = slug.triangles(seconds, lod, scale)
    eye_palette = slug.eye_palette(seconds)
    geometry_ms = (time.perf_counter() - started) * 1000
    scene = prepare_scene(
        triangles, slug.background, fog=slug.fog, config=slug.config
    )
    transfer = None
    patch_ms = 0.0
    if generation is not None:
        from frame_codec import prepare_transfer

        patch_started = time.perf_counter()
        transfer = prepare_transfer(scene, base, generation)
        patch_ms = (time.perf_counter() - patch_started) * 1000
    return PreparedFrame(
        scene,
        (time.perf_counter() - started) * 1000,
        seconds,
        transfer,
        (time.process_time() - cpu) * 1000,
        geometry_ms,
        patch_ms,
        eye_palette,
    )


def _init_prepare_worker(slug):
    global _worker_slug
    _worker_slug = slug


def _prepare_process_frame(seconds, lod, scale, base, generation):
    return prepare_frame(_worker_slug, seconds, lod, scale, base, generation)


def update_eye_lighting(client, updater, frame):
    """Apply after the scene ACK, and include the extra command in profiling."""
    profile = dict(client.last_profile)
    profile.update(
        frame_submit_ms=profile["submit_ms"],
        eye_updates=0,
        eye_palette_ms=0.0,
        eye_palette_cpu_ms=0.0,
        eye_palette_tx_bytes=0,
    )
    started = time.perf_counter()
    cpu = time.thread_time()
    updated = updater is not None and updater.apply(
        client, frame.seconds, frame.eye_palette
    )
    elapsed = (time.perf_counter() - started) * 1000
    cpu_ms = (time.thread_time() - cpu) * 1000
    if updated:
        profile.update(
            eye_updates=1,
            eye_palette_ms=elapsed,
            eye_palette_cpu_ms=cpu_ms,
            eye_palette_tx_bytes=client._command_profile["tx_bytes"],
        )
        for key in (
            "tx_bytes",
            "rx_bytes",
            "retries",
            "write_ms",
            "ack_wait_ms",
            "packet_ms",
            "command_cpu_ms",
            "read_calls",
        ):
            profile[key] = profile.get(key, 0) + client._command_profile.get(
                key, 0
            )
    profile["submit_ms"] += elapsed
    profile["submit_cpu_ms"] = profile.get("submit_cpu_ms", 0) + cpu_ms
    profile["wire_min_ms"] = (
        profile.get("tx_bytes", 0) * 10000 / client.capabilities["baud"]
    )
    client.last_profile = profile


def print_profile(samples):
    def average(key):
        return sum(p.get(key, 0) for p in samples) / len(samples)

    print(
        "Timing averages (ms): "
        f"prepare {average('prepare_ms'):.2f} (CPU {average('prepare_cpu_ms'):.2f}, "
        f"geometry {average('geometry_ms'):.2f}, pack {average('pack_ms'):.2f}, patch {average('patch_ms'):.2f}, "
        f"exposed wait {average('prepare_wait_ms'):.2f}); "
        f"submit {average('submit_ms'):.2f} (CPU {average('submit_cpu_ms'):.2f}); request wire {average('wire_min_ms'):.2f}; "
        f"write {average('write_ms'):.2f}; ACK wait {average('ack_wait_ms'):.2f}; "
        f"TX {average('tx_bytes'):.0f} B; RX {average('rx_bytes'):.0f} B; retries {average('retries'):.2f}; "
        f"eye palette {average('eye_palette_ms'):.2f} ({average('eye_updates'):.2f} updates/frame); "
        f"pacing {average('pacing_ms'):.2f} (overshoot {average('pacing_overshoot_ms'):.2f}); "
        f"transport {samples[-1].get('transport', 'stream')}"
    )


PROFILE_COLUMNS = (
    "seconds",
    "scene_seconds",
    "generation",
    "cycles",
    "lod",
    "transport",
    "primitives",
    "prepare_ms",
    "prepare_cpu_ms",
    "geometry_ms",
    "pack_ms",
    "patch_ms",
    "prepare_wait_ms",
    "submit_ms",
    "submit_cpu_ms",
    "packet_ms",
    "command_cpu_ms",
    "read_calls",
    "write_ms",
    "ack_wait_ms",
    "wire_min_ms",
    "tx_bytes",
    "rx_bytes",
    "retries",
    "frame_submit_ms",
    "eye_updates",
    "eye_palette_ms",
    "eye_palette_cpu_ms",
    "eye_palette_tx_bytes",
    "pacing_requested_ms",
    "pacing_ms",
    "pacing_overshoot_ms",
    "loop_ms",
    "loop_cpu_ms",
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_aspect_argument(parser)
    parser.add_argument("--port")
    parser.add_argument("--baud", type=int, default=3_000_000)
    parser.add_argument("--fps", type=float, default=60)
    parser.add_argument("--duration", type=float, default=0)
    parser.add_argument(
        "--lod",
        type=int,
        choices=(12, 16, 20, 24, 32, 44),
        default=44,
        help="body triangle count; default preserves the original mesh",
    )
    parser.add_argument(
        "--appendage-lod",
        type=int,
        choices=(20, 32, 44),
        default=20,
        help="20: ribbons/folded pupils; 32: four-sided stalks/pupils; 44: source meshes",
    )
    parser.add_argument(
        "--adaptive",
        action="store_true",
        help="allow lowering body detail after a budget rejection",
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=DEFAULT_SCALE,
        help="scene size; default .60 leaves scanline headroom",
    )
    parser.add_argument("--preview", type=Path)
    parser.add_argument(
        "--time",
        type=float,
        default=0,
        help="animation time for offline preview",
    )
    parser.add_argument(
        "--wireframe",
        action="store_true",
        help="show front edges in white and back edges in grey on black",
    )
    parser.add_argument(
        "--gpu-config",
        choices=("80", "106"),
        help="offline preset; live connections auto-detect",
    )
    parser.add_argument(
        "--fog",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="fade distant surfaces toward black using per-pixel inverse depth",
    )
    parser.add_argument(
        "--fog-near",
        type=float,
        default=24.0,
        help="camera depth at which fog begins (default 24)",
    )
    parser.add_argument(
        "--fog-far",
        type=float,
        default=64.0,
        help="camera depth at which fog reaches black (default 64)",
    )
    parser.add_argument(
        "--floor-repeat",
        type=float,
        default=4.0,
        help="tile repetitions per original 18-unit floor width; 0 disables wrapping (default 4)",
    )
    parser.add_argument(
        "--floor-scale",
        type=float,
        default=None,
        help="ground width multiplier; default 1 for textured, 0.55 for wireframe",
    )
    parser.add_argument(
        "--shading",
        choices=("flat", "gouraud"),
        default="gouraud",
        help="body shading; default smooth vertex lighting",
    )
    parser.add_argument(
        "--lighting",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="ambient/diffuse lighting on body and ground (default on)",
    )
    parser.add_argument(
        "--light-direction",
        type=float,
        nargs=3,
        metavar=("X", "Y", "Z"),
        default=(0.6, -0.8, 1.0),
        help="initial world-space direction toward the light; +X head, +Z up",
    )
    parser.add_argument(
        "--light-speed",
        type=float,
        default=-2.0,
        help="light orbit speed relative to camera: -2 opposite at twice speed (default), 0 stationary",
    )
    parser.add_argument(
        "--eye-lighting",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="palette-lit sphere eye sprites (default on); disable for the original baked sprite",
    )
    parser.add_argument(
        "--eye-light-hz",
        type=float,
        default=30.0,
        help="eye palette update rate; 0 freezes the initial eye light (default 30 Hz)",
    )
    parser.add_argument(
        "--ambient",
        type=float,
        default=0.25,
        help="ambient light strength (default .25)",
    )
    parser.add_argument(
        "--diffuse",
        type=float,
        default=0.75,
        help="directional light strength (default .75)",
    )
    parser.add_argument(
        "--transport",
        choices=("auto", "stream"),
        default="auto",
        help="frame-stream transport",
    )
    parser.add_argument(
        "--profile",
        action="store_true",
        help="report CPU, command and presentation timings",
    )
    parser.add_argument(
        "--profile-csv",
        type=Path,
        help="write per-frame timings and animation time to CSV (enables --profile)",
    )
    parser.add_argument(
        "--pacing",
        choices=("auto", "host"),
        default="auto",
        help="auto: streamed ACKs pace 60 FPS; host: use the previous host timer for comparison",
    )
    parser.add_argument(
        "--no-prefetch",
        action="store_true",
        help="prepare each frame synchronously for comparison",
    )
    args = parser.parse_args(argv)
    if (
        not math.isfinite(args.fps)
        or args.fps <= 0
        or not 0 < args.scale <= 1.5
        or not math.isfinite(args.duration)
        or args.duration < 0
    ):
        parser.error(
            "require finite positive fps, scale in (0,1.5], finite duration >=0"
        )
    if args.profile_csv:
        args.profile = True
    if not math.isfinite(args.eye_light_hz) or args.eye_light_hz < 0:
        parser.error("eye light update rate must be finite and nonnegative")
    if args.wireframe and args.fog:
        parser.error("--wireframe cannot be combined with --fog")
    try:
        slug = Slug(
            lighting=args.lighting,
            light_direction=args.light_direction,
            ambient=args.ambient,
            diffuse=args.diffuse,
            shading=args.shading,
            floor_repeat=args.floor_repeat,
            light_speed=args.light_speed,
            eye_lighting=args.eye_lighting,
            floor_scale=args.floor_scale,
            wireframe=args.wireframe,
            config=gpu_config(args.gpu_config or 80),
            aspect=args.aspect,
            fog=Fog(args.fog_near, args.fog_far) if args.fog else None,
        )
    except ValueError as error:
        parser.error(str(error))
    slug.appendage_lod = args.appendage_lod
    if args.preview:
        slug.preview(args.preview, args.time, args.lod, args.scale)
        print(f"Wrote {args.preview}")
        return
    with ExitStack() as stack:
        client = stack.enter_context(
            Client(args.port, args.baud, transport=args.transport)
        )
        profile_csv = None
        if args.profile_csv:
            args.profile_csv.parent.mkdir(parents=True, exist_ok=True)
            csv_file = stack.enter_context(
                args.profile_csv.open("w", newline="")
            )
            profile_csv = csv.DictWriter(
                csv_file, fieldnames=PROFILE_COLUMNS, extrasaction="ignore"
            )
            profile_csv.writeheader()
        required = (
            FEATURE_PREPARED
            | FEATURE_ATLAS
            | FEATURE_COLOR_KEY
            | FEATURE_MATERIAL
        )
        if not slug.wireframe:
            required |= FEATURE_RECTANGLE
        if client.get_features() & required != required:
            raise RuntimeError(
                "Slug materials require the new bitstream: run make gowin and program the board"
            )
        if (
            slug.lighting
            and slug.shading == "gouraud"
            and not client.get_features() & FEATURE_GOURAUD
        ):
            raise RuntimeError(
                "Gouraud shading requires the Gouraud-capable FPGA bitstream; rebuild/program or use --shading flat"
            )
        if slug.fog is not None and client.get_features() & (
            FEATURE_PIXEL_FOG | FEATURE_FOG_DITHER
        ) != (FEATURE_PIXEL_FOG | FEATURE_FOG_DITHER):
            raise RuntimeError(
                "Per-pixel fog requires the updated FPGA bitstream"
            )
        if slug.floor_repeat and not client.get_features() & FEATURE_WRAP:
            raise RuntimeError(
                "UV wrapping requires the new FPGA bitstream; rebuild/program or use --floor-repeat 0"
            )
        print(
            "Connected:",
            client.capabilities,
            "transport:",
            client.transport_name,
        )
        if args.gpu_config and gpu_config(args.gpu_config) != client.config:
            raise ValueError("GPU preset does not match the FPGA")
        if client.config.atlas_height != 160 and not slug.wireframe:
            raise RuntimeError(
                "The textured slug demo requires the 80-slot GPU preset with its 128x160 atlas."
            )
        slug.config = client.config
        client.upload_atlas(*slug.atlas())
        eye_updates = (
            EyePaletteUpdates(
                slug.eyes.palette_start, slug.eye_palette(0), args.eye_light_hz
            )
            if slug.eyes is not None
            else None
        )
        initial_status = client.status()
        initial_errors = initial_status["protocol_errors"]
        stream = client.transport_name == "stream"
        ack_paced = uses_ack_pacing(args.fps, stream, args.pacing)
        if args.profile:
            print("Pacing:", "VBlank ACK" if ack_paced else "host timer")
        start = last = time.monotonic()
        frames = 0
        lod = args.lod
        scale = args.scale
        samples = []
        period = 1 / args.fps
        pending = None
        # Spawn avoids inheriting a serial handle and isolates Python packing
        # from serial ACK handling. Only one future is retained.
        with ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_init_prepare_worker,
            initargs=(slug,),
        ) as worker:
            try:
                while (
                    not args.duration
                    or time.monotonic() - start < args.duration
                ):
                    tick = time.monotonic()
                    loop_cpu = time.thread_time()
                    prep_started = time.perf_counter()
                    base, generation = (
                        client.stream_context() if stream else (None, None)
                    )
                    expected_generation = (
                        (generation + 1) & 65535 if stream else None
                    )
                    if args.no_prefetch:
                        frame = prepare_frame(
                            slug, tick - start, lod, scale, base, generation
                        )
                    else:
                        if pending is None:
                            pending = worker.submit(
                                _prepare_process_frame,
                                tick - start,
                                lod,
                                scale,
                                base,
                                generation,
                            )
                        frame = pending.result()
                        # One frame ahead, sampled from wall time: a slow serial
                        # link never turns elapsed-time animation into slow motion.
                        pending = worker.submit(
                            _prepare_process_frame,
                            time.monotonic() - start + period,
                            lod,
                            scale,
                            frame.scene if stream else None,
                            expected_generation,
                        )
                    prepare_wait_ms = (
                        time.perf_counter() - prep_started
                    ) * 1000
                    try:
                        result = client.present_prepared(
                            frame.scene, frame.transfer
                        )
                    except DeviceError as error:
                        if error.status != 6:
                            raise
                        if not args.adaptive:
                            raise RuntimeError(
                                f"{error}. Body detail was kept at {lod} triangles. "
                                f"Try --scale {scale * 0.95:.3f} for more headroom; "
                                "--adaptive permits lower detail."
                            ) from error
                        if pending is not None:
                            pending.cancel()
                            pending = None
                        lower = [n for n in (32, 24, 20, 16, 12) if n < lod]
                        if lower:
                            lod = lower[0]
                        elif scale > 0.45:
                            scale *= 0.85
                        else:
                            raise
                        print(
                            f"{error}; retrying with body LOD {lod}, scale {scale:.2f}"
                        )
                        continue
                    if (
                        stream
                        and result["generation"] != expected_generation
                        and pending is not None
                    ):
                        pending.cancel()
                        pending = None
                    update_eye_lighting(client, eye_updates, frame)
                    delay = (
                        0.0
                        if ack_paced
                        else max(0, period - (time.monotonic() - tick))
                    )
                    pacing_started = time.perf_counter()
                    if not ack_paced:
                        time.sleep(delay)
                    pacing_ms = (
                        (time.perf_counter() - pacing_started) * 1000
                        if not ack_paced
                        else 0.0
                    )
                    if args.profile:
                        sample = dict(
                            client.last_profile,
                            seconds=tick - start,
                            scene_seconds=frame.seconds,
                            generation=result["generation"],
                            cycles=result["cycles"],
                            lod=lod,
                            prepare_ms=frame.prepare_ms,
                            prepare_wait_ms=prepare_wait_ms,
                            prepare_cpu_ms=frame.cpu_ms,
                            geometry_ms=frame.geometry_ms,
                            patch_ms=frame.patch_ms,
                            pacing_requested_ms=delay * 1000,
                            pacing_ms=pacing_ms,
                            pacing_overshoot_ms=max(
                                0, pacing_ms - delay * 1000
                            ),
                            loop_ms=(time.monotonic() - tick) * 1000,
                            loop_cpu_ms=(time.thread_time() - loop_cpu) * 1000,
                        )
                        samples.append(sample)
                        if profile_csv:
                            profile_csv.writerow(sample)
                    frames += 1
                    if time.monotonic() - last >= 2:
                        current = None
                        if result["cycles"] is None:
                            current = client.status()
                            cost = f"measured peak {current['measured_max']}/2000 clocks (since reset)"
                        else:
                            cost = f"estimated {result['cycles']} clocks"
                        now = time.monotonic()
                        print(
                            f"{frames / (now - last):.1f} scene updates/s; {cost}; body LOD {lod}; HDMI 60 Hz"
                        )
                        if samples:
                            print_profile(samples)
                            samples.clear()
                            if profile_csv:
                                csv_file.flush()
                            if current is None:
                                current = client.status()
                            if current.get("scanline_clipped"):
                                print("Scanline clipping observed since reset")
                            print(
                                "Protocol errors since start:",
                                (current["protocol_errors"] - initial_errors)
                                & 65535,
                            )
                        frames = 0
                        last = now
            except KeyboardInterrupt:
                pass
        if samples:
            print_profile(samples)
        final = client.status()
        print("Final status:", final)
        print(
            "Protocol errors during run:",
            (final["protocol_errors"] - initial_errors) & 65535,
        )


if __name__ == "__main__":
    main()
