# Homogeneous-edge experiment

`tools/homogeneous_probe.py` is an offline floating-point geometry experiment;
it does not change the live tunnel or the FPGA. Reproduce the tests and samples:

```sh
python3 sim/test_homogeneous_probe.py
python3 tools/homogeneous_probe.py --frames 360 --segments 3 --output build/homogeneous/three.json
python3 tools/homogeneous_probe.py --frames 360 --segments 4 --output build/homogeneous/four.json
```

The probe captures actual camera-space source triangles during tunnel
preparation, retaining near-plane-crossing faces that contribute to the
existing scene. It clips a reference polygon against the near plane and the
viewport. Independently, it takes cross products of the three original
homogeneous projected vertex coordinates, chooses inward signs using a visible
interior point, and clips the viewport to the resulting three half-planes.
The probe uses the reference-clipped polygon to choose that interior point;
an implementation would need an independent sign/culling method, or would
still have to perform that clipping work. It measures their continuous
symmetric area difference; it also checks
inverse-depth and perspective texture-coordinate planes and compares a single
Gouraud plane with the existing clipped fan. A synthetic test verifies that a
visible near-plane cut must not be discarded. Existing culling and visibility
selection are assumed rather than independently tested.

For 360 frames (six seconds at 60 FPS) of the current demo, the three-edge
region matched the continuous reference for all 4,255 contributing
near-crossing faces at three segments and all 3,946 at four segments. The
existing output splits 2,390 and 2,048 of these faces respectively, adding
2,873 and 2,489 triangle descriptors. These are sample counts, not guaranteed
runtime savings or whole-scene descriptor totals.

The experiment also exposes limitations. If the three floating-point line
coefficients are independently normalized and rounded within the current
edge admission bounds, their continuous area differs from the reference; this
is not an FPGA pixel comparison and makes no claim about top-left rounding.
The current camera-space near clip interpolates vertex brightness before
projection, while the subsequent screen-space fan uses affine Gouraud planes.
One plane does not in general reproduce that fan. For the plane fitted to the
first three near-clipped vertices, 1,949 faces in the four-segment sample have
a maximum visible gain difference greater than 1/128; the largest is about
0.096 before fixed-point lighting quantization. A different plane could have
smaller errors; the experiment does not optimize the fit.

The current FPGA descriptor also derives crossing edges from three bounded
projected vertex positions. Arbitrary homogeneous half-planes do not satisfy
that encoding. Consequently this result does **not** show that existing
firmware can render the proposed representation, that it meets timing, or that
it preserves pixel-exact output. An implementation needs a new scanline edge
selection design, verified numeric bounds and a decision on lighting fidelity,
followed by RTL/reference comparison and a placed FPGA timing/resource build.

## Isolated mixed-mode RTL trial

The next experiment lives entirely under `build/homogeneous-rtl/`. Run
`python3 tools/setup_homogeneous_rtl.py` to copy the current RTL and apply the
trial changes only to the copy. `tools/run_homogeneous_rtl_trial.sh` rebuilds
and tests the copy with Gowin and Verilator; it does not program the board or
change the production RTL or bitstream. `python3 tools/homogeneous_rtl_survey.py`
repeats the host-side geometry survey.

The trial retains the 96-byte descriptor and uses the otherwise unused
first-edge scanline value 480 as a mode marker. For trial descriptors, all
nonzero edge half-planes constrain the span; ordinary descriptors retain their
normal crossing-edge selection. The host rejects cases where the near cut is
visible, an edge crosses outside the representable range, or an active
horizontal edge needs handling. A marker anchored after the visible lines
requires rounding its edge slope upward so the renderer's existing correction
still starts from an underestimate. The trial also splits the fog-index shift
across two pipeline stages to meet timing without changing per-pixel throughput.

The mixed, pipelined trial passed placed setup, hold, recovery, removal and
pulse-width checks with 1.054 ns worst setup slack. Its report showed 6,327
logic cells, 4,641 registers, 4,136/4,320 CLS, 26/26 BSRAM and 6/10 DSP.
This is one placement, not a guarantee of margins after a production redesign.
UART-to-video simulation passed normal/experimental interleaving, flat
coverage, textures, Gouraud and fog against independent prepared-plane
references. It also checked that no scanline write leaves the viewport.

