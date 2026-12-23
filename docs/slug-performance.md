# Slug update-rate profiling

## Current fast commit path

The full-frame cost-prediction renderer has been removed. The hard scanline
cutoff already bounds live work, so the former 480-line dry run no longer
serves admission control. Descriptor/bin range checks, CRC, patch syntax,
source indices, generation handling and VBlank swaps remain unchanged.

At 640×480, body LOD 44, floor scale 4, black fog and 30 Hz eye lighting, seven
RTL windows with four adjacent updates each all reach 60 updates/s. Across
those windows, request wire time averages 6.81–9.46 ms, descriptor/bin checks
0.13–0.18 ms, cost prediction 0 ms and VBlank wait 6.79–9.48 ms. These are
simulated timings, excluding USB and host scheduling; board rate still needs
a live measurement. The former large-floor prediction took about 7.8 ms.

```sh
python3 tools/profile_pipeline.py generate --output build/no-predict/orbit.commands --floor-scale 4 --fog --times 0 5 10 15 20 24 26 --frames 4
build/serial_obj/Vserial_harness 1 build/no-predict/orbit.commands --profile > build/no-predict/orbit.log
python3 tools/profile_pipeline.py summarize build/no-predict/orbit.log --csv build/no-predict/fpga.csv
```

Feature bit 9 indicates unavailable prediction fields: `0xffff` in unchanged
response layouts, `None` in the Python client and an empty `cycles` CSV field.
`GET_STATUS.measured_max` and the normal demo progress line report the real
renderer peak since reset; this is deliberately not labelled as a measurement
of the newly committed scene. Historical timing logs remain readable. The
`admission_ms` log/CSV column is retained for compatibility and is now zero.

The placed build uses 5,776/8,640 logic cells, 4,452/6,693 registers,
26/26 block RAMs and 5.75/10 DSP units. Compared with the previous build this
frees 1,148 logic cells, 1,323 registers and two DSP units. Placed setup, hold,
recovery, removal and pulse-width checks pass; minimum setup slack is +0.044 ns.

The sections below retain historical results from before prediction removal.

The host and UART/FPGA simulation were profiled at 640×480, body LOD 44,
Gouraud shading, the former scale .65 and 3 Mbaud. The demo now defaults to
scale .60 for scanline headroom; the measurements below describe the earlier
.65 profile with the original baked eye sprite. There was no USB serial device available
in the profiling session. FPGA stage times below come from RTL clock counts;
they exclude USB and PC scheduling. They are not measurements of the new code
running on the user's board.

## CPU results

A whole-orbit cProfile run identified patch encoding as approximately 41% of
preparation time under the profiler. The encoder now uses explicit byte lanes
instead of allocating generators and lists for each word pair. COBS encoding
uses `bytes.find` and block copies instead of a Python iteration over every
UART byte. Both encodings retain their original bytes, including zero runs
and the trailing COBS code after a full 254-byte block.

Unprofiled comparisons on the profiling machine:

| Workload | Before | After |
| --- | ---: | ---: |
| Patch encoding, 7,425 actual descriptor/bin blocks | 294.81 ms | 100.71 ms |
| Full preparation, mean across 432 matched frames per version | 6.27 ms | 5.21 ms |
| Patch portion of those matched frames | 2.00 ms | 0.76 ms |
| COBS encoding, 180 actual frame packets | 30.00 ms | 1.70 ms |

The matched preparation comparison alternated old/new implementations across
nine orbit windows and checked identical payloads. The COBS comparison also
checked empty packets, zeros and 254-byte boundaries. Regenerating the timing
fixtures after both changes produced all 149 UART commands byte-for-byte
identically. Resolution, geometry, shading, traffic sizes and firmware are
compatible with the existing streamed-frame bitstream.

Use unprofiled runs to measure elapsed time; cProfile adds appreciable overhead:

```sh
python3 tools/benchmark_stream.py --frames 1800 --scale .65 --no-eye-lighting --csv build/slug-cpu.csv
python3 -m cProfile -o build/slug.prof tools/benchmark_stream.py --frames 1800 --scale .65 --no-eye-lighting
python3 -m pstats build/slug.prof
```

## FPGA timing

The timing harness observes CRC/request completion, descriptor/bin validation,
cycle-exact admission, VBlank commit and response generation. Its extra timing
outputs exist only in `sim/serial_harness.sv`; no FPGA counters or resources
were added.

Each window primes a baseline, then submits six adjacent frames with nominal
3 Mbaud UART timing. The warmup/jump is excluded. All 54 sampled updates reached
60 updates/s. Selected averages:

| Orbit time | UART receive | Descriptor/bin checks | Admission | VBlank wait | ACK after commit |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 s | 7.84 ms | 0.15 ms | 5.88 ms | 2.74 ms | 0.059 ms |
| 24 s | 9.48 ms | 0.17 ms | 6.23 ms | 0.73 ms | 0.059 ms |
| 26 s | 9.57 ms | 0.18 ms | 6.10 ms | 0.77 ms | 0.059 ms |

The late-orbit views leave only about 0.7–0.8 ms for extra USB/host delays
before the next 16.67 ms presentation boundary. Missing that boundary costs
another refresh period. This is consistent with the user's 35–43 updates/s
intervals, but identifying the precise USB/scheduling contribution requires a
live run. The simulated 0.059 ms ACK transmission is **not** the host's whole
ACK wait: that wait also includes transmission still queued by the host,
validation, VBlank, USB buffering and scheduling.

Run the repeatable simulation profile with Verilator:

```sh
make profile-pipeline
```

