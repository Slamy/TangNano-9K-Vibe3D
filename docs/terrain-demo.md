# 64-primitive Gouraud terrain

```sh
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --profile
```

The scene is an 8×4 grid of quads: **64 useful triangles sharing 45 vertices**.
With the 80-slot bitstream, `--columns 10` selects 80 triangles sharing 55
vertices. See [the capacity and RAM changes](primitive-capacity.md).
Two travelling waves animate its height on a 12-second loop. A directional
light sweeps around it every six seconds. Shared analytic vertex normals
produce smooth ambient/diffuse Gouraud lighting, with 18% ambient illumination.
A generated 128×160 indexed atlas colours the surface from deep blue through
teal and green to sandy peaks. All assets are procedural.

The camera frames the complete height envelope, so every triangle stays on
screen without clipping, culling or changing topology. Stable triangle keys
allow the existing lossless frame codec to reuse the previous scene. The host
prepares one frame ahead in a spawned process while the serial owner waits
for the FPGA. At 60 FPS the stream ACK supplies VBlank pacing. No FPGA, clock,
resolution, UART baud or protocol changes are needed.

## Comparisons and previews

```sh
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --solid
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --shading flat
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --solid --shading flat
python3 tools/terrain_demo.py --preview build/terrain/gouraud.png --seconds 0
python3 tools/terrain_demo.py --preview build/terrain/flat.png --shading flat
python3 tools/terrain_demo.py --preview build/terrain/solid.png --solid
python3 tools/terrain_demo.py --preview build/terrain/light-opposite.png --seconds 3
python3 tools/terrain_demo.py --vertex-colors --preview build/terrain/undithered.png --preview-no-dither
```

`--solid` uses an untextured jade-green material and skips the atlas upload.
`--shading flat` uses each triangle's face normal; Gouraud is the default.
Previews use the independent software rasterizer and need no serial device.
The current bitstream and previews use [ordered dithering](dithering.md) to
reduce banding; `--preview-no-dither` provides a software comparison only.
The optional 256-sample FPGA mode retains the same projected display aspect.

`--fps` defaults to 60; `--duration 10` stops after ten seconds. `--seconds`
selects the animation's starting phase. `--scale .9` reduces the fixed display
size for extra scanline headroom, retaining all 64 triangles. There is no
automatic detail reduction. `--baud` must match the programmed FPGA.

## Performance and validation

```sh
python3 tools/terrain_demo.py --benchmark
make terrain
python3 tools/profile_pipeline.py summarize build/terrain/rtl-test.log --csv build/terrain/timing.csv
```

An offline 720-frame / 12-second loop at 640×480 and 60 updates/s measured
3.81 ms mean host preparation plus patch encoding on the development machine.
Steady requests average 3,473 bytes, p95 3,575 bytes and maximum 3,665 bytes,
including packet framing. At 3 Mbaud these require 11.58 ms average and
12.22 ms maximum wire time. The initial 6,305-byte keyframe takes 21.02 ms;
steady-state timing excludes that startup upload and the one-time atlas upload.
These are offline measurements, excluding USB latency and FPGA ACK/VBlank.

`make terrain` checks all 720 host frames for 64 nondegenerate, on-screen
triangles, consistent shared vertices, valid attributes and lossless delta
round trips. It also checks analytic normals, animation periodicity, materials,
atlas bounds and spawned-worker output. `make terrain-host` runs those host
checks alone. A full-loop conservative workload estimate peaks at 1,356 clocks.

The UART fixture samples four animation windows, including that estimated
peak and opposing light phases, and compares actual scanout pixel-for-pixel
against independent software references. Flat, solid Gouraud and solid flat
variants are included. Three relative clock phases (0, 7 and 14) exercise
UART bit-period variation as well as pixel/render timing. Continuous steady
frames must finish submission within 17 ms; every rendered line must finish
below a stricter 1,800-clock limit. Normal hardware still has its existing
1,960-clock issue cutoff and 2,000-clock scanline period.

The test harness's optional `--max-cycles=1800` enforces this demo's headroom;
its default remains the existing 1,980-clock handoff guard for other tests.
All three tested clock phases pass with a **1,346-clock measured peak**,
53,280 checked lines and 21 independent pixel comparisons. All 60 steady
timing samples reach **60 updates/s** in simulation, with 0.21–0.22 ms of
descriptor/bin validation. These figures exclude real USB and host scheduling.
Logs, software references and previews are written under `build/terrain/`.
Live board performance must be measured separately with `--profile`: its
output includes actual updates/s, request bytes, preparation, serial write,
ACK wait, measured peak clocks and protocol-error changes. Peak clocks and
the clipping flag are cumulative since FPGA reset, including earlier scenes.