Across three full four-segment tunnel poses, the baseline used 74, 65 and 70
slots and the trial used 65, 65 and 65, retaining the existing 65-slot padding.
The simulated peak was 1,382 clocks for the baseline and 1,368 for the trial;
these are maxima over the three sampled scenes, not per-scene maxima or a
proof of worst-case performance. The reference images differed on 19,412,
0 and 5,000 of the 307,200 pixels respectively. The trial reuses the first
clipped fan triangle's attribute and lighting planes, so shading, fixed-point
coverage and texture interpolation can differ. These figures do not isolate
one cause or establish that the difference is visually acceptable.

In the 360-frame host-side four-segment survey, the conservative geometry
encoder accepted 3,026 of 3,946 contributing near-crossing faces; 920 fell
back. It would remove an average of 4.99 visible triangle descriptors per
frame before the live demo's padding. This checks descriptor geometry limits,
not full-scene visual equivalence, actual UART rate or FPGA deadlines.

The initial trial's marker was not feature-negotiated. The integrated path
uses feature bit 15 plus FRAME_STREAM flag bit 2; without the scene flag,
the marker retains its old meaning. Homogeneous mode is currently used only
for eligible wrapped textured tunnel triangles, with conservative numeric checks
and clipping fallback. Old firmware and legacy transport use clipped geometry.
The host still performs original clipping to obtain the attribute plane; a
single Gouraud plane can differ from the clipped fan. The isolated trial
bitstreams are not substitutes for the production build.

### Steady-update and lighting follow-ups

`python3 tools/homogeneous_stream_survey.py --frames 360 --segments 4`
compares sequential 60 FPS sample times, including scene-key matching and the
live demo's 65-slot padding. In one local run, the current encoder averaged
4,142 request bytes and 8.42 ms of CPU preparation; the prototype averaged
3,863 bytes and 9.19 ms. The latter still performs the original clipping and
then adds homogeneous preparation. These are offline process-CPU measurements:
there is no USB, VBlank, process scheduling or real-board FPS measurement.
Fewer bytes do not by themselves establish a faster update rate.

`python3 tools/homogeneous_lighting_trial.py` tries a host-side single-plane
least-squares fit to the existing clipped fan, without extra FPGA fields. In
the three full-frame samples, first-plane versus fitted-plane differences from
the existing renderer were 19,412 versus 17,560 pixels at t=0, 0 versus 0 at
t=1.5, and 5,000 versus 13,073 at t=3. Thus the fit improves one sample and
worsens another; it is not a generally acceptable fidelity fix. The trial
renders the fitted scenes correctly against its prepared-plane reference, but
that does not imply equality with the old clipped-fan image.

`python3 tools/homogeneous_plane_survey.py --frames 360 --segments 4`
compares the prepared clipped-fan planes using their exact global fixed-point
coefficients and origins. Of 1,387 split faces eligible for the experimental
geometry, one had identical depth planes across its fan, none had identical UV
planes, 88 had identical lighting planes, and none had all three identical.
This is a deliberately conservative sufficient test, not a count of faces
that visibly differ: different planes can still quantize to the same pixels.
The full-frame RTL trial passed pixel-clock phases 0, 7 and 14 against its own
independent reference; this is not exhaustive timing or visual coverage.

## Integrated tunnel path

The tunnel can enable homogeneous edges with `--homogeneous` when streaming to
firmware advertising feature bit 15. The host now derives shared interpolation
planes from each source face, including when it falls back to clipped geometry;
this temporal fix awaits hardware verification. Clipped triangles remain the
default. Before that fix, a 360-frame paired four-segment offline survey measured 62.50 to 57.61 mean visible
primitives, 67.54 to 65.21 mean allocated slots, and 4,142 to 3,869 mean
request bytes. Mean preparation CPU time increased from 6.44 to 7.09 ms in that
run because clipping is still performed. The three-segment survey measured
50.56 to 44.80 visible primitives, 3,312 to 2,958 request bytes and 5.28 to
5.97 ms preparation CPU time. These are host measurements; actual FPS and
hardware behavior require a board test.

`make homogeneous` exercises the negotiated flag, old/new scene transitions,
fog on/off, rejected frames, depth, texture and lighting through UART and
RTL scanout. Output is compared to an independent prepared-plane reference.