Results are `build/profiling/orbit-rtl.log` and `build/profiling/fpga.csv`.
The target uses the current default scale. To reproduce the historical .65
samples, generate commands with `tools/profile_pipeline.py generate --scale .65 --no-eye-lighting`
and run the harness command printed by `make -n profile-pipeline`.
Custom windows can be generated with `tools/profile_pipeline.py generate`;
`tools/profile_pipeline.py summarize LOG --csv OUTPUT` extracts sample rows.

## Live measurements and pacing

At 60 FPS or higher, `--pacing auto` uses the streamed ACK as the pacing event:
the FPGA issues it after a VBlank commit. It avoids adding another host timer,
including a `sleep(0)` yield, before starting the next transfer. Lower requested
rates and legacy transport retain host pacing. `--pacing host` selects the
previous per-iteration timer for comparison.

```sh
python3 tools/slug_demo.py --port /dev/ttyUSB1 --duration 30 --profile-csv build/slug-auto.csv
python3 tools/slug_demo.py --port /dev/ttyUSB1 --duration 30 --profile-csv build/slug-host.csv --pacing host
```

The CSV enables periodic profiling and records every update, including:

- Geometry, packing, patch encoding, worker CPU and exposed preparation wait.
- Submission wall time and serial-owner thread CPU time, packet encoding time,
  read-call count, write/ACK waits, bytes and retries.
- Requested and actual host sleep, sleep overshoot and loop wall/CPU time.
- Wall-clock animation time (`seconds`), the prepared scene's animation time
  (`scene_seconds`), generation, primitive count and admitted scanline cost.

Use `scene_seconds` when comparing a pipelined frame with an orbit timing
sample. Submission CPU time measures active work; a long submission wall time
with little submission CPU means the serial owner is mostly waiting. Live
ACK waiting remains combined; the FPGA stage split is available in simulation.
A native preparation helper can be reconsidered if exposed worker waits become
significant after these changes.

## Palette-lit sphere eyes

The eye sprite now encodes 24 approximate hemisphere normals with ordered
dithering. The host transforms the world light into the billboard camera basis
and updates 24 exclusive RGB565 colours, including a small specular term.
The normal map and original alpha outline are static. The rest of the atlas is
remapped losslessly into 230 palette entries, leaving indices 230–253 exclusively
for eye lighting. Opaque eye shades stay nonzero because RGB565 zero is the
hardware colour key. No primitives, FPGA arithmetic or block RAM were added.

Updates occur after the corresponding scene ACK, normally during blanking. The
existing palette is shared and writes take effect immediately; it is not double
buffered. The default 30 Hz schedule uses animation-time buckets and skips
unchanged colour blocks. Each update carries 48 colour bytes, a 63-byte complete
request and an 11-byte ACK. A 30-second/1,800-frame offline orbit produced 896
updates and averaged 2,373 request bytes per frame including these updates.
USB/ACK latency must still be measured on the board.

`submit_ms`, byte counts and ACK waiting include eye updates. CSV also records
`frame_submit_ms` before the palette command, plus `eye_updates`,
`eye_palette_ms`, `eye_palette_cpu_ms` and `eye_palette_tx_bytes`.
`--no-eye-lighting` restores the original sprite for comparison;
`--eye-light-hz 15` reduces update frequency and `0` freezes the initial light.

`make eyes` checks three independent pixel references and a sequence of 60 Hz
geometry updates with 30 Hz palette changes. The RTL profile's
`frame_interval_ms` measures commit-to-commit time, including intervening palette
commands; `total_ms` describes only the individual frame command. The profile
summarizer uses commit intervals to avoid reporting a fictitious rate above
60 FPS when palette commands shorten the following frame command's VBlank wait.

## Bounded scanline overload

Firmware with feature bit 8 accepts valid scenes even when their full-work
estimate exceeds one scanline. Scanout stops issuing fragments at clock 1,960,
drains previously issued shader/depth writes, and completes before the 1,980
clock guard inside the 2,000-clock line period. The validator still measures
the complete workload; PRESENT/FRAME_STREAM estimates may therefore exceed
2,000. Those estimates are not the measured scanout time.

GET_STATUS exposes sticky `scanline_clipped` separately from `deadline_error`.
Clipping drops remaining work in submission order and leaves already cleared
background or earlier primitives intact. No automatic LOD change is needed.
`make cutoff` exercises fill-bound and preparation-bound overload, recovery,
and the relative clock phases. Older firmware retains budget rejection.

The placed cutoff build uses 6,877/8,640 logic cells, 5,761/6,693 registers,
26/26 BSRAM blocks and 7.75/10 DSP units. Gowin's setup, hold, recovery, removal
and pulse-width checks pass. The fill-bound and preparation-bound RTL tests
finish no later than 1,974 clocks, including shader drain. These are simulation
and placed-build results; display acceptance still requires programming the board.

## Black vertex fog

`--fog` combines host-calculated visibility with the existing lighting values.
Defaults are `--fog-near 24 --fog-far 64`. Fog changes neither descriptor size
nor the number of primitives, and it needs no new bitstream or extra commands.
The sampled large-floor poses have identical conservative raster workload
estimates with fog enabled and disabled. The nominal-UART RTL run compares
four fogged slug views plus a mixed-material reference, covering 5,760 lines
with a maximum of 1,813 clocks and no deadline faults.

The 1,800-frame default-floor offline orbit averaged 2,382.14 request bytes
with fog versus 2,373.30 without fog, including 30 Hz eye-palette updates.
The lossless patch contains different lighting values, explaining the extra
8.84 bytes/frame (about 0.03 ms of UART wire time). Preparation plus patch
averaged 5.14 ms with fog and 4.92 ms without in these runs; these are host
measurements, not board update-rate measurements.
