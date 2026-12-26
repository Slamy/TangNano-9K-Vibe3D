# 80 primitives without reducing image quality

The FPGA now holds **80 primitives per scene**, with full 640×480 rendering,
18-bit inverse depth, RGB565 colour, textures, lighting, vertex colours,
dithering and double-buffered scenes. Descriptors remain 96 bytes. The existing
64-primitive scenes retain their wire representation and renderer cycle counts.

```sh
make gowin
make program
python3 tools/terrain_demo.py --port /dev/ttyUSB1 --columns 10 --vertex-colors --profile
```

`--columns 10` gives an 80-triangle surface with 55 shared vertices. The default
eight-column surface still has 64 triangles. Both use the same camera envelope,
12-second wave animation and sweeping light. The slug's optional higher-detail
appendages can also use the increased capacity; its defaults are unchanged.

## What changed

The GW1NR-9C has true dual-port BSRAM, so the depth scanline now uses one
1024×18 DPX9B block. During clear, both ports write distinct full words: an
even pixel and its odd neighbour. During rendering, port A writes completed
fragments while port B reads depth. There are no partial-word writes.

The colour scanlines retain the proven even/odd split: four ordinary blocks
across two scanlines. The RGB/gain delay only addresses sixteen entries; a
16×32 distributed RAM replaces its former 512×32 block. Together with the
one-block depth store, this frees two blocks for descriptors. Each scene uses
four 512×32 descriptor banks, holding 80 aligned 96-byte records.

Paired clearing remains two pixels/clock; depth reads still take one clock;
colour readout retains its two pixel-register stages. Descriptor reads still
take two clocks, and shader throughput/drain and scanline deadlines are unchanged.
The UART parser samples each byte and its delimiter classification together,
adding one 63 MHz clock of ingress latency while shortening the FIFO control
path. Stream layout flags are also registered after header counts settle.
These changes leave baud rate, frame scheduling and rasterization unchanged.

Bin masks still fit in their existing block. Each physical bank starts at a
512-word boundary, so bank selection is concatenation rather than addition.
The renderer registers the band base when accepting a line; only the group
offset is added during traversal. A nibble-based modulo-five calculation
keeps bin validation out of a long constant-divider path. These changes do
not add renderer or validation cycles. All 26 BSRAM blocks are allocated.

### Rejected pixel-pair implementation

