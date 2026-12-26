"""Host-side atlas packing. Hardware stores only indices and one RGB565 palette."""

from pathlib import Path
import numpy as np
from PIL import Image

WIDTH, HEIGHT = 128, 160
GRASS_RECT = (32, 128, 32, 32)


def rgb565(image):
    p = np.asarray(image.convert("RGB"), dtype=np.uint16)
    return (
        ((p[:, :, 0] >> 3) << 11)
        | ((p[:, :, 1] >> 2) << 5)
        | (p[:, :, 2] >> 3)
    )


def encode(colors, height=HEIGHT):
    colors = np.asarray(colors, dtype=np.uint16)
    if colors.shape != (height, WIDTH):
        raise ValueError(f"atlas must be 128x{height}")
    palette, indices = np.unique(colors, return_inverse=True)
    if len(palette) > 256:
        raise ValueError(f"atlas needs {len(palette)} colours; maximum is 256")
    return indices.astype(np.uint8).tobytes(), np.pad(
        palette, (0, 256 - len(palette))
    ).astype("<u2").tobytes()


def decode(indices, palette, height=HEIGHT):
    return np.frombuffer(palette, dtype="<u2")[
        np.frombuffer(indices, dtype=np.uint8)
    ].reshape(height, WIDTH)


def uv(u, v, x=0, y=0, width=64, height=64, *, atlas_height=HEIGHT):
    # Endpoints lie inside the tile, including at the reciprocal ROM's small
    # approximation error. There is no filtering or runtime subtexture state.
    return (
        (x + 0.5 + u * (width - 1)) / WIDTH,
        (y + 0.5 + v * (height - 1)) / atlas_height,
    )


def diagnostic_uv(u, v, tile=0, *, atlas_height=HEIGHT):
    return uv(
        u, v, (tile % 2) * 64, (tile // 2) * 64, atlas_height=atlas_height
    )


def slug_atlas(source, out):
    source, out = Path(source), Path(out)
    skin = Image.open(source / "texture_leopardslug_8bpp.png")
    if skin.size != (128, 128):
        raise ValueError("expected original 128x128 slug skin")
    eye = Image.open(source / "billboard_eye_4bpp.png")
    if eye.size != (32, 32) or eye.mode != "P":
        raise ValueError("expected indexed 32x32 eye")
    colors = np.zeros((HEIGHT, WIDTH), dtype=np.uint16)
    colors[:128] = rgb565(skin)
    eyes = rgb565(eye)
    eyes[np.asarray(eye) == 0] = 0
    colors[128:160, :32] = eyes
    # Match the square ground's aspect and retain the original grass artwork.
    grass = (
        Image.open(source / "floor.png")
        .convert("RGB")
        .resize((32, 32), Image.Resampling.BOX)
    )
    grass = grass.quantize(colors=16, dither=Image.Dither.NONE)
    grass.save(out / "grass.png")
    x, y, w, h = GRASS_RECT
    colors[y : y + h, x : x + w] = rgb565(grass)
    indices, palette = encode(colors)
    (out / "atlas.bin").write_bytes(indices)
    (out / "palette.bin").write_bytes(palette)
    preview = Image.fromarray(
        np.frombuffer(indices, dtype=np.uint8).reshape(HEIGHT, WIDTH), "P"
    )
    p = np.frombuffer(palette, dtype="<u2").astype(np.uint32)
    preview.putpalette(
        np.column_stack(
            (
                ((p >> 11) * 255 // 31),
                (((p >> 5) & 63) * 255 // 63),
                ((p & 31) * 255 // 31),
            )
        )
        .astype(np.uint8)
        .ravel()
        .tolist()
    )
    preview.save(out / "atlas.png")
    skin.save(
        out / "body.png"
    )  # Original indices, palette and full spatial detail.
    rgba = np.array(eye.convert("RGBA"))
    rgba[np.asarray(eye) == 0] = 0
    Image.fromarray(rgba).save(out / "eye.png")
    print(
        f"Atlas: {WIDTH}x{HEIGHT}, {len(np.unique(colors))} RGB565 colours, {len(indices) + len(palette)} bytes"
    )


def image_atlas(path, height=HEIGHT):
    """Convert a complete atlas image on the host; nearest palette quantization."""
    image = (
        Image.open(path)
        .convert("RGB")
        .resize((WIDTH, height), Image.Resampling.NEAREST)
    )
    colors = rgb565(image)
    if len(np.unique(colors)) > 256:
        image = image.quantize(colors=256, dither=Image.Dither.NONE)
        colors = rgb565(image)
    return encode(colors, height)
