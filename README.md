# Vibe3D — serial-controlled Tang Nano 9K renderer

SystemVerilog for the **GW1NR-LV9QN88PC6/I5 (GW1NR-9C)**. A host sends projected textured triangles over the board's USB-UART. The host performs triangle setup and vertical binning. The FPGA performs coverage evaluation, perspective-correct texturing and depth testing, then emits **640×480p60 HDMI (VGA timing)** with 640 independently rendered horizontal samples.

There is **no framebuffer** or external-memory controller. Pixel storage consists of two RGB565 color scanlines and one inverse-depth scanline. The default preset supports **80 triangles and a 128×160 atlas**; the 106-slot preset uses a 128×128 atlas. Both have a shared 256-entry RGB565 palette. Atlas indices and palette are not double-buffered; uploads while rendering may tear. Scene changes are staged and applied during vertical blank.

The standalone FPGA cube has been removed. Reset produces a black screen until the host presents a scene. The Python demo uploads textures once and handles cube transforms, clipping and projection on the PC.

## Build and run

```sh
python3 -m pip install -r requirements.txt
make test
make gowin
make program
python3 tools/serial_demo.py --port /dev/ttyUSB1
```

Two compile-time configurations are available. The default `GPU_CONFIG=80` uses the 128×160 atlas needed by the slug; `GPU_CONFIG=106` uses a 128×128 atlas and up to 106 primitives. They have separate source copies, reports and validated bitstreams under `build/gpu-80/width-640/` and `build/gpu-106/width-640/`. Rendering is fixed at 640 pixels wide.

```sh
make gowin GPU_CONFIG=80
make program GPU_CONFIG=80
make gpu-test GPU_CONFIG=80
make gowin GPU_CONFIG=106
make program GPU_CONFIG=106
make gpu-test GPU_CONFIG=106
python3 tools/triangles_demo.py --port /dev/ttyUSB1 --profile
python3 tools/triangles_demo.py --gpu-config 106 --preview build/triangles106.png
```

Live clients detect the preset reported by HELLO. Offline triangle, terrain and tunnel previews/benchmarks default to `80`; select `--gpu-config 106` explicitly for the other preset. The textured slug demo requires `80`; its `--wireframe` mode works with either preset. Programming checks the selected build's placed timing before using its last validated bitstream. Gowin and on-board verification remain necessary for each configuration; simulation alone does not establish hardware timing. See [GPU configurations](docs/gpu-configurations.md) for the host API and preset details.

Use your board's actual serial-device path. List available ports with `python3 -m serial.tools.list_ports -v`; omit `--port` for automatic selection when exactly one matching device is present. The port must be available to your user and not open in another application.

The default UART setting is **3,000,000 baud, 8N1**, without hardware flow control. At 63 MHz, each UART bit is exactly 21 render clocks. The `UART_BAUD` top-level parameter can be changed when rebuilding; the client's `--baud` must match. For an older 1 Mbaud bitstream, explicitly pass `--baud 1000000`; the new defaults require programming the rebuilt FPGA. FPGA RX is pin 18 and TX is pin 17, connected to the onboard BL702 USB bridge. No external serial wiring is required.

```sh
python3 tools/serial_demo.py --port /dev/ttyUSB1 --duration 20
python3 tools/serial_demo.py --port /dev/ttyUSB1 --duration 10 --profile
python3 tools/serial_demo.py --port /dev/ttyUSB1 --texture first.png --texture second.png --texture third.png
```

At the default 60 FPS, the cube uses VBlank ACKs for pacing on streaming firmware, sharing the pacing rule with the slug and terrain demos. `--profile` reports preparation, patch encoding, wire time, ACK waits and host sleep. Use `--pacing host` to compare the previous timer. Lower requested frame rates retain host pacing.

The cube demo packs up to three 64×64 images into atlas regions and quantizes their shared palette on the host. The demo prints actual scene updates per second and rendering cost. Animation uses elapsed time. **HDMI refresh remains 60 Hz; scene update rate depends on serial bandwidth, triangle count, validation and USB latency.** At 8N1, 3 Mbaud carries at most 300,000 bytes/s before protocol overhead; 64 prepared triangles require 6,144 descriptor bytes plus 484 bytes for bin uploads.  The most recently accepted scene is redrawn between updates. Streaming reduces traffic with lossless patches and one acknowledgement per frame; the client requires feature bit 7.

The default preset supports **80 primitives** without reducing resolution, texture quality or depth precision. True dual-port depth storage and a compact distributed colour-delay RAM free two blocks for descriptor storage. All 26 BSRAM blocks are used. See [capacity, compatibility and validation](docs/primitive-capacity.md). Try `python3 tools/terrain_demo.py --port /dev/ttyUSB1 --columns 10 --vertex-colors --profile` with the updated bitstream.

The projected-shadow demo shows a moving cube and pyramid lit by an orbiting point light:

```sh
python3 tools/shadow_demo.py --port /dev/ttyUSB1 --profile
python3 tools/shadow_demo.py --preview build/shadow-demo.png --seconds 3
```

The host projects each object's convex silhouette away from the point light onto a solid floor and submits it as dark geometry. The bright diamond marks the light's position. These hard shadows move with the objects and light; they do not darken textured floors or fall on other objects. The demo supports both GPU presets and uses the existing bitstream. The light and objects are drawn first, then shadows and floor, so overloaded scanlines preferentially lose the floor.

The [rocky tunnel demo](docs/tunnel-demo.md) flies through a textured cave with Gouraud headlamp lighting and distance fog:

```sh
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --profile
python3 tools/tunnel_demo.py --preview build/tunnel/flythrough.gif
```

The terrain showcase defaults to **64 primitives** for compatibility with the earlier bitstream. It renders an animated landscape with shared-vertex Gouraud lighting, a sweeping light and procedural height colours; `--columns 10` uses all 80 slots in the new build:

```sh
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --profile
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --solid
python3 tools/terrain_demo.py --preview build/terrain/gouraud.png
```

The current shader applies screen-aligned 4×4 ordered dithering before RGB565 conversion to reduce colour banding. See [dithering and preview comparisons](docs/dithering.md).

