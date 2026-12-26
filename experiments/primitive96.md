# 96-primitive experiment

This is an isolated feasibility experiment, not the production renderer. The patch in `experiments/primitive96.patch` records the trial changes; it applies to the source state present when the experiment was made. It is intentionally not applied to the production RTL or host.

The trial uses a 128×128 indexed atlas and five 512×32 descriptor banks per scene (96 descriptors, double buffered). Large scenes use six 16-bit mask words per eight-line band, and the streamed keyframe limit is 12,288 bytes. It widens descriptor addresses and baseline source arithmetic for slots 80–95. The other scene, depth, shading and timing architecture remains unchanged.

The trial is **only prepared for the untextured rotating-triangles demo**. Atlas creation, slug, eye lighting, floor, tunnel, cube, terrain and all texture-path validation have not been ported or validated for the smaller atlas. Existing 128×160 atlas clients are incompatible. Do not treat this as a drop-in replacement or use the existing production demo commands with it. The trial host refuses atlas uploads of the old size, but texture functionality is not qualified. The 80-slot production bitstream is unchanged.

## Results from 2026-12-26

- A 96-triangle showcase matched the software reference through the UART-to-video Verilator harness at six animation times. The worst measured scanline was 814/2,000 clocks, with the 1,980-clock guard enforced.
- A separate integration test matched 96 descriptors, reversal including baseline source 95, rejection of count 97 without changing the displayed frame, and 64→96 transitions. These are finite simulations, not proof for every scene.
- Gowin placement on GW1NR-9C passed setup, hold, recovery, removal and pulse-width checks. Worst setup slack: **+0.174 ns** (tight). Logic 6,013/8,640; registers 4,608/6,693; CLS 4,073/4,320; BSRAM 26/26; DSP 8.25/10.
- Offline 720-frame benchmark: mean 6,028 request bytes and 20.09 ms minimum wire time at 3 Mbaud; excludes USB, FPGA validation and VBlank. Sustained 60 updates/s is not achievable for this animation at that wire rate.
- This candidate was not tested on a physical board. Generic RTL simulation and static timing do not establish device correctness.

## Trial commands

If `build/primitive96-trial` is still present, inspect its reports and program its candidate explicitly:

```sh
python3 tools/check_timing.py build/primitive96-trial/impl/pnr/vibe3d.tr
openFPGALoader -b tangnano9k build/primitive96-trial/impl/pnr/vibe3d.fs
python3 build/primitive96-trial/tools/triangles_demo.py --port /dev/ttyUSB1 --profile
```

This changes the FPGA's loaded configuration. To return to production, use `make program`, provided `impl/pnr/vibe3d.fs` is your intended production bitstream. Build artifacts can be removed or become stale; the source patch is the persistent record.

To recreate in an isolated copy, copy the project and apply the patch with `patch -p1`; do not apply it over unreviewed changes. Run `make triangles`, then generate `tools/trial96_fixtures.py` and run its command file with the serial harness. Build with `make gowin` in that copy, inspect timing and utilization, and perform board acceptance before considering integration. Existing texture demos and their assets must be adapted and tested separately.
