# 106-primitive experiment

This isolated feasibility experiment reduces the atlas to 128×128 and uses five 512×32 descriptor banks for each of the two scenes. At 24 words per descriptor, the banks hold 106 complete descriptors (2,544 of 2,560 words). Supporting more with this layout would require additional storage or smaller/repacked descriptors. Large scenes use seven 16-bit masks per eight-line band; the streamed frame payload limit is 13,312 bytes. Host-internal bin chunks use 16-bit offsets. These changes do not preserve compatibility with production host/firmware and are not applied to production.

The trial is **only prepared for the untextured rotating-triangles demo**. Texture assets, atlas builders, slug, eye lighting, floor, tunnel, cube, terrain and texture-path validation have not been ported or qualified for the smaller atlas. Existing 128×160 atlas clients are incompatible. This is not a drop-in replacement. The 80-slot production bitstream and separate 96-slot experiment are unchanged.

## Results from 2026-12-26

- Six 106-triangle scenes matched the software reference through the UART-to-video Verilator harness. The worst measured line was **884/2,000 clocks**, below the enforced 1,980-clock guard. This only describes the sampled showcase scenes.
- Separate integration tests verified reordering and reusing descriptor 105, rejecting a count of 107, transitions between 64 and 106 descriptors, and rejecting an out-of-range reference in the seventh bin group. Rejected frames left the displayed scene unchanged.
- The first placed implementation failed timing by 0.424 ns. The final candidate registers a frame-stream validation limit; its exact RTL passed the above simulations and Gowin placed setup, hold, recovery, removal and pulse-width checks. Worst setup slack: **+0.301 ns**. Logic 6,017/8,640; registers 4,613/6,693; CLS 4,066/4,320; BSRAM 26/26; DSP 8.25/10.
- Offline 720-frame benchmark: mean 6,596 request bytes and 21.99 ms minimum wire time at 3 Mbaud; excludes USB, FPGA validation and VBlank. Sustained 60 scene updates/s is not possible for this animation at that wire rate.
- The final candidate has not been tested on the physical board. Simulation and static timing do not prove physical device correctness.

## Trial commands

When `build/primitive106-timing` is present, inspect its reports and program this candidate explicitly:

```sh
python3 tools/check_timing.py build/primitive106-timing/impl/pnr/vibe3d.tr
openFPGALoader -b tangnano9k build/primitive106-timing/impl/pnr/vibe3d.fs
python3 build/primitive106-timing/tools/triangles_demo.py --port /dev/ttyUSB1 --profile
```

This changes the FPGA's loaded configuration. To return to production, use `make program`, provided `impl/pnr/vibe3d.fs` is your intended production bitstream. Build artifacts can be removed or become stale. The persistent source patch is `experiments/primitive106.patch`; it was checked with `patch --dry-run -p1` against the source state present when the experiment was made. Apply it only to an isolated copy with compatible sources. Run `make triangles`, then generate and run `tools/trial106_fixtures.py` and `tools/trial106_invalid_bins.py` through the serial harness. Build with `make gowin` in that copy, inspect timing and utilization, and perform board acceptance before considering integration. Existing texture demos and assets must be adapted and tested separately.
