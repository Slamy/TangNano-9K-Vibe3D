# Slug update-rate profiling

The host and UART/FPGA simulation were profiled at 640×480, body LOD 44,
Gouraud shading, the former scale .65 and 3 Mbaud. The demo now defaults to
scale .60 for scanline headroom; the measurements below describe the earlier
.65 profile. There was no USB serial device available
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
python3 tools/benchmark_stream.py --frames 1800 --scale .65 --csv build/slug-cpu.csv
python3 -m cProfile -o build/slug.prof tools/benchmark_stream.py --frames 1800 --scale .65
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
samples, generate commands with `tools/profile_pipeline.py generate --scale .65`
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
