# Vibe3D — serial-controlled Tang Nano 9K renderer

SystemVerilog for the **GW1NR-LV9QN88PC6/I5 (GW1NR-9C)**. A host sends projected textured triangles over the board's USB-UART. The FPGA performs triangle setup, vertical binning, perspective-correct texturing and depth testing, then emits **720×480p59.94 widescreen HDMI (CTA VIC 3)**.

There is **no framebuffer** or external-memory controller. Pixel storage consists of two RGB565 color scanlines and one inverse-depth scanline. There are **64 triangles per scene and three persistent 64×64 RGB565 texture slots**. Textures are not double-buffered; uploads to an in-use slot may tear. Scene changes are staged and applied during vertical blank.

The standalone FPGA cube has been removed. Reset produces a black screen until the host presents a scene. The Python demo uploads textures once and handles cube transforms, clipping and projection on the PC.

## Build and run

```sh
python3 -m pip install -r requirements.txt
make test
make gowin
make program
python3 tools/serial_demo.py --port /dev/ttyUSB1
```

Use your board's actual serial-device path. List available ports with `python3 -m serial.tools.list_ports -v`; omit `--port` for automatic selection when exactly one matching device is present. The port must be available to your user and not open in another application.

The default UART setting is **1,000,000 baud, 8N1**, without hardware flow control. The `UART_BAUD` top-level parameter can be changed when rebuilding; the client's `--baud` must match. FPGA RX is pin 18 and TX is pin 17, connected to the onboard BL702 USB bridge. No external serial wiring is required.

```sh
python3 tools/serial_demo.py --port /dev/ttyUSB1 --duration 20
python3 tools/serial_demo.py --port /dev/ttyUSB1 --texture first.png --texture second.png --texture third.png
```

Images are converted to 64×64 RGB565. The demo prints actual scene updates per second and rendering cost. Animation uses elapsed time. **HDMI refresh remains 59.94 Hz; scene update rate depends on serial bandwidth, triangle count, validation and USB latency.** At 8N1, 1 Mbaud carries at most 100,000 bytes/s before protocol overhead; 64 triangles require 3,200 payload bytes. The most recently accepted scene is redrawn between updates.

`make gowin` uses Gowin EDA at `/opt/GOWIN/IDE` and a working license. Override the installation with `GOWIN_HOME=/path/to/IDE`. The wrapper forces Qt's `offscreen` mode, selects Gowin's Qt plugins/libraries and preloads system FreeType on this Linux installation. You can also open `vibe3d.gprj` in Gowin EDA. The generated bitstream is `impl/pnr/vibe3d.fs`; `make program` loads it into SRAM with openFPGALoader. Programming is separate from building.

LED 0 indicates renderer readiness, LED 1 is a latched render/deadline fault, and LED 2 is a heartbeat. The button on pin 4 resets the design and clears serial/scene state. Texture RAM contents survive a button reset; power-up/programming initializes diagnostic textures.

The current placed build uses **7,432 / 8,640 logic resources**, **26 / 26 block RAMs** and **6 / 10 DSP resources**. Timing passes at 63 MHz rendering, 27 MHz pixels and 135 MHz serialization, with zero setup/hold violations; minimum setup/hold slack is **+1.393 / +0.446 ns**. Recovery, removal and pulse-width checks also pass. The measured render-domain Fmax is 69.059 MHz. These are implementation results; board acceptance of this serial-driven version remains to be done.

## Python API

```python
import sys
sys.path.insert(0, 'tools')
from vibe3d import Client, Triangle, Vertex, image_texture

with Client('/dev/ttyUSB1') as fpga:
    fpga.upload_texture(0, image_texture('texture.png'))
    result = fpga.present([
        Triangle((Vertex(100, 100, 0.2, 0, 0),
                  Vertex(300, 100, 0.1, 1, 0),
                  Vertex(100, 300, 0.2, 0, 1)), texture=0)
    ])
    print(result, fpga.status())
    # fpga.clear() presents an empty scene.
```

`Vertex` contains screen X/Y in stored pixel samples, positive inverse camera depth, and normalized U/V. The client applies one common inverse-depth scale to the entire scene, quantizes coordinates, normalizes winding and packs vertices. It checks the resulting Q30 gradients too: nearly edge-on triangles can overflow even with valid vertices. When needed, the client reduces the common q/uq/vq scale and requantizes the whole scene, preserving perspective and relative depth. Scenes that cannot fit both depth and gradient precision fail on the host before submission. Low-level callers must clip to the viewport themselves. The cube demo includes near-plane and viewport polygon clipping; screen clipping interpolates q/uq/vq to preserve perspective.

