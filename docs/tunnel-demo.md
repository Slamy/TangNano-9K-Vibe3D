# Rocky tunnel flythrough

```sh
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --profile
```

The camera flies forward through an irregular eight-sided tunnel, following
gentle bends with a little banking and drift. Rock vertices and UV coordinates
stay fixed in world space; sections pass behind the camera and new sections
appear beyond the fog. A camera-mounted headlamp supplies ambient and
diffuse Gouraud lighting. The FPGA applies fog per pixel using interpolated inverse depth, beginning at camera depth 8 and reaching the background colour at depth 12, and retains ordered dithering. Colored fog requires the updated bitstream and streaming transport.

A deterministic procedural rock texture uses a repeating 128×128 region of
the existing 128×160 indexed atlas. Periodic texture warping, irregular stone
boundaries, grain and shaded edges make the tile seamless. Uploading the atlas
is a one-time startup operation. No external model or image files are needed.

The default mesh has three longitudinal sections and eight sides, or 48
triangles before near-plane/screen clipping and culling. It fits the existing
64-slot capacity in sampled views. `--segments 4` uses 64 source triangles,
needs the 80-slot bitstream after clipping, and costs more UART bandwidth.
That mode pads small scenes to 65 slots with zero-area descriptors, keeping
five bin words per band and avoiding forced keyframes at the 64-slot boundary.
The empty descriptors have no bin candidates and emit no pixels.

Geometry, lighting, clipping and descriptor preparation happen on the host.
One spawned worker prepares the next frame and lossless stream patches while
the serial owner submits the current frame. The default 60 FPS uses VBlank
ACK pacing. Full 640×480 output, UART baud and FPGA hardware are unchanged.
Frame updates still depend on actual USB latency and request size; HDMI stays
at 60 Hz even when a scene update takes longer.

## Options and offline previews

```sh
python3 tools/tunnel_demo.py --preview build/tunnel/still.png --seconds 1
python3 tools/tunnel_demo.py --preview build/tunnel/flythrough.gif
python3 tools/tunnel_demo.py --frames build/tunnel/frames --fps 30
python3 tools/tunnel_demo.py --frames build/tunnel/rtl-frames --verilator --fps 30
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --speed 4 --duration 20 --profile
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --segments 4 --profile
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --no-fog
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --solid
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --no-gouraud
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --background pink
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --no-guard-band
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --homogeneous
python3 tools/tunnel_demo.py --benchmark
```

`--solid` replaces the rock texture with grey solid-colour triangles. Both
the textured and solid materials use Gouraud lighting and distance fog; combine
it with `--no-fog` or `--homogeneous` as desired.

`--no-gouraud` uses a single light level per source triangle instead of
interpolating vertex lighting. It works with either material and with fog or
homogeneous edges.

`--background` sets the colour behind the tunnel, using a colour name or a
quoted RGB value such as `--background '#ff80c0'`. The colour is converted to
RGB565. Fog fades distant surfaces toward this colour; black remains the default.

With `--homogeneous`, when streamed firmware advertises homogeneous edges, the tunnel tries to keep
eligible near-plane-crossing faces in one descriptor. The host checks clipping,
fixed-point coefficient and attribute ranges, falling back to clipped triangles
if a face cannot be represented safely. Texture, depth and lighting planes
come from the original face and are shared with its clipped fallback, reducing
visible jumps as the representation changes. Homogeneous edges conservatively
cover the quantized clipped triangles to avoid gaps at shared edges. This path remains opt-in pending
hardware verification. Older firmware and legacy transport use clipped
triangles. Previews and offline benchmarks use the selected path.

The host keeps eligible viewport-crossing triangles intact, using the existing
renderer to limit spans to the screen. It falls back to clipping when the
fixed-point descriptor cannot safely represent a triangle. Near-plane clipping
is still performed. Guard-band edges are expanded conservatively by up to
2/16 of a pixel per axis to cover rounding gaps against clipped neighbours.
If the expansion would change which edge limits a scanline, the host clips that
triangle instead, avoiding stray spans near vertices.
Use `--no-guard-band` to compare the original clipping
path; this also works with previews and benchmarks.

`--no-fog` disables distance fog for the live demo, previews and benchmarks;
`--fog` restores it. Without fog, the far end of each generated tunnel section
can become visible.

`--speed` is forward speed in world units/second; the default is 2.4.
`--seconds` sets the starting animation time. A GIF preview contains two
seconds at 12 FPS; other preview formats save one image. Previews use the independent software rasterizer. Fog requires streaming, which is selected automatically when supported. Without fog, legacy transport is also available.

`--frames DIRECTORY` renders `frame_000000.png`, `frame_000001.png`, and so
on, until Ctrl-C. It uses the software rasterizer and advances animation by
`1/--fps` seconds per image, regardless of how long rendering takes. Add
`--duration` to stop after that many seconds of animation and `--seconds` to
set the starting pose. Existing frames are never overwritten; choose an empty
directory for a new sequence.

