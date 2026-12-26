# Vibe3D - Serial controlled Tang Nano 9K renderer

This is a feasibility study of a framebuffer less scanline renderer on a Tang Nano 9K,
which can receive geometry to render via the USB UART interface from Python scripts

This is something I always wanted to try but didn't had the time to do so.
Now with AI tools at the finger tips, I decided to experiment and results are astonishing.

If usage of AI coding agents, turn you down, I'm sorry, I understand the hate. This is just a project I had some fun with.
See my desire to experience an implementation of this idea as a love letter to rendering in the style of the Nintendo DS.

The FPGA side is doing only the rasterization and the edge running. Geometry must be prepared on the host.

The main goal here is to have a small 3D GPU for a small video game using a microcontroller.
This is something that still needs to be added.

## Features and Limitations

* Rendering and HDMI display resultion is 640 x 480 at 60 Hz
* About 1960 clock cycles of rendering budget per scanline (at 63 MHz)
  * Excess is discarded from rendering
* Double buffered geometry
  * Update one geometry while the other is rendered
  * Switching during vertical blank
* Double buffered scanlines
  * Colors in RGB565 after shading
  * Z depth buffering and testing
  * One line is rasterized while the edges of the next line are prepared
* 3 MBaud UART transfer speed to PC
* Triangles and Orthogonal Quads (for Billboards)
* Solid color and textured
* Configurable background color
* Flat and Gouraud shading
* Perspective corrected backwards texture mapping without filtering (nearest neighbor)
  * Textures must be indexed with a 256 color palette
  * UV wrapping (limited to aligned, power-of-two regions of the atlas.)
  * Color Key Transparency (no Alpha blending)
* Multiple configurations to select, depending on use case
  * 80 primitives with 128x160 texture atlas
  * 106 primitives with 128x128 texture atlas
* Vertex colors (when no textures are in use)
* Depth based Fog (with custom fog color) using a 64 entry lut
* Hardware dithering to reduce banding
* Uses all available resources of the Tang Nano 9k, except the integrated SDRAM

Transforms, projection, clipping and much of triangle setup must happen outside of the FPGA

### TODO

* SPI interface for microcontrollers

### Prerequisties