Use `--shading flat` to compare face lighting, or `--benchmark` for a complete offline animation-loop profile. See [the terrain demo](docs/terrain-demo.md) for validation and performance details.

Untextured **RGB vertex colours** are also supported by the vertex-colour bitstream. Set `Vertex(..., color=0xf800)` at each vertex and `Triangle(..., texture=None)`; RGB565 channels interpolate independently. Try `python3 tools/terrain_demo.py --port /dev/ttyUSB1 --vertex-colors --profile` after rebuilding/programming. This retains 64 primitives, 96-byte descriptors and all existing textured lighting modes. See [vertex colours](docs/vertex-colors.md).

`make gowin` uses Gowin EDA at `/opt/GOWIN/IDE` and a working license. Override the installation with `GOWIN_HOME=/path/to/IDE`. The wrapper forces Qt's `offscreen` mode, selects Gowin's Qt plugins/libraries and preloads system FreeType on this Linux installation. You can also open `vibe3d.gprj` in Gowin EDA. The generated bitstream is `impl/pnr/vibe3d.fs`; `make program` loads it into SRAM with openFPGALoader. Programming is separate from building.

LED 0 indicates renderer readiness, LED 1 is a latched render/deadline fault, and LED 2 is a heartbeat. The button on pin 4 resets the design and clears serial/scene state. Texture RAM contents survive a button reset; power-up/programming initializes diagnostic textures. The reset controller explicitly holds the core in reset for approximately 9.6 µs after both PLLs are stable, then releases reset independently on each clock domain. Power-on does not require a button press or a PLL-unlock transition. Lock loss reasserts reset even when a derived clock stops.

The 80-primitive colored-fog candidate uses **6,333 / 8,640 logic resources**, **4,091 / 4,320 CLS**, **26 / 26 block RAMs**, **8.25 / 10 DSP resources** and **4,653 / 6,693 registers**. Placed timing passes at 63 MHz rendering, 25.2 MHz pixels and 126 MHz serialization, including setup, hold, recovery, removal and pulse width; the worst setup slack is **+0.373 ns**. The candidate still needs board verification; the previous production bitstream is preserved.

The renderer uses a fixed width of 640 pixels. The client checks the width reported by HELLO before uploading a scene.



After opening the port at the requested baud, the client explicitly reapplies UART framing: two stop bits temporarily, then the required 8N1 format, before transmitting any bytes. This forces a fresh data-format request to the Sipeed bridge even when Linux already reports 8N1. It fixes the first-open HELLO timeout after programming; baud changes and waiting alone did not fix it. The board test connected on the first attempt in **0.4 ms**, with **zero protocol errors**. This fix is host-side and needs no FPGA rebuild. If startup HELLO exhausts its normal retries after programming, the client closes and reopens the serial port once and repeats HELLO. This recovery is bounded and applies only during connection; ordinary command timeouts still propagate. `make program GPU_CONFIG=80` or `make program GPU_CONFIG=106` programs that preset’s last timing-validated bitstream.


Each demo accepts `--aspect 16:9`, for example `python3 tools/shadow_demo.py --port /dev/ttyUSB1 --aspect 16:9`. This prepares a wider, anamorphically squeezed view in the existing 640×480 signal. Set the monitor to stretch the 4:3 signal to 16:9; HDMI still identifies the signal as 4:3 and will not request the stretch automatically. This is not native 854-pixel output: it retains the selected 640 or 256 horizontal render samples. Software previews use 854×480 pixels to show the intended displayed proportions; Verilator video captures retain the actual 640×480 output. The default `--aspect 4:3` preserves the original framing. The wider field of view can change clipping, primitive counts and scanline load.

To diagnose startup without the client's reconnect fallback, run the probe immediately after programming, before another serial client:

```sh
make program
python3 tools/probe_startup.py --port /dev/ttyUSB1 --initialize-format
```

`--initialize-format` applies the normal client's framing initialization before the first HELLO. Omit it to test the original first-open behavior and isolate settling, baud configuration, data-format configuration, TX purge and reopening. The probe uploads no scenes or textures, logs raw replies, and saves `build/startup-probe.json`.

## Rotating triangles

The rotating-triangle demo displays 80 or 106 individually rotating, untextured triangles with RGB vertex-color gradients. It detects the live GPU preset, warns when limited to 80 triangles, and does not upload an atlas.

```sh
python3 tools/triangles_demo.py --port /dev/ttyUSB1 --profile
python3 tools/triangles_demo.py --preview build/triangles/preview.png --seconds 2
python3 tools/triangles_demo.py --benchmark
make triangles
```

`--duration` stops a live run after the given seconds; `--fps` sets the requested update rate. The offline benchmark reports actual encoded frame sizes and minimum 3 Mbaud wire time, without USB, validation or VBlank delays. The live profile reports the measured update rate and whether a scanline has been clipped since FPGA reset.


## PS1Slug showcase

Black per-pixel distance fog is optional:

```sh
python3 tools/slug_demo.py --port /dev/ttyUSB1 --fog --floor-scale 4
```

`--fog-near 24 --fog-far 64` sets the default clear and fully fogged camera depths in scene units. Visibility falls linearly with inverse depth between those distances. `--no-fog` restores the usual scene; fog is off by default. Fog multiplies the existing lighting and also works with `--no-lighting`, flat-shaded bodies, solid materials and the eye rectangles. The clear colour becomes black so distant ground blends into the background.

The FPGA evaluates fog per pixel from interpolated inverse camera depth and blends lit surfaces toward the scene background. A 64-entry lookup table is scaled to the requested near and far range for each scene, and a stable 4×4 ordered pattern distributes fractional depth between adjacent entries. This reduces visible fog bands; RGB565 colour dithering also remains active. Colour-key transparency is tested before fog, so a fogged opaque texel still writes depth. Fog uses no extra geometry or descriptor space and retains one-pixel-per-clock throughput. Each fogged streamed scene carries a 65-byte table and shift (about 0.22 ms at 3 Mbaud). Colored fog requires the updated bitstream and streaming transport; black fog remains compatible with existing fog-capable firmware.

[Large-ground fog preview](build/fog/slug.png). `make fog` compares fogged slug views and mixed materials pixel-for-pixel against the RTL; `make host` includes fog range, lighting, opacity and workload checks.

