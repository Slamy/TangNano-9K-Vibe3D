# Ordered RGB565 dithering

The shader now keeps extra fractional colour precision and uses a fixed 4×4
Bayer pattern when reducing shaded pixels to RGB565. Broad quantization bands
become a fine spatial pattern. The pattern is anchored to screen X/Y rather
than triangles, clocks or frame number, so it remains stable between frames.
This is ordered dithering in the style of the original PlayStation, adapted
for RGB565 and unbiased rounding rather than exact PS1 RGB555 emulation.

## Try it

```sh
make gowin
make program
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --vertex-colors --profile
```

Dithering is enabled automatically for vertex-coloured, textured and solid
shaded materials in the new bitstream. Feature bit 11 (`FEATURE_DITHER=2048`)
advertises it. It adds no descriptor fields, commands or UART traffic, and
older clients can continue submitting their existing scenes.

Compare offline previews at the same animation phase:

```sh
python3 tools/terrain_demo.py --vertex-colors --preview build/dither/on.png
python3 tools/terrain_demo.py --vertex-colors --preview build/dither/off.png --preview-no-dither
```

`--preview-no-dither` affects only the software preview, not the board. The
normal FPGA build always enables dithering. The shader's `DITHER=0` parameter
is retained for isolated legacy arithmetic tests. Dithering does not smooth
mesh faceting, improve texture detail, or restore precision already discarded
in source vertex colours or palette entries.

## Precision and quantization

Vertex red/green retain three/two fractional bits beyond their 5/6-bit output
precision. Blue retains three fractional bits from the existing scalar-plane
accumulator. These RGB values occupy 24 bits, with eight bits of gain alongside
them in the delay RAM. Its width grows from 24 to 32 bits. The current
80-slot build stores the sixteen addressed entries in distributed RAM; the
original dither build used one BSRAM block. Descriptors and interpolation
planes are unchanged.

Existing RGB565 texture and solid colours are expanded into the same channel
units before multiplication by the existing gain. Fractional multiplication
results survive until the final conversion too. All three native colour
multipliers remain in their existing DSP resources.

The Bayer ranks are:

```text
 0  8  2 10
12  4 14  6
 3 11  1  9
15  7 13  5
```

For rank `r`, final quantization adds `(15-r)*64+32` to red/blue products before
shifting right ten bits; green adds `(15-r)*32+16` before shifting right nine
bits. The result is saturated to 31/63/31. Midpoint thresholds approximate the
continuous colour's average over the tile, while exact channel integers,
black and white remain unchanged. Red and blue have smaller output precision
than green, so their dither amplitudes differ.

Colour keying uses the original texel, or the undithered RGB565 vertex colour,
before quantization. It therefore preserves existing transparency and depth
suppression, including near-black fractional vertex colours. Opaque shaded
black still writes depth normally.

## Resources and verification

These figures describe the original 64-slot dither build. The current
[80-slot scanline layout](primitive-capacity.md) retains dithering while using
26 blocks, without adding shader cycles. The colour/gain delay now uses a
16×32 distributed RAM.

| Resource | Vertex colours | With dithering |
|---|---:|---:|
| Logic | 5,797 | 5,897 |
| Registers | 4,454 | 4,460 |
| BSRAM | 26 | 26 |
| DSP | 5.75 | 5.75 |

The placed design passes setup, hold, recovery, removal and pulse-width checks
at the unchanged 63 MHz render clock. Minimum setup slack is +0.887 ns; estimated
render Fmax is 66.727 MHz. No preparation stages, pixel cycles or shader drain
cycles are added. Throughput remains one fragment per clock with a twelve-clock
drain and unchanged scanline deadlines. The pre-dither bitstream and reports
are retained under `build/dither/baseline/`.

`make dither-unit` checks all 16 screen phases through the actual shader,
including RGB substeps, lighting, mean brightness, saturation, black/white,
and pre-dither keying. `make host` includes independent image checks for mean
brightness, fixed spatial phase, reproducibility, coverage and bounded changes.
`make vertex-colors` and `make terrain` compare real UART scanout pixel-for-pixel
against the updated independent reference at three relative clock phases,
including continuous 60 Hz updates and the 1,800-clock test limit. The older
shader unit tests explicitly disable dithering to retain their arithmetic
regression expectations. Actual board appearance and USB performance still
need a live check after programming.

Both three-phase sweeps pass: 93,600 bounded lines and 42 independent pixel
comparisons. The textured terrain retains an identical renderer summary in
every phase, including its 1,346-clock peak and all overlap counts. Mixed RGB
tests retain their 1,641-clock peak. All 96 steady timing samples sustain
60 updates/s in simulation. Host image tests, the dither shader unit and the
legacy shader/depth/divider/TMDS arithmetic units pass too. Comparison images
are under `build/dither/`: `terrain.png`, `terrain-off.png`, `rgb.png` and
`baseline/rgb.png`. The validated bitstream is installed at `impl/pnr/vibe3d.fs`;
the board was not programmed during development.

## Fog dithering

Per-pixel fog uses a separate, transposed 4×4 ordered pattern for its depth
lookup. The four fractional depth bits distribute samples across neighbouring
visibility-table entries, reducing bands while preserving their spatial mean.
The pattern is stable in screen coordinates and has no per-pixel cycle or UART
payload cost. It is independent of RGB565 colour dithering and applies to
textured, solid and vertex-coloured primitives. Updated clients require fog
feature bits 13 and 14, because the host samples the fog table at bin boundaries.
The host chooses the finest table shift that includes the fully visible
boundary when representable. This prevents a depth-scale change from making
the saturated table entry unexpectedly darken nearby surfaces.
