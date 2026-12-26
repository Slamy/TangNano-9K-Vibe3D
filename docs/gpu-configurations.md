# GPU configurations

Select one of two compile-time configurations with `GPU_CONFIG`:

| Preset | Descriptors per scene | Indexed atlas | Large-scene masks per band | Stream payload limit |
|---|---:|---:|---:|---:|
| `80` (default) | 80 | 128×160 | 5 × 16 bits | 10,240 bytes |
| `106` | 106 | 128×128 | 7 × 16 bits | 13,312 bytes |

Both use four masks for scenes with at most 64 descriptors. The FPGA is synthesized for exactly one preset; there is no runtime hardware switch. The stream format uses the selected mask layout, and changing between small and large layouts forces a keyframe. The host identifies the preset from HELLO's capacity field and refuses unknown capacities. Frames prepared for one preset are rejected by a client connected to the other.

```sh
make gpu-test GPU_CONFIG=80
make gpu-test GPU_CONFIG=106
make gowin GPU_CONFIG=80
make gowin GPU_CONFIG=106
make program GPU_CONFIG=80     # or 106
```

The Gowin build copies sources and assets into `build/gpu-<preset>/width-<width>/project`; only a passing bitstream/report is copied to the neighboring `validated` directory. Programming checks that directory's timing report before loading the bitstream. The pre-existing `impl/pnr/vibe3d.fs` is not overwritten. Choose `RENDER_WIDTH=256` if desired; the default is 640. Changing width requires a separate build.

Live demo clients detect the connected GPU. The cube, tunnel, terrain and rotating-triangle demos support either configuration. The textured slug uses an atlas extending below row 127 and therefore requires preset 80. Its procedural `--wireframe` atlas works with either preset. For offline triangle, tunnel and terrain previews and benchmarks, specify `--gpu-config 80` or `--gpu-config 106`; the offline default is 80. A live `--gpu-config` argument, when supplied, must match the connected device in the terrain and tunnel demos. The triangle demo warns on a mismatch and uses the connected preset. The tunnel Verilator capture uses the corresponding simulation build.

For host code use `GPU_80` or `GPU_106` from `vibe3d`, or the connected `client.config`. Pass it to `prepare_scene(..., config=client.config)` and atlas/UV helpers where appropriate. `Client.present` uses the negotiated preset automatically. `PreparedScene.config` is immutable metadata that travels with worker results; it is checked before submission. The 106-preset internal bin chunks have 16-bit offsets; these are host-side representations, not new UART commands.

The 106 preset trades the last 32 atlas rows for descriptor storage. Both presets retain a 2,000-clock scanline and one-fragment-per-clock pipeline; additional slots do not guarantee that an overlapping scene fits. More descriptors can increase UART traffic. Every selected build must pass Gowin's placed timing checks, and FPGA behavior must be checked on the actual board independently of simulation.

The 640-wide builds checked on 2026-12-26 both passed placed timing: preset 80 had +0.090 ns worst setup slack and used 5,950 logic / 4,032 CLS / 26 BSRAM; preset 106 had +0.177 ns and used 6,029 logic / 4,058 CLS / 26 BSRAM. Both margins are tight. These are build-specific results, not a guarantee for future source or tool changes; the new integrated bitstreams have not yet been board-tested.