The converted artwork from your PS1Slug project is included in `assets/slug`; the original checkout is not needed to run it. Rebuild and program the FPGA for the new sprite and transparency support, then run:

```sh
make gowin
make program
python3 tools/slug_demo.py --port /dev/ttyUSB1
```

To see the slug as a white wireframe on black, run:

```sh
python3 tools/slug_demo.py --port /dev/ttyUSB1 --wireframe
python3 tools/slug_demo.py --wireframe --preview build/slug-wireframe.png --time 0
```

This mode draws the body, stalks and pupils with a shared edge texture: front-facing edges are white, back-facing edges are dark grey, and black interiors are color-keyed so rear edges show through. Each eye also has a white circular outline using a color-keyed sprite. A transparent green grid tile wraps over the ground; `--floor-repeat` controls its repetitions and `--floor-scale` changes the ground size. The wireframe floor defaults to scale 0.55 to leave scanline time for the slug; a larger floor can cause clipped pixels. The slug is submitted before the floor so that, when a scanline runs out of time, floor pixels are sacrificed first. Scene lighting and fog are disabled. It works with both GPU presets and uses no additional FPGA hardware. Drawing both sides increases the number of submitted triangles and scanline work; edges have texture-space thickness and can become thin or broken at small projected sizes.

This is an animated character showcase: the host applies the original three-joint skin, breathing/stretching and pupil blinks, then clips and projects geometry. The original 128×128 leopard skin retains every source pixel at RGB565 precision. The host recomputes area-weighted shared vertex normals after skinning and deformation, then calculates per-vertex lighting without baking it into the palette. Gouraud lighting is enabled by default on the body; the planar ground uses flat lighting, using ambient `.25` plus diffuse `.75` from initial world-space direction `(.6,-.8,1)`. The light orbits about world +Z opposite to the camera at twice its angular speed: one light revolution every 15 seconds, with constant elevation. `--light-speed` is a signed multiplier of camera orbit speed: `-2` is the default, `-4` doubles that light speed, and `0` restores stationary lighting. Use `--no-lighting` for full-bright textures, or set `--light-direction X Y Z --ambient A --diffuse D`; +X points toward the head and +Z is up. Eye whites now use palette-lit sphere impostors: a static 32×32 normal-group sprite, 24 exclusive RGB565 palette entries and a small host-calculated specular highlight. Both eyes still use one rectangle each; the original transparent outline and the body/grass RGB565 pixels are preserved. Eye palette colours update at 30 Hz after a successful scene ACK. `--eye-light-hz 15` lowers that rate, `--eye-light-hz 0` freezes the initial eye light, and `--no-eye-lighting` restores the original baked sprite. Stalks and pupils remain solid black. Gouraud requires feature bit 5 and a rebuilt/programmed FPGA bitstream; `--shading flat` works with the earlier atlas firmware. Both modes use the same 96-byte descriptors. The default floor repeats its grass tile four times along each axis using two source triangles; `--floor-repeat N` adjusts the density. `--floor-scale 4` enlarges the ground from 18×18 to 72×72 world units while preserving grass size and world alignment. The default is `--floor-scale 1`, retaining all 44 body triangles and the established scanline budget. Larger floors can exhaust scanline time in some views. Firmware with feature bit 8 drops unfinished geometry for that line; earlier firmware rejects the scene. The requested body detail is preserved. Wrapping requires the new bitstream (feature bit 6); `--floor-repeat 0` selects one clamped tile for earlier firmware. Use `--shading flat` to compare against per-face lighting. Camera-facing eyes retain their transparent outline. Separate raised pupil meshes face the model's +X (head) direction, use back-face culling and the scanline depth buffer; they are not painted into the eye texture.

The default body now uses **all 44 original triangles**, original UV coordinates and skin weights. The camera makes a level orbit around the slug with world +Z up; the ground stays at Z=0. The host prepares all edge equations, fixed-point intersection coefficients, attribute gradients and bin masks. The FPGA corrects edge estimates against exact integer equations; no divider is instantiated in the hardware build. This requires rebuilding and programming the updated bitstream.

The demo uses streamed frames; both `--transport auto` and `--transport stream` require streaming firmware. Streaming sends one frame packet and waits for one final acknowledgement after validation and the VBlank swap. Eye lighting adds a separate palette command at up to 30 Hz; profiling includes its write/ACK wait and bytes in submission totals. Stable primitive keys allow back-face culling and clipping to change descriptor order without losing the useful baseline. Patches are lossless; geometry, shading, resolution and baud rate are unchanged. A spawned preparation process computes the next scene and patch while the serial owner submits the current one. `--no-prefetch` disables that overlap.

```sh
python3 tools/slug_demo.py --port /dev/ttyUSB1 --duration 10 --profile
python3 tools/benchmark_stream.py
```

Profiling reports preparation wall/CPU time, packing, exposed worker wait, submission, serial write/ACK wait, actual TX/RX bytes, retries and the protocol-error increase during this run. ACK wait includes wire transmission, FPGA validation, VBlank and USB latency. An offline 1,800-frame / 30-second orbit at 60 updates/s uses mean **2,377 bytes/frame** (p95 **2,856**) including COBS, CRC and delimiters, versus **4,843 bytes/frame** with legacy requests. Stream wire time at 3 Mbaud averages **7.92 ms**, p95 **9.52 ms**; the initial keyframe takes 4,092 bytes / 13.64 ms. This is a bandwidth measurement, not a measured board update rate; host preparation, USB latency, validation and the 60 Hz presentation boundary still matter.