The output has **32:27 pixel aspect ratio**. The demo uses horizontal/vertical focal lengths of 337.5/400 samples so the cube has the intended physical proportions on a 16:9 screen.

A failed draw command poisons the staged scene: restart with `BEGIN_SCENE` or abandon it with `ABORT_SCENE`. Budget rejection preserves the usable staged scene and the displayed scene. `DeviceError.status == 6` includes the maximum predicted cost and busiest line.

## Scene scheduling and hardware

A frame has 858×525 sample periods at 27 MHz. Horizontal timing is 720 active, 16 front porch, 62 sync and 60 back porch; vertical timing is 480 active, 9 front porch, 6 sync and 30 back porch. Both sync polarities are negative. The HDMI transmitter sends video preambles/guards and an AVI InfoFrame specifying VIC 3, 16:9 and full-range RGB. There is no audio or HDCP.

Rendering runs at 63 MHz. A scanline allows **2,002 render clocks**, and admission requires a predicted cost **below 1,800 clocks**, leaving time for synchronized request/completion handoff. Clearing color and depth takes 360 clocks through even/odd RAM banking. The renderer interpolates q, uq and vq, uses the reciprocal ROM for perspective correction, clamps texture coordinates, and depth-tests before writing RGB565. Equal depth preserves the earlier submitted primitive.

Viewport validation bounds edge coefficients and clipping numerators. The scanline divider therefore uses a 29-bit numerator and 17-bit divisor; triangle-gradient setup uses 53/28 bits. Descriptor reads include a registered bank-multiplexer stage and three-cycle valid/tag tracking, including explicit flushes after early rejection.

Each scene contains compact eighteen-word descriptors. Sixty eight-line bands each hold a 64-bit candidate mask. The renderer traverses candidate bits in submission order, rejects exact Y-bound misses, clips spans using top-left edge rules and renders covered samples at one fragment per clock.

`PRESENT` runs an independent validator against the inactive scene while the active renderer keeps displaying. It uses the same scanline state machine and edge arithmetic, omits the shader, and charges the full virtual span cost without iterating every pixel. The maximum measured virtual cost plus two clocks is the admission bound. It includes clearing, bin reads/traversal, descriptor reads, clipping, attribute-origin scheduling and pipeline drains. **64 triangles is storage capacity, not a promise that 64 overlapping triangles fit a scanline.**

Accepted scenes switch banks, bins and background during vertical blank, before line-zero rendering. A rejected scene leaves the active scene unchanged. Unexpected runtime deadline failure remains latched on LED 1 and in status.

| Block RAM allocation | Blocks |
| --- | ---: |
| Two parity-banked color scanlines | 4 |
| One parity-banked depth scanline | 2 |
| Reciprocal table | 1 |
| Three persistent textures | 12 |
| Two descriptor banks | 6 |
| Both scenes' bin masks | 1 |
| **Total** | **26 / 26** |

Explicit 512-word descriptor banks avoid rounding the compact storage to a larger power of two. Packet payload storage uses distributed RAM. Texture RAM has separate read/write ports, so uploads do not stall rasterization. The two PLLs generate 135 MHz serialization / 27 MHz pixels and an independent 63 MHz render clock. Existing toggle synchronizers and stable-payload constraints handle the pixel/render crossing; UART RX has a two-flop synchronizer. No blanket inter-clock timing exceptions are used.

## Wire protocol, version 1

Each packet is `COBS(raw) + 0x00`. Raw bytes are:

| Field | Bytes |
| --- | ---: |
| Version = 1 | 1 |
| Opcode | 1 |
| Sequence ID | 2 |
| Payload length, maximum 256 | 2 |
| Payload | 0–256 |
| CRC-16/CCITT-FALSE of header and payload | 2 |

Multibyte fields, including CRC, are little-endian. CRC uses polynomial 0x1021 and initial value 0xffff, without reflection or final XOR. Invalid COBS, version, length or CRC causes packet discard. An incomplete packet times out after 100 ms. A zero delimiter resynchronizes the parser. The host uses stop-and-wait with a default two-second timeout and three attempts. The FPGA replays the cached response for a repeated last sequence/opcode/length/CRC fingerprint, preventing duplicate draw insertion.

Response opcode is request opcode OR 0x80; sequence matches the request. The first payload byte is status. Send no new command before its response. Texture chunks and draw batches are applied only after complete packet validation. A valid draw batch can fail during triangle setup; that poisons the staged scene rather than permitting partial presentation.

