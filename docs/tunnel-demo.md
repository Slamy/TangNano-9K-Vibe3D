# Rocky tunnel flythrough

```sh
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --profile
```

The camera flies forward through an irregular eight-sided tunnel, following
gentle bends with a little banking and drift. Rock vertices and UV coordinates
stay fixed in world space; sections pass behind the camera and new sections
appear beyond the black fog. A camera-mounted headlamp supplies ambient and
diffuse Gouraud lighting. The shader's normal ordered dithering is retained.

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
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --speed 4 --duration 20 --profile
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --segments 4 --profile
python3 tools/tunnel_demo.py --benchmark
```

`--speed` is forward speed in world units/second; the default is 2.4.
`--seconds` sets the starting animation time. A GIF preview contains two
seconds at 12 FPS; other preview formats save one image. Previews use the
independent software rasterizer. `--transport legacy` permits protocol
comparison; streaming is selected automatically when supported.

## Validation

```sh
make tunnel-host
make tunnel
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
