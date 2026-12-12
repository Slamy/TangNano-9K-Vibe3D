# Vibe3D — Tang Nano 9K scanline renderer

Standalone SystemVerilog for the **GW1NR-LV9QN88PC6/I5 (GW1NR-9C)**. The FPGA transforms and draws an automatically rotating textured cube in **720×480p59.94 widescreen (16:9, CTA VIC 3)** through the board's HDMI connector. An HDMI AVI InfoFrame identifies the widescreen aspect ratio; no audio or HDCP is emitted.

There is **no framebuffer**, external memory controller, CPU, or host-rendered geometry. The only pixel storage is two RGB565 color scanlines and one inverse-depth scanline. Texture, reciprocal and sine tables are initialized on-chip ROMs.

## Build and run

Run all commands from this directory. Simulation requires a C++ compiler, Verilator, Icarus Verilog, Python 3 and the packages in `requirements.txt`. The serializer test and board lint use the installed Gowin primitive libraries.

```sh
python3 -m pip install -r requirements.txt
make test                         # complete 512-frame animation and numerical checks
make test FRAMES=8                # quicker simulation; checks available captured poses
make synth                       # supplementary Yosys resource synthesis
make gowin                       # Gowin synthesis, place-and-route and bitstream
make program                     # load impl/pnr/vibe3d.fs into FPGA SRAM
```

`GOWIN_HOME` defaults to `/opt/GOWIN/IDE`; override it with `make gowin GOWIN_HOME=/path/to/IDE`. `JOBS` controls simulator compilation parallelism. `make assets` regenerates the checked-in ROM initialization files deterministically.

The command-line wrapper forces headless Qt (`offscreen`), uses the selected Gowin installation’s Qt plugins and libraries, and preloads system FreeType on this Linux installation. This overrides desktop Qt settings inherited from your terminal, including `QT_QPA_PLATFORM=xcb`. A working Gowin license is still required. `vibe3d.gprj` is also provided for the GUI; select `top` and SystemVerilog 2017 in synthesis options. The Tcl build sets these options explicitly.

After programming, LED 0 indicates completed geometry setup, LED 1 indicates a latched render/deadline failure, and LED 2 is a heartbeat. The button on pin 4 resets the design. LEDs 3–5 remain off.

**Current hardware validation status:** RTL simulation, vendor serializer simulation, lint, Gowin synthesis and place-and-route pass. **Timing closes with zero setup and zero hold violations** at **63 MHz rendering, 27 MHz pixels and 135 MHz TMDS serialization**. Worst setup slack is **+2.370 ns**, worst hold slack **+0.539 ns**; recovery, removal and pulse-width checks are also positive. The placed design uses **5,436 / 8,640 logic resources** and **13 / 26 block RAMs**. The bitstream is `impl/pnr/vibe3d.fs`. The 720×480 widescreen mode was verified on a real display by the user. This build slows rotation to half speed.

## Data flow

The 480p widescreen format uses **32:27 pixel aspect ratio**, so its 720×480 stored samples display as 16:9. The projection uses a horizontal focal length of 337.5 samples and a vertical focal length of 400 samples, keeping cube faces square on the display. Simply stretching the old square-pixel projection would distort the cube.

| Timing | Active | Front porch | Sync | Back porch | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Horizontal samples | 720 | 16 | 62 | 60 | 858 |
| Vertical lines | 480 | 9 | 6 | 30 | 525 |

Both sync polarities are negative. The pixel clock is 27 MHz; refresh is 27,000,000 / (858×525) = 59.94006 Hz. Vertical sync transitions align with horizontal sync. These are standard CTA VIC 3 timings, shared with the 4:3 VIC 2 mode; the AVI packet distinguishes the 16:9 interpretation.

```text
frame setup → triangle edge/attribute tables → scanline span generator
                                                ↓
                                      perspective texture + depth
                                                ↓
                            alternating RGB565 line RAMs → TMDS
```