With `--frames DIRECTORY --verilator`, PNGs come from the simulated FPGA's
640×480 video output instead. The command builds the Verilator UART/video
harness if needed, uploads the scene (and atlas for textured walls), and
streams frames until Ctrl-C or the requested animation duration. It reports
deadline and scanline-clipping flags and the peak scanline cost; flags and
peak are since simulator reset. `--rtl-phase` selects the relative simulated
pixel/render clock phase from 0 to 14 (default 7).

This mode models the UART and RTL clocks and captures every completed display
refresh after the first scene is presented, including refreshes while later
scenes are transferred. Repeated images can therefore occur. `--rtl-capture
scene` instead saves one completed scanout per submitted scene. Animation
poses advance by `1/--fps`; in video mode submissions are ACK-paced rather
than delayed to match that interval. Rendering is slower than real time and
host/USB scheduling, analog HDMI behaviour and placed FPGA timing are not
simulated. The simulation pauses while the host prepares each next scene;
fatal RTL assertions can stop the run.
It requires Verilator, a C++ toolchain and the normal project dependencies.

## Validation

```sh
make tunnel-host
make tunnel
make guard-band
make homogeneous
```

Host tests cover 720 consecutive frames, valid clipped attributes and winding,
lossless stream round trips, distant/negative camera positions, empty padding,
ring continuity, spawned-worker equality and baseline recovery in the live
loop. The default benchmark writes CPU/wire estimates to
`build/tunnel/benchmark.json`; these exclude USB and actual FPGA scheduling.

The UART fixture sends four continuous flythrough windows, tiny steps across a
section boundary, and the denser variant. Eight independent software images
are compared against actual RTL scanout. Three relative clock phases check the
UART/render/pixel interface; a strict 1,800-clock limit checks scanline headroom.
Fixtures and logs are under `build/tunnel/final/`.

The default 720-frame benchmark uses **44–60 visible triangles**, averaging
**3,452 request bytes** (11.51 ms at 3 Mbaud), with a 4,405-byte maximum
(14.68 ms). The first keyframe is 6,006 bytes. Host preparation plus patch
encoding averaged 6.54 ms in the local run, overlapped with submission; these
CPU times depend on the machine and other running work.

The completed RTL checks cover **43,680 bounded lines and 25 independent pixel
comparisons**, including an extra window around the estimated worst pose at
11.25 seconds. The measured peak is **1,432 / 2,000 clocks**, below the stricter
1,800-clock test limit. All 39 steady default-mode samples sustain 60 updates/s
in simulation. Startup uploads, large jumps and the switch to the denser mesh
are excluded from that steady-state rate. Real USB/PC scheduling and board
behavior still require a live run. Results are saved in
`build/tunnel/results.json`; an animated preview is in
`build/tunnel/flythrough.gif`.

## Dense-mode transfer limits and USB latency

```sh
python3 tools/tunnel_demo.py --segments 4 --benchmark --fps 45
make tunnel-dense
```

For benchmarking, `--fps` selects the interval between sampled animation poses.
It does not measure live update rate. Nondefault results are saved separately,
for example `build/tunnel/benchmark-4-45fps.json`, preserving the default report.
A 720-frame dense run sampled at 45 FPS averaged 4,438 request bytes (14.79 ms
at 3 Mbaud), peaking at 5,872 bytes (19.57 ms). Some dense updates therefore
cannot fit one 16.67 ms refresh interval even with ideal USB delivery. Dense
RTL checks cover another 22,080 lines and nine reference images, with a tested
1,459-clock peak; they do not include USB/PC scheduling.

The live profile separates preparation from submission. Preparation runs in
the worker: only its exposed wait adds directly to the serial loop. For example,
22.60 ms submission plus 0.03 ms exposed wait predicts 44.2 updates/s. ACK wait
starts when `write()` returns, which can happen before the UART finishes sending;
do not add ACK wait to the wire estimate. The profile now includes submission
CPU time, packet construction, fallback patch encoding, serial write time and
read count. It also reports the rendering peak before the first tunnel frame,
since that FPGA counter is cumulative and may describe an earlier demo.

On Linux, profiling reads the USB serial driver's `latency_timer` if available,
including when the port is specified through a `/dev/serial/` alias. This is
read only. A 16 ms timer was confirmed on the development PC's ttyUSB1; short
ACK delivery is a possible contributor to missed submission windows. The
[Linux FTDI driver](https://codebrowser.dev/linux/linux/drivers/usb/serial/ftdi_sio.c.html#1640)
defines this setting in milliseconds. Compare the same live run with 1 ms:

```sh
printf '1\n' | sudo tee /sys/bus/usb-serial/devices/ttyUSB1/latency_timer
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --profile --segments 4 --duration 10
```

The write needs root because sysfs controls the driver. This changes neither
baud rate nor FPGA configuration; it may reset when USB is reconnected. Restore
the previous value with the same command using `16`. The live comparison is
needed to confirm whether this bridge implements the latency request and how
much it improves the measured update rate.