Body detail and appendage detail are independent. `--lod 12`, `16`, `20`, `24` or `32` selects a reduced body. `--appendage-lod 20` (default) retains one two-triangle ribbon per stalk and raised six-sided pupils made from four triangles; `32` uses four-sided stalks and pupil cones; `44` selects the original stalk/pupil meshes. Higher appendage settings can exceed the 80-primitive or scanline limits. Cutoff firmware preserves the requested body detail and drops unfinished geometry on overloaded scanlines. On older firmware, a budget rejection reports an error; `--adaptive` explicitly permits a lower body LOD or smaller size. Stalks and pupils use opaque solid black; pupil silhouettes are defined by geometry. Both bypass texture sampling and UV setup, eliminating atlas bleeding. The coarse pupil previously used two texture-masked faces; preserving a rounded outline without that mask now takes four solid faces per pupil. This adds descriptors when the pupils are visible, so UART traffic can increase despite less UV work on the FPGA. Eye whites remain camera-facing sprites; pupil meshes keep their head-facing orientation as the camera orbits. Invalid uploads leave the previous scene active. More geometry increases UART traffic and may lower scene update rate; HDMI refresh stays at 60 Hz.

```sh
python3 tools/slug_demo.py --preview build/slug.png
python3 tools/slug_demo.py --preview build/slug-blink.png --time 4.2
python3 tools/slug_demo.py --port /dev/ttyUSB1 --duration 20
make slug                 # asset/animation checks and UART-to-video comparisons
```

The native preview renders all 640×480 pixels. The live demo defaults to scale **`.60`**, retaining all **44 body triangles** and Gouraud lighting. The former `.65` default left too little scanline headroom: the original 720-pose sweep missed intervening poses that could exceed the 1,800-clock admission limit. `make slug` now checks 2,880 sampled poses: a complete orbit sweep plus 120 Hz off-grid samples of the expensive view across differing animation phases over twenty minutes. At `.60`, the largest sampled estimate is **1,736 clocks**; the selected worst pose admits at **1,728 clocks** in RTL and matches the independent pixel reference. These finite samples do not prove every possible pose. Current firmware accepts overloaded scenes and truncates unfinished scanlines; the conservative default still avoids visible truncation in the sampled poses. `--scale` permits further size adjustment. Tests retain the original quantized Gouraud regression poses at their original scale, and `make test` includes the expanded offline slug checks. Asset provenance and source hashes are in [assets/slug/SOURCE.md](assets/slug/SOURCE.md). To regenerate the converted assets without modifying the original game:


```sh
make slug-assets PS1SLUG_SOURCE=/home/andre/GIT/PS1Slug
```

The demo prepares the next scene on a worker while the current scene is being submitted. To measure the effect on your machine, run `python3 tools/slug_demo.py --port /dev/ttyUSB1 --profile`; add `--no-prefetch` for a synchronous comparison. The timing report separates preparation, serial submission and write/ACK waiting. With streaming there is one acknowledgement per geometry frame, plus an acknowledgement for each eye-palette update. ACK waiting includes FPGA validation, vertical blank and USB latency. Wire time uses the actual transmitted byte count.

Current firmware removes the former 480-line cost-prediction pass from frame submission, saving about 7–8 ms for the large floor. Descriptor/bin validation is retained. The demo prints a measured peak since reset rather than a prediction; CSV `cycles` is empty when prediction is unavailable. Streaming at the default 60 FPS now uses VBlank ACKs for pacing. `--pacing host` selects the previous host timer for comparison; lower requested rates keep host pacing. Add `--profile-csv build/slug-profile.csv` for per-frame geometry/packing/patch timings, submission CPU time and sleep/overshoot measurements. `make profile-pipeline` separates UART, descriptor/bin checks and VBlank in RTL simulation. The [profiling results and commands](docs/slug-performance.md) explain the late-orbit timing margin and the byte-compatible Python encoder improvements. The host remains compatible with earlier streamed-frame firmware; removing cost prediction requires the updated bitstream.

## Python API

```python
import sys
sys.path.insert(0, 'tools')
from vibe3d import Client, Triangle, Vertex
from atlas import image_atlas

with Client('/dev/ttyUSB1') as fpga:
    fpga.upload_atlas(*image_atlas('atlas.png'))
    result = fpga.present([
        Triangle((Vertex(100, 100, 0.2, 0, 0),
                  Vertex(300, 100, 0.1, 1, 0),
                  Vertex(100, 300, 0.2, 0, 1)), texture=0)
    ])
    print(result, fpga.status())
    # fpga.clear() presents an empty scene.
```

For viewport-crossing triangles, `guard_band_order(vertices)` returns a safe cyclic vertex order or `None`. When it returns vertices, `Triangle(vertices, guard_band=True)` can retain the original triangle using existing descriptor and scanline bounds. Clip against the near plane first, and fall back to viewport clipping when the helper returns `None`. Rectangles use the normal in-viewport path.

Triangles can use the atlas (`texture=0`) or a solid RGB565 color, and both accept the same per-face `light` multiplier in `[0,1]`. Defaults select full brightness. Compute ambient/diffuse lighting on the host from the face's world- or camera-space points before projection:

```python
from vibe3d import Triangle, Vertex, face_light

world_face = ((0,0,0), (1,0,0), (0,1,0))
brightness = face_light(world_face, light_direction=(.4,.6,1), ambient=.2, diffuse=.8)
vertices = (Vertex(20,30,.2,0,0), Vertex(140,30,.2,1,0), Vertex(20,150,.2,0,1))
textured = Triangle(vertices, texture=0, light=brightness)
solid = Triangle(tuple(Vertex(v.x+180,v.y,v.inv_z) for v in vertices),
                 texture=None, color=0xf800, light=brightness)
# Submit [textured, solid] together with Client.present().
```

Gouraud triangles supply a brightness at each vertex and set `gouraud=True`. This works with the atlas or a solid base colour:

```python
vertices = (Vertex(100, 100, .2, 0, 0, light=.25),
            Vertex(300, 100, .2, 1, 0, light=1),
            Vertex(100, 300, .2, 0, 1, light=.6))
textured = Triangle(vertices, texture=0, gouraud=True)
solid = Triangle(vertices, texture=None, color=0xffff, gouraud=True)
```

Vertex intensities are in `[0,1]`; `Triangle.light` optionally multiplies all three before quantization. Intensity is interpolated in screen space, while UVs and depth retain their existing perspective handling. Gouraud rectangles must be split into two triangles. When projection makes a face almost edge-on and its lighting gradients exceed the signed Q16 range `[-16,16)` per pixel, the host uses the mean vertex intensity as flat lighting for that face. Geometry, UVs and depth are preserved, and other faces retain Gouraud shading. Direct invalid Gouraud records are still rejected. The shader clamps intensity and applies it after texture lookup and colour-key testing. The slug uses Gouraud on its body, flat light on the ground, baked shading in the eye sprite, and opaque black for stalks/pupils.