The first 80-slot build packed independently writable pixels into 36-bit words.
It passed static timing and generic SDPX9B simulation, but the
[GW1NR datasheet, §2.5.4](https://cdn.gowinsemi.com.cn/DS117E.pdf) excludes
GW1NR-9C from devices supporting byte-enable writes. That implementation was
incorrect for this board and was reported to corrupt pixels. The generic
primitive model does not enforce this device restriction. The replacement
uses only full-word writes, supported true dual-port mode, and the original
colour scanline layout. Rejected source and artifacts are preserved locally
under `build/ram-repair/rejected-pixel-pairs/` for diagnosis.

## Protocol and compatibility

HELLO reports capacity 80. `Client.primitive_limit` exposes the reported value;
the client still accepts 64-slot firmware and rejects oversized scenes before
uploading. Feature bit 12 (`FEATURE_PRIMITIVES_80=4096`) identifies the new
capacity. Existing Gouraud, vertex-colour and dither feature bits retain their
meanings.
Update the host client alongside the bitstream: older clients that hard-code
HELLO capacity 64 reject a capacity-80 response. The updated client supports
both firmware capacities; existing small-scene packet encodings are unchanged.

Scenes of at most 64 primitives retain four 16-bit mask words per eight-line
band, or 480 bytes per scene. Scenes of 65–80 use five words, or 600 bytes.
Only large scenes traverse the fifth mask group. Crossing the 64-slot boundary
forces a keyframe; the decoder rejects deltas against an incompatible mask
layout. Other scene changes continue using normal lossless descriptor/bin deltas.

`WRITE_BINS` retains its existing u8 offset, u8 count and u16 data format.
Three packets starting at words 0, 127 and 254 cover all 300 large-scene words;
the final count is 46. Offsets above 255 are unnecessary. The FPGA keeps a
9-bit internal offset so a packet can continue through word 299. Bin references
are checked against the actual staged count, including partially used groups.

FRAME_STREAM's maximum payload grows from 8,192 to 10,240 bytes for worst-case
80-descriptor keyframes. Its existing 256-byte streaming FIFO is unchanged;
the larger limit needs only wider range constants in the packet counters.
Header layout, packet framing, 96-byte records, acknowledgements, retry semantics
and immutable active-scene baselines remain unchanged. Source indices 0–79 are
valid; 0x80 still selects a zero descriptor.

## Resources and timing

| Resource | 64 primitives | 80 primitives |
|---|---:|---:|
| Logic | 5,897 | 6,016 |
| Registers | 4,460 | 4,513 |
| BSRAM | 26/26 | 26/26 |
| DSP | 5.75/10 | 5.75/10 |

The placed build passes setup, hold, recovery, removal and pulse-width checks
at the unchanged 63 MHz render clock. Minimum setup slack is +1.070 ns;
estimated render Fmax is 67.553 MHz. The full atlas remains 128×160 with 256
palette entries. Texture quality, depth precision and resolution were not reduced.

An offline 720-frame RGB terrain loop with all 80 triangles averages 4,135
request bytes, with a 4,381-byte steady maximum. At 3 Mbaud this is 13.78 ms
average / 14.60 ms maximum wire time. Host preparation and patch encoding averaged
5.05 ms on the development machine, overlapped with submission by the worker.
The initial keyframe is 7,900 bytes. USB and live board scheduling are excluded.

More descriptor slots do not increase the 2,000-clock scanline budget. Large or
overlapping scenes can still reach the existing cutoff, and extra geometry adds
UART traffic. The 80-triangle terrain demonstrates useful capacity with modest
overdraw; its default display size does not need to be reduced.

## Verification

```sh
make host startup stream-unit dither-unit depth-ram
make capacity
make native-capacity
```

`depth-ram` compares behavioral and actual Gowin DPX9B models across 4,096
one-clock reads, all 1,024 pixel addresses, full 18-bit data, paired clears,
concurrent adjacent-pixel reads/writes, and disabled-read holds. Capacity tests cover complete-loop geometry,
64/65/79/80 transitions, reordered source index 79, invalid count/index/bin
references, rejection/recovery, legacy uploads, and a valid-CRC stream larger
than the old 8,192-byte limit. Independent pixel references are generated from
vertices, not decoded prepared gradients. Native-depth integration checks
the same UART/video path with the DPX9B vendor model enabled.

The previous working 64-slot bitstream remains under
`build/primitive80/baseline/`. The corrected isolated build and regression logs
are under `build/ram-repair/`; board programming remains a separate step.

The corrected build in `build/ram-repair/trial3/` passes setup, hold, recovery,
removal and pulse width with +1.070 ns minimum setup slack. Its bitstream and
reports are installed under `impl/`; sources and constraints match the saved
source manifest. Board verification of the corruption fix is still required.

The final regression covers 63,360 bounded lines and 33 independent reference
captures across phases 0 and 14 with behavioral depth RAM and phase 7 with the
vendor DPX9B model. All 36 steady timing samples sustain 60 updates/s in
simulation. The 80-slot peak remains 1,433 clocks, with identical preparation,
fetch and pixel overlap counts. The native-depth 64-triangle regression checks
another 17,760 lines and seven reference captures, retaining the exact
1,346-clock peak and overlap counts. Native-depth overload checks cover 5,280
lines with a 1,974-clock completion peak and clean adjacent lines. RAM, shader,
dither, startup, stream decoder, HDMI encoder, host and lint checks also pass.
