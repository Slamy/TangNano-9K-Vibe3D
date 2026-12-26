# Project guidance

This project is a scanline 3D renderer for the Tang Nano 9K. It renders without a framebuffer. Preserve rendering throughput and full-width 640×480 output when making changes, unless the user requests a tradeoff. Prefer moving scene preparation to the host; the FPGA should concentrate on rasterization.

## GPU presets

The supported build-time presets are `GPU_CONFIG=80` (80 primitives, 128×160 atlas; default) and `GPU_CONFIG=106` (106 primitives, 128×128 atlas). The FPGA is synthesized for one preset without runtime compatibility hardware. Live clients detect the preset from HELLO; offline previews may select `--gpu-config`. The textured slug requires preset 80; its procedural wireframe mode supports both presets. Preserve both presets and their separate build artifacts when changing the renderer.

## FPGA compatibility and protocol

- Do not add FPGA compatibility modes or legacy protocol paths that consume resources. Update the host and tests to match the current FPGA design instead. If a change requires an incompatible bitstream, state that clearly.
- Scene uploads use `FRAME_STREAM`. The former BEGIN_SCENE, DRAW_PREPARED, WRITE_BINS, PRESENT and ABORT_SCENE upload commands are removed. HELLO, GET_STATUS, GET_FEATURES and texture uploads remain supported. Packet retry/replay for the current protocol is required and is not a legacy upload path.
- Fog has a scene-configurable color independent of the background; the host defaults it to the background when unspecified.

## Builds and verification

- The device is resource constrained. Check placed Gowin timing and the utilization report after substantive RTL changes; simulation alone does not establish hardware timing. Report the worst setup slack and any tight margin, as well as resource changes when relevant.
- Use an isolated build directory for experiments so the existing production bitstream is not overwritten. `make program GPU_CONFIG=80` or `make program GPU_CONFIG=106` programs that preset's timing-validated build; check the selected preset and artifact before suggesting or running it. Do not imply that a generated bitstream has been tested on the physical board unless it has been.
- Useful checks include `make fog`, `make homogeneous`, `make tunnel-seams`, `make stream-unit`, `make dither-unit`, and the Python host tests. `make cutoff` sweeps multiple clock phases and can take considerably longer. The full `make test` also requires Icarus Verilog.
- Historical legacy-command fixtures in `tools/serial_fixtures.py` are not current protocol tests. That module also contains the software rasterizer used by active fixtures; retain that functionality.

## Reference build (2026-12-25)

The isolated stream-only, background-colored fog build at `build/stream-only-jokhVK/impl/pnr/vibe3d.fs` passed placed timing with 0.090 ns worst setup slack. Its report showed 5,950/8,640 logic, 4,032/4,320 CLS, 26/26 BSRAM and 8.25/10 DSP. The margin is tight; do not assume future builds meet timing without checking. This bitstream was not tested on the physical board in that session. Build artifacts can be removed or become stale; verify that any referenced bitstream matches the current source.