Texture wrapping is selected per triangle with `wrap=(x,y,width,height)`. Wrapped UVs are **tile-relative**: increasing U or V by one repeats that tile once, including for negative coordinates. Regions must have power-of-two dimensions, be aligned to their dimensions, and lie inside the selected atlas. Wrapping supports flat/Gouraud textured triangles and flat rectangles; solid colours have no UVs.

```python
floor = Triangle((Vertex(100, 100, .2, 0, 0),
                  Vertex(300, 100, .2, 4, 0),
                  Vertex(100, 300, .2, 0, 4)),
                 wrap=(32, 128, 32, 32))
```

Without `wrap`, UVs keep their existing normalized-atlas clamp behaviour. The host subtracts whole UV periods to handle negative coordinates and adjusts the common depth/UV scale when needed to fit the 18-bit homogeneous attributes. The FPGA takes fractional UVs after perspective correction and applies the tile origin/size with shifts and bitwise OR. No extra triangles, texture copies, descriptor bytes, block RAMs or DSPs are needed; preparation and pixel issue retain their original cycle schedule.

`face_light` implements flat Lambert diffuse plus ambient illumination. Winding determines the face normal; `light_direction` points from the surface toward the light, in the same coordinate system as the face. `two_sided=True` lights either normal orientation. Reuse the same brightness for all triangles produced by clipping that face. Custom host lighting can supply `light` directly. Brightness is quantized in increments of 1/128; RGB565 components are multiplied and truncated independently. Full brightness preserves the original colors exactly.

To see lit textured and solid faces in one scene:

```sh
python3 tools/serial_demo.py --port /dev/ttyUSB1 --lighting --materials mixed
```

`--materials solid` selects all solid faces; `textured` is the default. The cube calculates lighting per original face before clipping. Solid triangles skip UV setup and use their base colour while retaining perspective-correct depth testing. Color-key transparency tests the original texture texel or solid base color **before** lighting: a visible sample shaded to black still writes color and depth. The material is held by the span engine until its twelve-clock shader drain completes; no additional block RAM or descriptor bytes are needed. Material scenes require feature bit 3, and the client rejects old firmware before upload. Rebuild and program the matching FPGA bitstream.

`Vertex` contains screen X/Y in stored pixel samples, positive inverse camera depth, and normalized U/V. The client applies one common inverse-depth scale to the entire scene, quantizes coordinates, normalizes winding and packs vertices. It checks the resulting Q30 gradients too: nearly edge-on triangles can overflow even with valid vertices. When needed, the client reduces the common q/uq/vq scale and requantizes the whole scene, preserving perspective and relative depth. Scenes that cannot fit both depth and gradient precision fail on the host before submission. Low-level callers must clip to the viewport themselves. The cube demo includes near-plane and viewport polygon clipping; screen clipping interpolates q/uq/vq to preserve perspective.

The renderer produces one sample for each of the 640 output pixels, with horizontal and vertical focal lengths of 400.

An invalid or interrupted frame stream leaves the displayed scene unchanged.

## Scene scheduling and hardware

A frame has 800×525 sample periods at 25.2 MHz. Horizontal timing is 640 active, 16 front porch, 96 sync and 48 back porch; vertical timing is 480 active, 10 front porch, 2 sync and 33 back porch. Both sync polarities are negative. The HDMI transmitter signals VIC 1, 4:3 and full-range RGB. Each rendered sample is emitted once. There is no audio or HDCP.

Rendering runs at 63 MHz. The host computes signed fixed-point edge slopes and intersection origins at each edge's first covered line. Floor-rounded coefficients underestimate the exact intersection by less than 481/2¹⁶ pixels across the 640-pixel viewport across the viewport. Validated coefficient ranges allow 21-bit pixel bounds and 29/30-bit edge equations without losing precision. The registered estimate sum stays in an ALU54D DSP block; narrowing its consumer does not move the sum into logic. The FPGA evaluates that estimate with its shared multiplier and corrects it against the original biased integer edge equation, preserving exact top-left coverage without division. Horizontal and non-crossing edges skip this work. A scanline allows **2,000 render clocks**. Fragment issue stops at **1,960 clocks**; the twelve-clock shader drain completes before the **1,980-clock completion guard**, leaving room for synchronized request/completion handoff. Overloaded scenes are accepted: a line displays its completed work and drops remaining pixels/primitives. Clearing happens first, so unfinished areas retain the background or earlier primitives. Submission order determines what disappears first. No additional framebuffer is used. Clearing color and depth takes 320 clocks through even/odd RAM banking and starts alongside bin fetching. The first descriptor and span are prepared while clearing runs; pixel dispatch waits for clearing to finish. The renderer interpolates q, uq and vq, uses the reciprocal ROM for perspective correction, clamps texture coordinates, and depth-tests before writing RGB565. Equal depth preserves the earlier submitted primitive.

The host clips and quantizes vertices, normalizes winding, checks gradient precision, and prepares 24-word descriptors. FPGA uploads check descriptor ranges and bin-mask references before presentation. Descriptor reads include a registered bank-multiplexer stage and three-cycle valid/tag tracking, including explicit flushes after early rejection.

Each scene contains twenty-four-word descriptors. Sixty eight-line bands each hold a 64-bit mask for small scenes or an 80-bit (80 preset) / 112-bit (106 preset) mask above 64 primitives. The renderer loads one 16-bit group at a time, skips the unused tail of each group and traverses candidate bits in submission order, rejects exact Y-bound misses, clips spans using top-left edge rules and renders covered samples at one fragment per clock.