- `geometry` rotates eight vertices around X and Y, translates the cube to camera-space z=5, projects with horizontal/vertical focal lengths of 337.5/400 samples, culls backfaces, and computes twelve triangle descriptors. Frame setup is serialized during vertical blanking. Its shared 18×18 multiplier has registered operands and products; coordinate differences, edge subtraction, top-left bias, and bounds comparisons have separate registers. Its 512-entry sine ROM has one synchronous read port. Nine-bit angles advance every video frame, preserving 59.94 fps motion at half the original rotation speed.
- Triangle descriptors occupy one 512×32-bit block RAM, with seventeen words in each triangle's 32-word slot. The words contain Y bounds, screen origin, three attribute origins, three edge coefficient pairs, and six gradients. Only validity flags remain as per-triangle registers. This avoids replicating asynchronous multiport tables into distributed RAM and LUT multiplexers.
- `renderer` streams each seventeen-word triangle descriptor at one word per clock through synchronous RAM and an output register. Valid bits and word-index tags travel with the data; an early Y-bounds rejection safely discards the remaining burst. The renderer clears color and depth two pixels per clock, clips each triangle against the requested scanline using its three edge inequalities, and emits only covered horizontal spans. Its shared origin-evaluation multiplier is 32×16 bits, with registered operands and 48-bit products. Edge sums, division-result capture, signed rounding, clipping comparisons, and bound updates occupy separate stages. Pixel-center samples and top-left edge inclusion avoid overlap and seams.
- `fragments` consumes interpolated inverse depth `q=1/z`, `uq=u/z`, and `vq=v/z`. Its ten registered stages perform input clamping/coarse normalization, leading-zero encoding, fine normalization, reciprocal ROM read, two multiplications, DSP output capture, coarse shifting, fine shifting, address clamping, and texture ROM read. Throughput remains **one fragment per clock**. Nearest-neighbor texture coordinates clamp to 0–63. The diagnostic texture includes a checker/grid, asymmetric corner markers and per-face channel variations.
- The 18-bit depth line starts at zero; a fragment replaces the existing value only when its `q` is larger. Each triangle drains the ten-stage fragment pipeline for twelve clocks before the next triangle starts. This explicitly prevents a later triangle from reading depth before an earlier triangle's pending write; there is no speculative depth forwarding.
- Setup and scanline controllers use explicit one-hot state bits. Simulation checks that each controller has exactly one active state. A separate local-enable experiment reduced failing endpoint count but worsened placed Fmax, so the faster measured configuration is retained.
- `video_core` renders line y+1 while displaying line y. Line zero is prepared on the final vertical-blank line. Each logical color scanline and the depth scanline are split into even/odd 360-sample RAM banks. A paired clear writes both parities; normal fragments update only their addressed sample. Scanout delays sample parity and coordinates alongside the synchronous RAM reads and video controls. Toggle handshakes transfer requests and completed-line tags; tags carry line number and frame generation. A bank is consumed only when its tag matches the displayed line. A missing line displays black and latches an error.
- `hdmi_tx` inserts video preambles/guard bands and sends one AVI InfoFrame in vertical blank on line 480. The packet declares RGB, full range, underscan, 16:9 picture/active aspect, VIC 3, and no sample repetition. Its checksum and BCH parity are compile-time constants; TERC4 coding carries the header and four subpackets in a 32-clock data island. RGB still uses the existing TMDS encoders. This small packet sender needs no additional frame storage.
- `top` uses both PLLs: **135 MHz** for serialization, divided by five to **27 MHz** for pixel timing/encoding, and an independent **63 MHz** renderer PLL. `OSER10` emits ten bits per sample using both edges: **270 Mbit/s per lane**. Loss of either PLL lock asynchronously asserts reset; release is synchronized independently in the render and pixel domains.

The pixel and serializer clocks share a PLL; the renderer has a separate PLL. The SDC times all rendering, encoding, serializer inputs and line RAMs. It excludes only the first stage of each intentional toggle synchronizer. Request and completion bundles are limited to **20 ns** propagation and exempted from same-edge hold checks: receivers latch requests at least two render periods (31.746 ns) after launch and completions at least two pixel periods (74.074 ns) after launch. Bundles remain unchanged until the next scanline. There are no blanket inter-clock false paths or relaxed rendering paths.

## Numeric and scheduling contract

| Quantity | Representation |
| --- | --- |
| Model / camera coordinates | signed integer scaled by 4096 |
| Sine / cosine | signed 16-bit, scaled by 16384 |
| Screen vertex coordinates | signed 16-bit, 4 fractional bits |
| Vertex inverse depth and UV products | unsigned 18-bit, 18 fractional bits |
| Attribute accumulators and per-pixel gradients | signed 32-bit, 30 fractional bits |
| Normalized reciprocal | 1024×18-bit midpoint ROM, 17 fractional bits |
| Line color / depth | 720×16-bit RGB565 / 720×18-bit inverse depth |

Frame setup stores gradients with twelve guard bits beyond vertex attributes. Attribute origin evaluation uses wide intermediate products before shifting into the accumulators. Frame setup's divider processes 53 numerator bits; the scanline divider processes 32. Both use 32-bit divisor/remainder datapaths, with input normalization and output sign correction separated from the restoring loop. Each iteration derives its quotient bit from a single subtraction's borrow, avoiding a comparator followed by a subtractor. The module keeps 64-bit signed ports; `NUMERATOR_WIDTH` and `DIVISOR_WIDTH` default to 64 for standalone use. Inputs must fit the configured widths. The loop takes one clock per numerator bit, plus normalization and sign-correction clocks.