| Opcode | Command | Request payload |
| --- | --- | --- |
| 0x01 | HELLO | Empty |
| 0x02 | GET_STATUS | Empty |
| 0x10 | BEGIN_SCENE | RGB565 background, u16 |
| 0x11 | DRAW_TRIANGLES | 1–5 triangle records, 50 bytes each |
| 0x12 | PRESENT | Empty; response waits for validation and frame-boundary switch |
| 0x13 | ABORT_SCENE | Empty |
| 0x20 | WRITE_TEXTURE | Slot u8, texel offset u16, count u8, then count RGB565 u16 values |

A triangle record is texture ID u8 (0–2), reserved zero u8, then three vertices. Each vertex is X i16, Y i16, q u32, uq u32, vq u32. X/Y have four fractional bits and must be in [0,11520] / [0,7680]. Attribute fields must contain at most 18 bits: q is [4,262143], uq and vq are [0,q]. Positive signed screen area is the front winding; area below sixteen square subpixel units is discarded as degenerate. The client normalizes winding. Setup rejects gradients outside signed Q30 range. Each submitted record consumes a slot, including degenerates.

Textures are row-major 64×64, top-left origin, U increasing right and V increasing down. Each write carries 1–126 texels and stays within one slot. Texture writes may target an active slot and persist across scene changes. The FPGA does not retain extra texture copies.

All responses below include status as byte zero:

- **HELLO**, 16 bytes: status u8, version u8, capacity u8, texture slots u8, width u16, height u16, baud u32, line limit u16, physical line clocks u16.
- **GET_STATUS**, 14 bytes: status u8, active generation u16, flags u8, staged triangle count u8, active predicted maximum u16, busiest validation line u16, measured rendering maximum u16, deadline fault u8, protocol error count u16. Flag bits 0/1/2 mean active scene / building scene / poisoned scene.
- **Successful PRESENT**, 7 bytes: status u8, active generation u16, predicted maximum u16, busiest line u16.
- **Rejected PRESENT**, 5 bytes: status 6 u8, predicted maximum u16, busiest line u16.
- Other responses contain only the status byte.

Status values: 0 success, 1 unknown command, 2 invalid payload, 3 no usable staged scene, 4 triangle capacity exceeded, 5 invalid vertex/arithmetic overflow, 6 scanline budget exceeded. Invalid texture commands have no write side effects. `BEGIN_SCENE` resets staged state; `ABORT_SCENE` does not affect the active scene.

## Verification

`make test` runs divider, depth/texture pipeline and TMDS unit tests; Gowin's OSER10 model; a receiver-style HDMI packet/pixel decoder; Python protocol/client tests; and UART-to-video integration through actual serialized bits. The UART integration covers all three texture uploads, retries, corrupted/truncated packets, scene commits, 64 descriptors across all RAM banks, over-budget rejection, invalid attributes, depth ordering, randomized triangles, viewport boundaries and extreme depth range. Rendered frames are compared pixel-for-pixel against an independent edge-function software rasterizer. Accepted rendering cost is checked against the validator's bound. Short scene runs sweep all fourteen relative pixel/render clock phases and UART bit periods of 62–64 clocks around the nominal 63. Scene switches must occur in raster vertical blank, and the first complete frame after each switch is checked. Forced renderer starvation and reset recovery are tested too.

Logs and generated references are under `build/`. `make host` runs Python tests alone, including 51,200 cube poses with subframe angular steps; `make precision` reproduces an overflowing raw triangle and verifies four corrected poses against RTL and software rasterization; `make serial` runs the UART integration and phase sweep. `make lint` uses Gowin primitive declarations. `make synth` supplies supplementary Yosys synthesis; Gowin's placed reports in `impl/pnr/` determine actual resource usage and timing. Gowin uses area optimization for synthesis, timing-prioritized placement (option 2), and routing option 1. Select the same options for a GUI build, or run the supplied Tcl script. The clock constraints remain unchanged. `make gowin` checks the placed timing report and fails if setup, hold, recovery, removal or pulse-width checks fail, even if Gowin emitted a bitstream.

The previous standalone widescreen cube was verified on the user's display. This host-driven bitstream needs board acceptance: program it, run the Python cube, check perspective and stable sync, upload a texture while rendering, submit/reject a heavy scene, and exercise reset. Inspect `impl/pnr/vibe3d.tr` for setup, hold and reset-release timing before programming a rebuilt image.