`FRAME_STREAM` waits for VBlank as soon as descriptor/bin validation is complete. There is no full-frame rendering-cost prediction pass or duplicate renderer: the live scanline deadline safely bounds overload. CRC, codec, descriptor, arithmetic-range and bin-reference checks remain mandatory. Firmware feature bit 9 marks prediction fields as unavailable (`0xffff` on the wire, `None` in Python). `GET_STATUS.measured_max` reports the actual renderer peak since reset; it is not the cost of the scene just committed. A separate span engine owns the active pixel position, material, gradients and attribute accumulators. An independent fetch engine traverses candidate bits, rejects exact Y misses, and fills a one-descriptor register buffer while the preparation engine processes the previous descriptor. That buffer transfers atomically into the active preparation registers; fetch can then proceed while preparation and drawing run. Vertex-crossing flags are resolved during prefetch. Attribute setup issues six X/Y products on consecutive multiplier clocks and completes in nine clocks instead of fifteen. The preparation engine waits only for a descriptor or for the span engine to accept its result. A twelve-clock gap after each span lets keyed texels and depth writes finish before the next span reads depth. Attribute setup launches the Y product while the X product travels through the DSP. **Primitive capacity does not guarantee that many overlapping triangles fit a scanline.**

Accepted scenes switch banks, bins and background during vertical blank, before line-zero rendering. A rejected scene leaves the active scene unchanged. Unexpected runtime deadline failure remains latched on LED 1 and in status.

| Block RAM allocation | Blocks |
| --- | ---: |
| Two color scanlines (even/odd banks) | 4 |
| One true dual-port depth scanline | 1 |
| Reciprocal table | 1 |
| Atlas indices (20 KiB, five explicit banks) | 10 |
| Shared RGB565 palette (256 entries) | 1 |
| Two descriptor banks | 8 |
| Both scenes' bin masks | 1 |
| RGB/gain delay (16×32 distributed RAM) | 0 |
| **Total** | **26 / 26** |

Each scene uses four (80 preset) or five (106 preset) 512×32 descriptor banks, retaining regular aligned word accesses and two-clock reads. Packet payload storage uses distributed RAM. Streaming reuses all 256 bytes as a receive FIFO and requires no additional block RAM. The decoder borrows active descriptor/bin read ports between scanlines while the renderer is idle; rendering takes priority. Registered addresses, input checks and a private 32-bit scratch word keep decoding off the pixel timing path. Upload strobes and the inactive scene RAM are reused. Atlas and palette RAM have separate read/write ports, so uploads do not stall rasterization. The palette lookup occupies an existing pipeline register stage. Gouraud evaluates its light plane in parallel with preparation and delays the resulting per-pixel gains in a RAM FIFO; throughput remains one pixel per clock and the shader drain remains twelve clocks. Bin loading and traversal share one 16-bit candidate-mask register per renderer, instead of holding the full band mask. Group reads retain their registered RAM-address stages. The two PLLs generate 126 MHz serialization / 25.2 MHz pixels and an independent 63 MHz render clock. Existing toggle synchronizers and stable-payload constraints handle the pixel/render crossing; UART RX has a two-flop synchronizer. No blanket inter-clock timing exceptions are used.

## Wire protocol, version 1

Each packet is `COBS(raw) + 0x00`. Raw bytes are:

| Field | Bytes |
| --- | ---: |
| Version = 1 | 1 |
| Opcode | 1 |
| Sequence ID | 2 |
| Payload length (maximum 256; FRAME_STREAM maximum 10240 (80 preset) or 13312 (106 preset)) | 2 |
| Payload | 0–256; FRAME_STREAM 0–10240 or 0–13312, depending on preset |
| CRC-16/CCITT-FALSE of header and payload | 2 |

Multibyte fields, including CRC, are little-endian. CRC uses polynomial 0x1021 and initial value 0xffff, without reflection or final XOR. Invalid COBS, version or length causes packet discard. Legacy CRC failures are discarded; a structurally complete streamed frame with a bad CRC returns status 8 for a prompt retry. An incomplete packet times out after 100 ms. A zero delimiter resynchronizes the parser. The host uses stop-and-wait with a default two-second timeout and three attempts. The FPGA replays the cached response for a repeated last sequence/opcode/length/CRC fingerprint, preventing duplicate draw insertion.

Response opcode is request opcode OR 0x80; sequence matches the request. The first payload byte is status. Send no new command before its response. Texture chunks are applied only after complete packet validation. Streamed frames commit only after validation.

| Opcode | Command | Request payload |
| --- | --- | --- |
| 0x01 | HELLO | Empty |
| 0x02 | GET_STATUS | Empty |
| 0x03 | GET_FEATURES | Empty |
| 0x16 | FRAME_STREAM | Frame header, descriptor patches, then bin patches; one final ACK |
| 0x20 | WRITE_TEXTURE | Target u8 (0 indices, 1 palette), offset u16, count u8, then count u8 indices or RGB565 u16 entries |

Scene uploads use `FRAME_STREAM` exclusively. The former BEGIN, DRAW, WRITE_BINS, PRESENT and ABORT opcodes are unsupported. Packet framing and protocol version remain 1.

`FRAME_STREAM` requires feature bit 7. Its eight-byte header is `<flags:u8, triangle_count:u8, background:u16, base_generation:u16, target_generation:u16>`. Flag bit 0 selects a keyframe (base generation must be zero); bit 1 enables per-pixel fog. Bit 2 enables homogeneous-edge descriptors in that scene; clients must first check feature bit 15. Bit 3 marks a host request for background-coloured fog so older firmware rejects it; the new FPGA always blends fog toward the scene background and does not use this bit as a rendering mode. A fogged header is followed by one shift byte (0–12) and 64 visibility bytes (0–128), before the descriptor patches. The table switches atomically with the scene. In a homogeneous-enabled scene, first-edge scanline 480 marks a three-half-plane descriptor whose edges apply over the descriptor’s scanline bounds; otherwise that field has its usual meaning. The mode switches atomically with the scene. Count is 0–80 or 0–106 depending on the selected preset; counts above 64 require feature bit 12. Target must be current generation plus one modulo 65536. A delta requires a valid displayed scene and a matching base generation.