* A [Tang Nano 9K](https://wiki.sipeed.com/hardware/en/tang/Tang-Nano-9K/Nano-9K.html)
* GOWIN EDA V1.9.12.04
* Verilator for Simulation
* openFPGALoader for loading the bitstream and flashing

## Build and run

To run the Python demos later

```sh
python3 -m pip install -r requirements.txt
```

Two compile-time configurations are available. The default `GPU_CONFIG=80` uses the 128×160 texture atlas.
The 106 variant has more primitives but only 128x128 texture atlas.

Default path of Gowin EDA at `/opt/GOWIN/IDE`.
Override the installation with `GOWIN_HOME=/path/to/IDE`.


```sh
make gowin GPU_CONFIG=80
make gowin GPU_CONFIG=106
```

To load the bitstream

```sh
make program GPU_CONFIG=80
make program GPU_CONFIG=106
```

For testbench running using Verilator

```sh
make gpu-test GPU_CONFIG=80
make gpu-test GPU_CONFIG=106
```

## Demos

Each demo accepts `--aspect 16:9` to prepares a wider, anamorphically squeezed view in the existing 640×480 signal.
True widescreen would limit the rendering budget even further.

### Cube

A simple cube with some textures

```sh
python3 tools/cube_demo.py --port /dev/ttyUSB1
```
![Cube Python simulation](docs/pics/cube.png)
![Cube Atlas](docs/pics/cube_atlas.png)

### Triangles

Displays 80 or 106 individually rotating, untextured triangles with RGB vertex-color gradients.

```sh
python3 tools/triangles_demo.py --port /dev/ttyUSB1 --profile
```

![Triangles Python simulation](docs/pics/triangles.png)

### Terrain

Renders an animated landscape with shared-vertex Gouraud lighting

```sh
python3 tools/terrain_demo.py --port /dev/ttyUSB1
```

![Terrain Python simulation](docs/pics/terrain.png)


### Shadow

Shows a moving cube and pyramid lit by an orbiting point light.

The host projects each object's convex silhouette away from the point light onto a solid floor and submits it as dark geometry. The bright diamond marks the light's position. These hard shadows move with the objects and light; they do not darken textured floors or fall on other objects.

![Shadow](docs/pics/shadow.png)

```sh
python3 tools/shadow_demo.py --port /dev/ttyUSB1 --profile
```

### Tunnel

Flying through a textured cave with Gouraud headlamp lighting and distance fog:

```sh
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --profile
```

![Tunnel](docs/pics/tunnel.png)
![Tunnel Atlas](docs/pics/tunnel_atlas.png)


### PS1 Slug (only for larger atlas)

This is an animated character showcase using a 3D model of my leopard slug character, intended for a PS1 game that I thought about making.
That never happened, but the model was still around.

```sh
python3 tools/slug_demo.py --port /dev/ttyUSB1 --fog --floor-scale 4
```

Since indexed color is used, the eyeball billboard uses a trick to shade it.
Here the atlas as it is uploaded and how it is visible

![Slug atlas](docs/pics/slug_atlas.png)
![Slug raw atlas](docs/pics/slug_atlas_eye_palette.png)

![Slug](docs/pics/slug.png)


For a fake wireframe rendering. Notice that the rendering budget is exhausted when the slug is horizontal. Parts of the floor will be missing.

```sh
python3 tools/slug_demo.py --port /dev/ttyUSB2 --wireframe --floor-scale 4
```

![Slug wireframe](docs/pics/slug_wire.png)


## Resource utilization

For the 80 primitive config

```
  --------------------------------------------------------------------------------
  Resources                   | Usage                               | Utilization
  --------------------------------------------------------------------------------
  Logic                       | 6015/8640                           |  70%
    --LUT,ALU,ROM16           | 5541(4207 LUT, 1334 ALU, 0 ROM16)   | -
    --SSRAM(RAM16)            | 79                                  | -
  Register                    | 4613/6693                           |  69%
    --Logic Register as Latch | 0/6480                              |  0%
    --Logic Register as FF    | 4611/6480                           |  72%
    --I/O Register as Latch   | 0/213                               |  0%
    --I/O Register as FF      | 2/213                               |  <1%
  CLS                         | 4072/4320                           |  95%
  I/O Port                    | 18/71                               |  26%
  I/O Buf                     | 14                                  | -
    --Input Buf               | 3                                   | -
    --Output Buf              | 11                                  | -
    --Inout Buf               | 0                                   | -
  IOLOGIC                     | 8/97                                | 9%
    --OSER10                  | 4
  BSRAM                       | 26/26                               | 100%
    --SDPB                    | 23
    --DPB                     | 1
    --DPX9B                   | 1
    --pROM                    | 1
  DSP                         | 8.25/10                             | 83%
    --MULT9X9                 | 1
    --MULT18X18               | 2
    --MULTALU36X18            | 3
    --MULTADDALU18X18         | 3
    --ALU54D                  | 1
  ================================================================================
```

Block RAM was the biggest issue here

| Block RAM allocation                        |      Blocks |
| ------------------------------------------- | ----------: |
| Two color scanlines (even/odd banks)        |           4 |
| One true dual-port depth scanline           |           1 |
| Reciprocal table                            |           1 |
| Atlas indices (20 KiB, five explicit banks) |          10 |
| Shared RGB565 palette (256 entries)         |           1 |
| Two descriptor banks                        |           8 |
| Both scenes' bin masks                      |           1 |
| RGB/gain delay (16×32 distributed RAM)      |           0 |
| **Total**                                   | **26 / 26** |

