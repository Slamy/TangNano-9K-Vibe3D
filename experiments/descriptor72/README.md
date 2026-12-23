# 72-descriptor packing experiment

**Result: functionally correct, rejected for production because it fails the
existing 63 MHz clock requirement. Production RTL and `impl/pnr/vibe3d.fs`
retain the working 64-slot design.**

The candidate is saved in `prototype.patch`, based on commit
`77d6841`. It packs 72 × 24 × 32 bits into three 512 × 36-bit RAMs per scene,
using the same six descriptor blocks and 26 total BSRAM blocks.

| Placed full-chip result | Existing 64 slots | Final 72-slot prototype |
|---|---:|---:|
| Logic cells | 5,776 / 8,640 | 7,758 / 8,640 |
| Registers | 4,452 / 6,693 | 4,789 / 6,693 |
| BSRAM blocks | 26 / 26 | 26 / 26 |
| DSP units | 5.75 / 10 | 5.75 / 10 |
| Render Fmax | 63.174 MHz | 50.140 MHz |
| Setup violations at 63 MHz | 0 | 316 |

The prototype has zero hold violations, but worst setup slack is −4.071 ns.
It also occupies 4,265 / 4,320 CLS sites (99%). The failed paths include RAM
addressing and existing shader logic: extra logic and routing congestion
affect the rest of the design as well.

## Layout and attempts

For logical word `a`, the containing 36-bit word is `floor(32*a/36)` and the
bit offset is `(32*a)%36`. Wide words are striped across three RAM banks.
Adjacent wide words can therefore be read in parallel, even when a logical
word crosses a boundary. This preserves a two-clock random read and one
32-bit output word per clock. Inactive-scene writes use read/modify/write,
accepting one request every three clocks, matching the decoder's fastest
descriptor write schedule.

The initial constant-division address mapping reached only 52.119 MHz in
isolation. Small lookup tables and folded bank-offset arithmetic improved
that isolated result to 65.007 MHz. However, the first integrated build reached
39.837 MHz because address generation preceded that mapping.

The final candidate generates an incrementing physical address directly in
the renderer and shares a registered logical mapper for uploads, validation
and idle-slot baseline reads. It reaches 50.140 MHz in the full design, still
below the requirement. An isolated passing result was insufficient.

Scenes of at most 64 primitives retain their four mask groups, existing
packet sizes and rendering schedule. Larger scenes use five groups, with
unused high bits checked. Crossing the 64-slot boundary forces a keyframe.
The candidate also adds feature bit 10, capacity negotiation, an extended
bin-upload command and sufficient stream payload length for 72 descriptors.

## Functional and cycle checks

- 5,730 full-rate RAM reads pass, including random overwrites and minimum
  three-clock write spacing, using the installed Gowin SDPX9B simulation model.
- Host tests, stream decoder unit tests and startup/reset integration pass.
- UART integration passes independent pixel comparisons for 64, 65 and 72
  slots, source index 71, reordered descriptors, stride transitions, malformed
  masks, capacity rejection and legacy uploads including an offset above 255.
- The same nine slug orbit windows contain 54 steady-state timing samples.
  Both versions simulate 60 scene updates/s. Their renderer summaries are
  identical: 29,760 bounded lines, peak 1,776 cycles, and identical fetch,
  preparation and pixel overlap counts. Mean validation time grows from
  0.157 ms to 0.177 ms.

These are simulated cycle counts. A simulator does not model placed wire
delays, so the 60 Hz simulation result cannot override the failed timing check.
The complete `make test` suite was not run; Icarus Verilog is unavailable here.
No board programming was performed.

Machine-readable results are in `results.json`. Detailed local artifacts are
under `build/descriptor72/`: `baseline/`, `full/impl/pnr/`, `orbit-rtl.log`,
`capacity-rtl-final.log`, `startup.log`, and the RAM model test logs.

## Reproduce the candidate

Apply the patch in a disposable checkout based on the commit above. It changes
RTL, the host codec, build source lists and tests. The experimental Tcl scripts
keep their build outputs separate from the production `impl/` directory.

```sh
git apply --check experiments/descriptor72/prototype.patch
git apply experiments/descriptor72/prototype.patch
make host stream-unit descriptor-ram startup capacity lint
GOWIN_HOME=/opt/GOWIN/IDE bash tools/gowin.sh experiments/descriptor72/full.tcl
python3 tools/check_timing.py build/descriptor72/full/impl/pnr/vibe3d.tr
```

The final command is expected to reject the prototype's timing. The saved
bitstream is unsuitable for the current 63 MHz clock.

Further work would need to reduce the packing hardware substantially and
shorten its physical RAM-address path. This experiment establishes that the
extra storage fits in the same RAM blocks; it does not establish a performance
preserving implementation.