Each target descriptor starts with a source byte: `0x80` selects a zero-filled 96-byte descriptor; `0..79` (80 preset) or `0..105` (106 preset) selects an existing active descriptor (deltas only, within the active count). Patches cover all 24 words. Every control byte contains two four-bit masks, one per successive little-endian 32-bit word. For each set mask bit, an XOR literal follows for that byte lane, low lanes first and low word first. Control zero is followed by a run count 1–8 of unchanged **word pairs**. Runs cannot cross a descriptor boundary. After the last descriptor, the same codec covers 120 words / 480 bytes of bins (150 words / 600 bytes above 64 primitives in the 80 preset; 210 words / 840 bytes in the 106 preset) without a source byte; the baseline is active bins for deltas, all zeros for keyframes. All words must be covered exactly, with no trailing bytes.

The immutable active scene remains the baseline throughout decoding. Inactive writes can occur before EOF, but a frame commits only after the full packet CRC, codec syntax, descriptor ranges and bin references pass, without running a full-frame workload prediction. The final ACK uses the PRESENT response layout and waits for VBlank. A rejected or interrupted upload preserves the active scene. A retry of the last successfully committed packet replays its ACK without swapping again. The host updates its baseline only after that ACK; timeout/reset ambiguity discards the cache, and a generation mismatch triggers one keyframe resynchronization. Status 7/8 replies include the current generation (`status:u8, generation:u16`).

| Descriptor word | Contents |
| --- | --- |
| 0 | Minimum Y in bits 0–15 and inclusive maximum Y in bits 16–28, Q4; `[1,0]` marks an empty primitive. Wrapped materials use bits 29–31 for tile data |
| 1 | Origin vertex X/Y, Q4 X in bits 0–13 and Y in 16–28; Gouraud uses bits 14–15 and 29–30 for light-plane data; bit 31 enables UV wrapping on textured materials or vertex colours on material ID 2 |
| 2–4 | Origin q, uq, vq in low 18 bits; Gouraud uses high 14 bits for light-plane data |
| 5, 7, 9 | Edge A in low signed 14 bits, B in signed bits 16–30. Bits 14–15 and 31 carry wrap data or canonical sign extension |
| 6, 8, 10 | Biased edge C in low signed 29 bits; high 3 bits carry wrap data or canonical sign extension |
| 11–16 | Signed gradients gx/gy for q, uq, vq, in Q30; constant-colour solids reuse word 13 low 16 bits for RGB565 color and ignore UV gradients |
| 17 | Material ID bits 0–1 (0 flat atlas, 1 Gouraud atlas, 2 Gouraud solid, 3 flat solid), color key bit 2, rectangle bit 3, rectangle xmin bits 4–13 and xmax bits 14–23, lighting code bits 24–31 |
| 18–23 | Edge pairs: slope in signed bits 0–26 and first-line low 5 bits in 27–31; origin in signed bits 0–27 and first-line high 4 bits in 28–31. Coefficients use Q16. |


For flat materials, the lighting code is zero for full brightness; codes 1–128 select gain `(code-1)/128`. Codes 129–255 are rejected. Constant-colour solid materials use word 13 low 16 bits for their base color and only interpolate q; the host emits zero UV origins. Vertex-colour material ID 2 instead reuses the UV and scalar-light planes for RGB; see [the encoding and limits](docs/vertex-colors.md).

For Gouraud materials, bits 4–31 of word 17 hold coefficients instead of flat light/rectangle bounds. Let `P = (C & 0xffffffff) | ((gx & 0x1fffff) << 32) | ((gy & 0x1fffff) << 53)`. `C` is signed Q16 intensity at screen origin and `gx,gy` are signed 21-bit Q16 gradients per pixel. Consecutive low-to-high chunks of P occupy words 2,3,4 bits 18–31 (14 bits each), word 17 bits 4–31 (28 bits), word 1 bits 14–15 (2 bits), and word 1 bits 29–30 (2 bits). Origin X/Y must be decoded from their low 14/13 bits. These unused bits preserve the 24-word descriptor and UART size. The host calculates coefficients from the quantized projected vertices; the FPGA evaluates the light plane with two parallel multipliers while coverage/UV preparation proceeds. Coefficients must describe intensities in `[0,1]` at the quantized triangle vertices. The signed 18-bit Q16 span accumulator covers that range plus the bounded rounding error. The shader retains its original cycle schedule.

For wrapped materials, let `W = x | (y << 7) | (shiftU << 15) | (shiftV << 18)`, where width/height are `128 >> shiftU` and `128 >> shiftV` (3-bit shifts). Bits 0–2 of W occupy word 0 bits 29–31; bits 3–11 occupy the high 3 bits of words 6,8,10; bits 12–17 occupy bits 14–15 of words 5,7,9; bits 18–20 occupy bit 31 of words 5,7,9. Word 1 bit 31 enables the mode. These are sign-redundant edge bits, preserving 24 words and coexistence with Gouraud data. Decode edge A/B/C by sign-extending their low 14/15/29 bits. Wrapped uq/vq origins may exceed q, but remain 18-bit unsigned. Upload validation checks tile alignment, atlas bounds and textured material type before presentation.

For rectangles, the host validates top-left, top-right and bottom-left vertices at constant depth and prepares the same attribute planes. Coverage includes top/left sample centers and excludes bottom/right. It consumes one descriptor and skips edge-intersection calculations. The Python API remains `Triangle(vertices, texture=0, color_key=True, rectangle=True)`.

Each stream contains four, five or seven 16-bit candidate-mask words per eight-line band; mask bits may only reference submitted descriptors.
Color-keyed zero texels suppress **both color and depth writes**. Zero remains opaque black when keying is disabled. Slug pupils use opaque solid RGB565 black `0x0000`; they have no texture or color key. Eye-white sprites retain texture transparency. The skin, eye sprite and grass share one atlas and palette. The client negotiates `GET_FEATURES` before sending keyed/rectangle primitives and explains when the FPGA needs an update. Atlas clients require feature bit 4 before any upload or scene submission. Rebuild and program matching firmware; the old RGB565 slot upload format is unsupported.

The atlas is row-major 128×160 or 128×128, depending on the preset, with one byte per texel, top-left origin, U increasing right and V increasing down. UVs are normalized over the entire atlas; the host packs tiles and remaps UVs, keeping endpoints inside each tile. There is no per-triangle texture rectangle or FPGA atlas packing. For preset 80, the slug skin occupies `(0,0,128,128)`, eyes `(0,128,32,32)`, grass `(32,128,32,32)`. The slug atlas shares its palette between the untouched RGB565 skin, eye sprite and a 16-colour reduction of the original floor artwork; palette lookup precedes transparency and lighting. Index zero is not intrinsically transparent: RGB565 zero is the keyed colour.