Triangle area must be positive for the selected winding. Triangles smaller than 16 square subpixel units, or with gradients outside the signed accumulator range, are discarded. The bounded demo keeps all vertices inside the viewport and ahead of the camera for every rotation; arbitrary near-plane clipping, off-screen geometry and arbitrary scene workloads are not implemented. UVs are attached per face even though positions are shared.

Each line lasts 858 pixel clocks, or **2,002 renderer clocks** at 63 MHz. The implementation and tests require completion in fewer than **1,800 clocks**, reserving at least 202 clocks for request/completion synchronization and scanout handoff. Background and depth clearing run together for **360 clocks**. The renderer write interface asserts `write_pair` during clearing, with an even `write_x` identifying both adjacent samples; ordinary fragment writes have `write_pair=0`. Frame transforms are frozen during active video; animation advances once per frame with a 512-frame period (about 8.54 seconds); rotation runs at half the original speed with a distinct pose every video frame.

## Verification

`make test` checks:

- Signed division with extreme values, all sign combinations and 456 randomized operand pairs, including the 32-, 53- and 64-bit numerator configurations. Inputs change immediately after acceptance to check the input pipeline's isolation.
- Near/far/equal depth ordering in both parity banks, paired depth clear, one-fragment-per-clock throughput, and perspective normalization across powers of two from 4 through 131,072.
- All 256 TMDS input values over repeated streams, all control symbols, decoding and running disparity.
- Gowin's actual `OSER10` simulation model: least-significant-bit-first serialization, forwarded-clock framing, complementary output pins and channel alignment.
- A receiver-style HDMI test decodes 960 active RGB lines and three AVI packets, checks preamble/guard lengths, sync carriage, independent BCH syndromes, InfoFrame checksum, VIC 3, 16:9 aspect and full RGB range.
- All 480 scanlines of all 512 animation frames for bounds and deadlines; frame setup deadlines and the absence of repeated consecutive images are checked too.
- Nine captured poses against a separately implemented edge-function software rasterizer, with exact RGB565 sample agreement. Continuous UV error includes attribute, gradient and reciprocal quantization and must remain below 0.25 texel against exact barycentrics of the quantized vertices. An independent floating-point geometry path checks silhouettes within one sample. The front-facing cube is checked for square physical proportions after 32:27 aspect correction.
- Complete video timing, coordinate/RGB/sync alignment and exact first-frame scanout at the real 63 MHz / 27 MHz clock ratio across fourteen relative clock phases; each phase also tests forced renderer starvation and reset recovery into active video.
- An end-to-end video run through all 512 animation frames, including the busiest scanlines, with exact scanout comparisons for frontal and oblique frames. Quick runs with `FRAMES<38` omit this longer test.

The tested implementation's maximum line cost is **1,734 clocks**, leaving **268 clocks (4.25 µs)** before the physical line deadline. Maximum setup cost is **4,343 clocks**, compared with approximately **88,000** available before the line-zero request. The captured poses' maximum measured continuous UV error is **0.03171 texel**.

Generated raw images are `build/frame_<pose>.png` (720×480), with matching little-endian RGB565 captures. **`build/frame_<pose>.display.png` is the 16:9 display preview**, rescaled to 1280×720 to show the intended physical proportions. Logs are under `build/`. Lint suppresses width diagnostics because fixed-point narrowing and signed widening are deliberate; numerical tests exercise their effect. Other default Verilator warnings fail the lint target.

After placement and routing the design uses **5,436 / 8,640 logic resources**, including 4,080 LUTs, 1,038 ALUs and 53 RAM16s, with 3,159 registers and **13 / 26 block RAMs**. Both PLLs are used. The renderer's reported Fmax is **74.056 MHz** against its **63 MHz** constraint; the pixel domain reports **40.801 MHz** against **27 MHz**. Gowin's reports under `impl/` are the authority for actual utilization and speed.

## Board acceptance still required

The 720×480 widescreen version works on the user’s real display. This slower-rotation build still needs a display test. After rebuilding, inspect `impl/pnr/vibe3d.tr` for the 63 MHz renderer, 27 MHz pixel clock and 135 MHz serializer clock, including cross-clock and reset-release checks. Program a connected Tang Nano 9K and verify stable monitor sync, texture perspective, shared-edge continuity, rotation without tearing, and an unlit error LED over multiple animation periods. Exercise the reset button and power cycle as well.

Pin assignments follow the [Sipeed HDMI example](https://github.com/sipeed/TangNano-9K-example/blob/main/hdmi/src/hdmi.cst) and [Apicula board constraints](https://github.com/YosysHQ/apicula/blob/main/examples/tangnano9k.cst). The design targets the board's GW1NR-9C device revision.

The AVI transport follows [HDMI 1.3, sections 5.2–5.4](https://fpga.mit.edu/6205/_static/F24/default_files/CEC_HDMI_Specification.pdf); [CTA timing/aspect reference](https://en.wikipedia.org/wiki/Extended_Display_Identification_Data).
