# Untextured RGB vertex colours

```python
from vibe3d import Triangle, Vertex

triangle = Triangle((
    Vertex(40, 40, .2, color=0xf800),   # red
    Vertex(300, 40, .1, color=0x07e0),  # green
    Vertex(40, 300, .3, color=0x001f),  # blue
), texture=None)
```

All three vertices must provide an RGB565 integer. RGB channels interpolate
independently and affinely in screen space, as in traditional Gouraud colour
shading. Depth still uses its existing independent inverse-depth plane.
`Vertex.light` and `Triangle.light` multiply vertex colours on the host before
interpolation. Per-pixel fog subsequently blends those colours toward the scene background in the FPGA.
This mode activates automatically when colours are present; setting
`Triangle.gouraud=True` is optional. `Triangle.color` is unused in this mode.
RGB565 channel values are rounded after host lighting, then interpolated with
fractional precision. The current shader uses [ordered dithering](dithering.md)
when converting to native 5/6/5-bit outputs.

The first implementation supports **untextured triangles**. Textured vertex
colours, rectangles and UV wrapping cannot combine with this mode. Textured
Gouraud brightness and every existing material remain supported in the same
scene. Colour keying discards interpolated black before depth writes. Supply
shared vertex colours and lights consistently to avoid seams. Very steep
unrepresentable colour gradients raise `ValueError`; the host does not silently
replace RGB interpolation with a flat colour.

## Try it

```sh
make gowin
make program
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --vertex-colors --profile
python3 tools/terrain_demo.py --vertex-colors --preview build/vertex-colors/terrain.png
python3 tools/terrain_demo.py --vertex-colors --benchmark
```

The terrain still uses all 64 triangles. Its height colours and lighting are
now vertex RGB values, with no texture upload. `--solid` and `--shading flat`
are comparison modes and cannot combine with `--vertex-colors`.
Clients require feature bit 10 (`FEATURE_VERTEX_COLOR=1024`) before submitting
the new mode. Older firmware is rejected before upload. Existing clients can
continue submitting their original scenes to the updated FPGA.

## Memory and performance

The feature comparison below records the original 64-slot implementation.
The current [80-primitive layout](primitive-capacity.md) retains these colour
features with all 26 BSRAM blocks allocated. Its colour/gain delay uses a
16×32 distributed RAM; the table below describes the earlier block-RAM delay.

All 26 physical BSRAM blocks were already allocated, but spare capacity inside
existing blocks and unused material fields make this addition possible:

- Descriptors remain **24 × 32-bit words / 96 bytes**, with **80 primitives**
  per scene and the same two-clock descriptor reads.
- Untextured materials reuse their unused U/V origins, gradients and span
  accumulators for red/green. The existing scalar Gouraud plane carries blue.
- The existing 512-entry brightness-delay RAM initially widened from 8 to 24
  bits for RGB565 colour plus gain. Dithering now uses 32 bits for fractional
  RGB plus gain, still within one physical BSRAM block.
- Coverage, one-fragment-per-clock throughput and the twelve-clock shader drain
  retain their schedules. RGB uses the existing nine-clock attribute setup;
  constant-colour solids keep their five-clock shortcut. Existing multipliers
  apply unity gain to interpolated RGB; no DSP units are added.

| Placed resource | Before | Vertex colours | With dithering |
|---|---:|---:|---:|
| Logic | 5,776 | 5,797 | 5,897 |
| Registers | 4,452 | 4,454 | 4,460 |
| BSRAM | 26 | 26 | 26 |
| DSP | 5.75 | 5.75 | 5.75 |

The original 64-slot placed 63 MHz build with dithering passes setup, hold, recovery,
removal and pulse-width checks, with minimum setup slack +0.887 ns and estimated
render Fmax 66.727 MHz.
These are implementation estimates; the operating clock remains 63 MHz.
The saved pre-change bitstream/reports are under `build/vertex-colors/baseline/`.

An offline 720-frame RGB terrain loop averages 3,327 request bytes and 11.09 ms
wire time at 3 Mbaud; maximum steady request is 3,573 bytes / 11.91 ms.
Preparation plus patch encoding averaged 4.33 ms on the development machine.
These measurements exclude USB, ACK and FPGA VBlank latency. Board verification
is separate from simulation and placed timing.

## Encoding and verification

The prepared material is ID 2 with word 1 bit 31 set. That flag means vertex
colours for this solid material; it retains its UV-wrapping meaning for textured
materials. Low 18-bit origins and gradients formerly used by U/V carry red in
units of 8192 per channel step and green in units of 4096 per step. Word 13
therefore remains a red gradient rather than a constant solid colour. The
packed scalar light plane carries blue as `blue5 / 32`; the shader converts its
gain back to a blue channel and clamps it. Existing word sizes and stream patch
boundaries do not change. The host's intermediate 50-byte record marks this
mode with material byte `0x82`; this intermediate record is not sent to hardware.

`make vertex-colors` checks host packing/lighting and runs independent UART
pixel comparisons for primary colours, white/black, variable depths, colour-key
depth suppression, 64-triangle RGB terrain, legacy uploads, and mixed existing
materials at three relative clock phases. Steady frames must submit within
17 ms and all lines must finish below 1,800 clocks. Logs and previews live in
`build/vertex-colors/`. The independent reference computes RGB planes directly
from quantized vertices rather than decoding prepared gradients.

All three tested phases pass: 40,320 bounded lines, 21 independent pixel
comparisons, and a 1,641-clock peak across the mixed test scenes. All 36 steady
RGB terrain samples sustain 60 updates/s in simulation. The unchanged textured
terrain regression retains its original 1,346-clock peak and identical overlap
counts. Host tests and the existing divider/depth/texture/TMDS shader unit tests
also pass. These checks do not replace testing the programmed board.