Index writes carry 1–252 bytes and must remain within 20,480 texels (80 preset) or 16,384 texels (106 preset). Palette writes carry 1–126 RGB565 entries and must remain within 256 entries. Both reject zero counts, wrong lengths and end overruns before writing RAM. `Client.upload_atlas(indices, palette)` uploads the palette and indices once (20,992 data bytes, 85 commands), and textures persist across scene changes. This replaces three 8,192-byte texture uploads; per-frame descriptor traffic is unchanged.

All responses below include status as byte zero:

- **GET_FEATURES**, 3 bytes: status u8, feature mask u16. Bit 0 = RGB565-zero color key; bit 1 = rectangle primitive; bit 2 = host-prepared descriptor/bin uploads; bit 3 = solid materials and per-face lighting; bit 4 = indexed atlas and palette upload contract; bit 5 = Gouraud lighting and packed affine light planes; bit 6 = tile-local UV wrapping; bit 7 = lossless FRAME_STREAM; bit 8 = bounded scanline cutoff instead of budget rejection; bit 9 = no blocking render-cost prediction; bit 10 = untextured RGB vertex colours; bit 11 = ordered RGB565 dithering; bit 12 = capacity above 64 primitives; bit 13 = per-pixel inverse-depth fog; bit 14 = dithered fog-table indexing; bit 15 = negotiated homogeneous edges. Older firmware returns unknown-command status.
- **HELLO**, 16 bytes: status u8, version u8, capacity u8, atlas count u8 (1), width u16, height u16, baud u32, line limit u16, physical line clocks u16. With feature bit 8, line limit is the fragment-issue cutoff (1,960), not a scene admission ceiling.
- **GET_STATUS**, 14 bytes: status u8, active generation u16, flags u8, staged triangle count u8, active predicted maximum u16, busiest validation line u16, measured rendering maximum u16, render status u8, protocol error count u16. Flag bits 0/1/2 mean active scene / building scene / poisoned scene. Render-status bit 0 is a real deadline fault; bit 1 records intentional scanline clipping since reset. The client exposes these separately as `deadline_error` and `scanline_clipped`. With feature bit 9 the predicted maximum and busiest line are `0xffff` (`None` in Python); measured maximum remains valid and is a peak since reset.
- **Successful FRAME_STREAM**, 7 bytes: status u8, active generation u16, predicted maximum u16, busiest line u16. With feature bit 9 both cost fields are `0xffff`; clients expose them as `None`.
- Other responses contain only the status byte.

Status values: 0 success, 1 unknown command, 2 invalid payload, 3 no usable staged scene, 4 triangle capacity exceeded, 5 invalid vertex/arithmetic overflow, 6 scanline budget exceeded, 7 frame baseline mismatch, 8 streamed packet CRC/receive failure. Invalid texture commands have no write side effects.

## Verification

`make test` runs hardware unit tests, Python protocol and demo tests, and UART-to-video integration through serialized bits. Stream tests cover frame patches, retries, corrupted and truncated packets, scene commits and recovery. The capacity, fog, homogeneous-edge and cutoff suites exercise their respective rendering paths; rendered frames are compared against software references. `make tunnel-seams` checks red-background tunnel scenes for gaps. `make fog` checks fog blending against several background colours. The historical legacy-command fixtures in `tools/serial_fixtures.py` are no longer part of the current test targets; the module also provides the software rasterizer used by active fixtures.

Logs and generated references are under `build/`. `make host` runs Python tests alone, including 51,200 cube poses with subframe angular steps; `make dsp-unit` compares the registered edge DSP against Gowin’s simulation model, including signed overflow, reset and stalled clocks; `make dsp-serial` runs the slug pixel comparisons with the actual vendor DSP model. `make stream-unit` checks generation wraparound, replay and stalled baseline reads; `make stream` tests streaming through real UART bits, including independent pixel comparisons, continuous adjacent frames, replay without a second commit, CRC failure, malformed/truncated patches, timeout recovery, wrong generations, invalid descriptors/bins, all descriptor RAM banks, reordered source indices and overloaded-scene acceptance; `make eyes` checks live palette updates, independent eye pixel references and 60 Hz frame cadence with 30 Hz eye lighting; `make cutoff` verifies truncated spans, preparation overload, unaffected adjacent lines, scene recovery and all fifteen clock phases; `make precision` reproduces an overflowing raw triangle and verifies four corrected poses against RTL and software rasterization; `make startup` checks cold-start HELLO through the real UART/core, a request overlapping reset, PLL relock and reset while target clocks are stopped; `make serial` runs the UART integration and phase sweep. `make lint` uses Gowin primitive declarations. `make synth` supplies supplementary Yosys synthesis; Gowin's placed reports in `impl/pnr/` determine actual resource usage and timing. Gowin uses its native GowinSynthesis engine, placement algorithm 2, and routing option 2. Select the same options for a GUI build, or run the supplied Tcl script. Clock periods remain unchanged. The asynchronous preset pins of the reset-release synchronizers are excepted from timing; their clocked paths and reset delivery to the core remain checked. `make gowin` checks the placed timing report and fails if setup, hold, recovery, removal or pulse-width checks fail, even if Gowin emitted a bitstream.

The previous slug showcase was verified on the user's display. This updated renderer needs board acceptance: program it, run the Python cube, check perspective and stable sync, upload a texture while rendering, submit a heavy scene and check bounded clipping, and exercise reset. Inspect `impl/pnr/vibe3d.tr` for setup, hold and reset-release timing before programming a rebuilt image.


The former `rtl/geometry.sv` and `rtl/divider.sv` are retained as reference/unit-test sources, but are excluded from the FPGA build. Rasterization remains scanline-only with no framebuffer. Host preparation increases UART traffic: the FPGA does less setup work, while descriptors grow from 50 to 96 bytes per primitive plus 484 bytes of bin-upload payload per scene. Streaming compresses these descriptors losslessly and avoids per-batch round trips.
