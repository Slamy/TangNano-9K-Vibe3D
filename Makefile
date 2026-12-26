SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
PYTHON ?= python3
VERILATOR ?= verilator
IVERILOG ?= iverilog
VVP ?= vvp
YOSYS ?= yosys
JOBS ?= 4
GPU_CONFIG ?= 80
ifeq ($(filter $(GPU_CONFIG),80 106),)
$(error GPU_CONFIG must be 80 or 106)
endif

GOWIN_HOME ?= /opt/GOWIN/IDE
CORE = rtl/depth_line_ram.sv rtl/edge_estimate.sv rtl/frame_stream.sv rtl/fragments.sv rtl/renderer.sv rtl/uart.sv rtl/serial_link.sv rtl/scene.sv
VIDEO = $(CORE) rtl/video_core.sv
RTL = $(VIDEO) rtl/tmds_encoder.sv rtl/hdmi_tx.sv rtl/reset_control.sv rtl/top.sv
ASSETS = assets/atlas.hex assets/palette.hex $(addprefix assets/atlas_,$(addsuffix .hex,0 1 2 3 4)) assets/sine.hex assets/reciprocal.hex assets/texture.hex assets/textures.hex assets/texture_0.hex assets/texture_1.hex assets/texture_2.hex
VFLAGS = --assert -Wno-WIDTH


.PHONY: all assets test units serializer hdmi render reference video lint synth gowin program clean host serial precision slug slug-host slug-assets edge-walker terrain terrain-host
all: test
assets: $(ASSETS)
$(ASSETS) &: tools/gen_assets.py tools/atlas.py
	$(PYTHON) tools/gen_assets.py
build:
	mkdir -p build
build/units: rtl/render_config.svh sim/units.sv rtl/divider.sv rtl/depth_line_ram.sv rtl/fragments.sv rtl/tmds_encoder.sv build/gowin-depth-model.v $(ASSETS) | build
	$(IVERILOG) -g2012 -s units -o $@ rtl/divider.sv rtl/depth_line_ram.sv rtl/fragments.sv rtl/tmds_encoder.sv sim/units.sv build/gowin-depth-model.v > build/unit_compile.log 2>&1

units: build/units
	$(VVP) $<
build/serializer: sim/serializer.sv $(GOWIN_HOME)/simlib/gw1n/prim_sim.v | build
	$(IVERILOG) -g2012 -s serializer -o $@ sim/serializer.sv $(GOWIN_HOME)/simlib/gw1n/prim_sim.v > build/serializer_compile.log 2>&1
serializer: build/serializer
	$(VVP) $<
build/hdmi_obj/Vhdmi_tx: rtl/hdmi_tx.sv rtl/tmds_encoder.sv sim/hdmi.cpp | build
	$(VERILATOR) --cc --exe --build -j $(JOBS) $(VFLAGS) --top-module hdmi_tx --Mdir build/hdmi_obj rtl/tmds_encoder.sv rtl/hdmi_tx.sv $(CURDIR)/sim/hdmi.cpp > build/hdmi_compile.log 2>&1
hdmi: build/hdmi_obj/Vhdmi_tx
	$< | tee build/hdmi_test.log
build/serial_obj/Vserial_harness: Makefile rtl/render_config.svh $(VIDEO) sim/serial.cpp sim/serial_harness.sv $(ASSETS) | build

	$(VERILATOR) --cc --exe --build -j $(JOBS) $(VFLAGS) --top-module serial_harness --Mdir build/serial_obj $(VIDEO) sim/serial_harness.sv $(CURDIR)/sim/serial.cpp > build/serial_compile.log 2>&1
edge-walker: | build
	$(PYTHON) sim/test_incremental_edges.py
	$(PYTHON) tools/edge_vectors.py
	$(IVERILOG) -g2012 -s edge_walker_test -o build/edge-walker rtl/edge_walker.sv sim/edge_walker.sv
	$(VVP) build/edge-walker
slug-assets:
	$(PYTHON) tools/import_slug.py "$(PS1SLUG_SOURCE)"
slug-host: | build
	$(PYTHON) sim/test_gpu_configs.py > build/gpu_config_host_test.log 2>&1
	$(PYTHON) sim/test_slug.py > build/slug_host_test.log 2>&1
build/slug.commands: rtl/render_config.svh tools/slug_fixtures.py tools/slug_demo.py tools/eye_lighting.py tools/atlas.py tools/vibe3d.py tools/serial_fixtures.py tools/clipping.py $(wildcard assets/slug/*) $(ASSETS) | build

	$(PYTHON) tools/slug_fixtures.py > build/slug-fixtures.log
slug: slug-host build/slug.commands build/serial_obj/Vserial_harness
	build/serial_obj/Vserial_harness 0 build/slug.commands | tee build/slug_test.log
host: | build
	$(PYTHON) sim/test_gpu_configs.py > build/gpu_config_host_test.log 2>&1
	$(PYTHON) sim/test_capacity.py > build/capacity_host_test.log 2>&1
	$(PYTHON) sim/test_dither.py > build/dither_host_test.log 2>&1
	$(PYTHON) sim/test_vertex_colors.py > build/vertex_colors_host_test.log 2>&1
	$(PYTHON) sim/test_terrain.py > build/terrain_host_test.log 2>&1
	$(PYTHON) sim/test_tunnel.py > build/tunnel_host_test.log 2>&1
	$(PYTHON) sim/test_homogeneous_probe.py > build/homogeneous_probe_test.log 2>&1
	$(PYTHON) sim/test_homogeneous_rtl_trial.py > build/homogeneous_rtl_trial_test.log 2>&1
	$(PYTHON) sim/test_homogeneous_production.py > build/homogeneous_production_test.log 2>&1
	$(PYTHON) sim/test_fog.py > build/fog_test.log 2>&1
	$(PYTHON) sim/test_startup_probe.py > build/startup_probe_test.log 2>&1
	$(PYTHON) sim/test_eye_lighting.py > build/eye_lighting_test.log 2>&1
	$(PYTHON) sim/test_stream.py > build/stream_host_test.log 2>&1
	$(PYTHON) sim/test_pipeline_profile.py > build/pipeline_profile_test.log 2>&1
	$(PYTHON) sim/test_cube_demo.py > build/cube_demo_host_test.log 2>&1
	$(PYTHON) sim/test_host.py > build/host_test.log 2>&1
serial: build/stream.commands build/serial_obj/Vserial_harness
	build/serial_obj/Vserial_harness 0 build/stream.commands | tee build/serial_test.log
precision: serial
render reference video: serial
lint: $(ASSETS) | build
	$(VERILATOR) --lint-only $(VFLAGS) --top-module top $(RTL) $(GOWIN_HOME)/bin/prim_syn.v > build/lint.log 2>&1
synth: $(ASSETS) | build
	$(YOSYS) -Q -T -p 'read_verilog -sv $(RTL); synth_gowin -top top; stat' > build/synthesis.log 2>&1
gowin: $(ASSETS)
	GOWIN_HOME="$(GOWIN_HOME)" $(PYTHON) tools/build_gpu.py --gpu-config $(GPU_CONFIG)

program:
	$(PYTHON) tools/check_timing.py build/gpu-$(GPU_CONFIG)/width-640/validated/vibe3d.tr
	openFPGALoader -b tangnano9k build/gpu-$(GPU_CONFIG)/width-640/validated/vibe3d.fs
ifeq ($(GPU_CONFIG),106)
test: host gpu-test
else
test: startup units serializer hdmi host slug-host serial stream stream-unit dsp-unit dither-unit depth-ram capacity cutoff guard-band homogeneous lint
endif
clean:
	rm -rf build impl

.PHONY: startup
build/startup_obj/Vstartup: Makefile rtl/render_config.svh rtl/reset_control.sv $(VIDEO) sim/startup.sv $(ASSETS) | build
	$(VERILATOR) --binary --timing -j $(JOBS) $(VFLAGS) --top-module startup --Mdir build/startup_obj rtl/reset_control.sv $(VIDEO) sim/startup.sv > build/startup_compile.log 2>&1
startup: build/startup_obj/Vstartup
	$(PYTHON) tools/startup_fixtures.py
	$< | tee build/startup_test.log

.PHONY: cutoff
cutoff: build/serial_obj/Vserial_harness
	$(PYTHON) tools/cutoff_fixtures.py
	for phase in {0..14}; do build/serial_obj/Vserial_harness $$phase build/cutoff/scene.commands; done | tee build/cutoff/phases.log

.PHONY: fog
fog: build/serial_obj/Vserial_harness
	$(PYTHON) tools/fog_fixtures.py
	build/serial_obj/Vserial_harness 1 build/fog/scene.commands --profile | tee build/fog/rtl-test.log

.PHONY: stream
build/stream.commands: tools/stream_fixtures.py tools/frame_codec.py tools/slug_demo.py tools/eye_lighting.py tools/vibe3d.py tools/atlas.py tools/serial_fixtures.py tools/clipping.py $(wildcard assets/slug/*) $(ASSETS) | build

	$(PYTHON) tools/stream_fixtures.py > build/stream-fixtures.log
stream: host build/stream.commands build/serial_obj/Vserial_harness
	build/serial_obj/Vserial_harness 0 build/stream.commands --profile | tee build/stream_test.log

.PHONY: stream-unit
ifeq ($(GPU_CONFIG),106)
build/gpu-106/stream_unit_obj/Vstream_unit: Makefile rtl/frame_stream.sv rtl/render_config.svh sim/stream_unit.sv | build
	mkdir -p build/gpu-106
	$(VERILATOR) --binary --timing --assert -j $(JOBS) -Wno-WIDTH -DVIBE3D_GPU_106 --top-module stream_unit --Mdir build/gpu-106/stream_unit_obj rtl/frame_stream.sv sim/stream_unit.sv > build/gpu-106/stream-unit-compile.log 2>&1
stream-unit: build/gpu-106/stream_unit_obj/Vstream_unit
	$< | tee build/gpu-106/stream-unit-test.log
else
build/stream_unit_obj/Vstream_unit: Makefile rtl/frame_stream.sv sim/stream_unit.sv | build
	$(VERILATOR) --binary --timing --assert -j $(JOBS) -Wno-WIDTH --top-module stream_unit --Mdir build/stream_unit_obj rtl/frame_stream.sv sim/stream_unit.sv > build/stream_unit_compile.log 2>&1
stream-unit: build/stream_unit_obj/Vstream_unit
	$< | tee build/stream_unit_test.log
endif

.PHONY: dsp-unit
build/gowin-dsp-model.v: tools/dsp_model.py $(GOWIN_HOME)/simlib/gw1n/prim_sim.v | build
	$(PYTHON) tools/dsp_model.py $(GOWIN_HOME)/simlib/gw1n/prim_sim.v > $@
build/dsp_unit_obj/Vdsp_unit: Makefile rtl/edge_estimate.sv sim/dsp_unit.sv build/gowin-dsp-model.v | build
	$(VERILATOR) --binary --timing --assert -j $(JOBS) -Wno-fatal --top-module dsp_unit --Mdir build/dsp_unit_obj rtl/edge_estimate.sv sim/dsp_unit.sv build/gowin-dsp-model.v > build/dsp_unit_compile.log 2>&1
dsp-unit: build/dsp_unit_obj/Vdsp_unit
	$< | tee build/dsp_unit_test.log

.PHONY: dsp-serial
build/dsp_serial_obj/Vserial_harness: Makefile rtl/render_config.svh $(VIDEO) sim/serial.cpp sim/serial_harness.sv build/gowin-dsp-model.v $(ASSETS) | build
	$(VERILATOR) --cc --exe --build -j $(JOBS) $(VFLAGS) -Wno-fatal -DVIBE3D_DSP_MODEL --top-module serial_harness --Mdir build/dsp_serial_obj $(VIDEO) sim/serial_harness.sv build/gowin-dsp-model.v $(CURDIR)/sim/serial.cpp > build/dsp_serial_compile.log 2>&1
dsp-serial: build/slug.commands build/dsp_serial_obj/Vserial_harness
	build/dsp_serial_obj/Vserial_harness 0 build/slug.commands | tee build/dsp_serial_test.log

.PHONY: profile-pipeline
profile-pipeline: build/serial_obj/Vserial_harness
	$(PYTHON) tools/profile_pipeline.py generate
	build/serial_obj/Vserial_harness 1 build/profiling/orbit.commands --profile | tee build/profiling/orbit-rtl.log
	$(PYTHON) tools/profile_pipeline.py summarize build/profiling/orbit-rtl.log --csv build/profiling/fpga.csv

.PHONY: eyes
eyes: build/serial_obj/Vserial_harness
	$(PYTHON) tools/eye_fixtures.py
	build/serial_obj/Vserial_harness 1 build/eyes/scene.commands --profile | tee build/eyes/rtl-test.log

terrain-host: | build
	$(PYTHON) sim/test_gpu_configs.py > build/gpu_config_host_test.log 2>&1
	$(PYTHON) sim/test_terrain.py 2>&1 | tee build/terrain_host_test.log
terrain: terrain-host build/serial_obj/Vserial_harness
	$(PYTHON) tools/terrain_fixtures.py
	for phase in 0 7 14; do build/serial_obj/Vserial_harness $$phase build/terrain/scene.commands --profile --max-cycles=1800; done | tee build/terrain/rtl-test.log

.PHONY: vertex-colors
vertex-colors: build/serial_obj/Vserial_harness
	$(PYTHON) sim/test_vertex_colors.py
	$(PYTHON) tools/vertex_color_fixtures.py
	for phase in 0 7 14; do build/serial_obj/Vserial_harness $$phase build/vertex-colors/scene.commands --profile --max-cycles=1800; done | tee build/vertex-colors/rtl-test.log

.PHONY: dither-unit
build/dither_unit_obj/Vdither_unit: rtl/depth_line_ram.sv rtl/fragments.sv sim/dither_unit.sv $(ASSETS) | build
	$(VERILATOR) --binary --timing --assert -j $(JOBS) -Wno-WIDTH --top-module dither_unit --Mdir build/dither_unit_obj rtl/depth_line_ram.sv rtl/fragments.sv sim/dither_unit.sv > build/dither_unit_compile.log 2>&1
dither-unit: build/dither_unit_obj/Vdither_unit
	$< | tee build/dither_unit_test.log

.PHONY: depth-ram
build/gowin-depth-model.v: tools/dsp_model.py $(GOWIN_HOME)/simlib/gw1n/prim_sim.v | build
	$(PYTHON) tools/dsp_model.py $(GOWIN_HOME)/simlib/gw1n/prim_sim.v DPX9B > $@
build/depth_line_obj/Vdepth_line_ram_test: rtl/depth_line_ram.sv sim/depth_line_ram_test.sv build/gowin-depth-model.v | build
	$(VERILATOR) --binary --timing --assert -j $(JOBS) -Wno-fatal -DVIBE3D_RAM_MODEL --top-module depth_line_ram_test --Mdir build/depth_line_obj rtl/depth_line_ram.sv sim/depth_line_ram_test.sv build/gowin-depth-model.v > build/depth_line_compile.log 2>&1
depth-ram: build/depth_line_obj/Vdepth_line_ram_test
	$< | tee build/depth_line_test.log

.PHONY: capacity
build/primitive80/scene.commands: tools/capacity_fixtures.py tools/terrain_demo.py tools/vibe3d.py tools/frame_codec.py tools/serial_fixtures.py tools/clipping.py tools/atlas.py $(ASSETS) | build

	$(PYTHON) tools/capacity_fixtures.py
capacity: build/serial_obj/Vserial_harness build/primitive80/scene.commands
	$(PYTHON) sim/test_capacity.py
	for phase in 0 7 14; do build/serial_obj/Vserial_harness $$phase build/primitive80/scene.commands --profile --max-cycles=1800; done | tee build/primitive80/rtl-test.log

.PHONY: native-capacity
build/ram_serial_obj/Vserial_harness: Makefile rtl/render_config.svh $(VIDEO) sim/serial.cpp sim/serial_harness.sv build/gowin-depth-model.v $(ASSETS) | build
	$(VERILATOR) --cc --exe --build -j $(JOBS) $(VFLAGS) -Wno-fatal -DVIBE3D_RAM_MODEL --top-module serial_harness --Mdir build/ram_serial_obj $(VIDEO) sim/serial_harness.sv build/gowin-depth-model.v $(CURDIR)/sim/serial.cpp > build/ram_serial_compile.log 2>&1
native-capacity: build/ram_serial_obj/Vserial_harness build/primitive80/scene.commands
	build/ram_serial_obj/Vserial_harness 7 build/primitive80/scene.commands --profile --max-cycles=1800 | tee build/primitive80/native-test.log

.PHONY: tunnel tunnel-host
tunnel-host: | build
	$(PYTHON) sim/test_gpu_configs.py > build/gpu_config_host_test.log 2>&1
	$(PYTHON) sim/test_tunnel.py > build/tunnel_host_test.log 2>&1
	$(PYTHON) sim/test_homogeneous_probe.py > build/homogeneous_probe_test.log 2>&1
	$(PYTHON) sim/test_homogeneous_rtl_trial.py > build/homogeneous_rtl_trial_test.log 2>&1
	$(PYTHON) sim/test_homogeneous_production.py > build/homogeneous_production_test.log 2>&1
build/tunnel/final/scene.commands: tools/tunnel_fixtures.py tools/tunnel_demo.py tools/homogeneous.py tools/homogeneous_reference.py tools/clipping.py tools/cube_demo.py tools/demo_timing.py tools/vibe3d.py tools/frame_codec.py tools/serial_fixtures.py tools/atlas.py $(ASSETS) | build
	$(PYTHON) tools/tunnel_fixtures.py
build/tunnel/peak/scene.commands: tools/tunnel_fixtures.py tools/tunnel_demo.py tools/homogeneous.py tools/homogeneous_reference.py tools/clipping.py tools/cube_demo.py tools/vibe3d.py tools/frame_codec.py tools/serial_fixtures.py tools/atlas.py $(ASSETS) | build

	$(PYTHON) tools/tunnel_fixtures.py --peak-only
tunnel: tunnel-host build/tunnel/final/scene.commands build/tunnel/peak/scene.commands build/serial_obj/Vserial_harness
	for phase in 0 7 14; do build/serial_obj/Vserial_harness $$phase build/tunnel/final/scene.commands --profile --max-cycles=1800; done | tee build/tunnel/final/rtl-test.log
	build/serial_obj/Vserial_harness 7 build/tunnel/peak/scene.commands --profile --max-cycles=1800 | tee build/tunnel/peak/rtl-test.log

.PHONY: tunnel-dense
build/tunnel/dense/scene.commands: tools/tunnel_fixtures.py tools/tunnel_demo.py tools/homogeneous.py tools/homogeneous_reference.py tools/clipping.py tools/cube_demo.py tools/vibe3d.py tools/frame_codec.py tools/serial_fixtures.py tools/atlas.py $(ASSETS) | build

	$(PYTHON) tools/tunnel_fixtures.py --segments 4
tunnel-dense: tunnel-host build/tunnel/dense/scene.commands build/serial_obj/Vserial_harness
	build/serial_obj/Vserial_harness 7 build/tunnel/dense/scene.commands --profile --max-cycles=1800 | tee build/tunnel/dense/rtl-test.log

.PHONY: tunnel-seams
tunnel-seams: build/serial_obj/Vserial_harness
	$(PYTHON) tools/tunnel_seam_fixtures.py
	build/serial_obj/Vserial_harness 7 build/tunnel-seams/scene.commands --profile --max-cycles=1980

.PHONY: tunnel-rtl-capture-test
tunnel-rtl-capture-test: build/serial_obj/Vserial_harness
	$(PYTHON) sim/test_tunnel_verilator.py

.PHONY: uart4m-unit
build/uart4m_obj/Vuart4m: rtl/uart.sv sim/uart4m.sv | build
	$(VERILATOR) --binary --timing --assert -j $(JOBS) -Wno-fatal --top-module uart4m --Mdir build/uart4m_obj rtl/uart.sv sim/uart4m.sv > build/uart4m_compile.log 2>&1
uart4m-unit: build/uart4m_obj/Vuart4m
	$< | tee build/uart4m_test.log

.PHONY: gowin-4m
gowin-4m: $(ASSETS)
	GOWIN_HOME="$(GOWIN_HOME)" $(PYTHON) tools/build_uart4m.py

.PHONY: guard-band
guard-band: build/serial_obj/Vserial_harness
	$(PYTHON) tools/guard_fixtures.py
	build/serial_obj/Vserial_harness 7 build/guard/scene.commands --max-cycles=1980 | tee build/guard/rtl-test.log

.PHONY: homogeneous
homogeneous: build/serial_obj/Vserial_harness
	$(PYTHON) tools/homogeneous_live_fixtures.py
	build/serial_obj/Vserial_harness 7 build/homogeneous-production/live.commands --profile --max-cycles=1980 | tee build/homogeneous-production/live-test.log

.PHONY: triangles
ifeq ($(GPU_CONFIG),106)
triangles: gpu-test
else
triangles: build/serial_obj/Vserial_harness
	$(PYTHON) sim/test_triangles_demo.py
	$(PYTHON) tools/triangles_fixtures.py
	build/serial_obj/Vserial_harness 7 build/triangles/scene.commands --profile --max-cycles=1980 | tee build/triangles/rtl-test.log
endif

.PHONY: gpu-test gpu-harness
gpu-harness:
	mkdir -p build/gpu-$(GPU_CONFIG)/width-640
	$(VERILATOR) --cc --exe --build -j $(JOBS) $(VFLAGS) $(if $(filter 106,$(GPU_CONFIG)),-DVIBE3D_GPU_106,) --top-module serial_harness --Mdir build/gpu-$(GPU_CONFIG)/width-640/serial_obj $(VIDEO) sim/serial_harness.sv $(CURDIR)/sim/serial.cpp > build/gpu-$(GPU_CONFIG)/width-640/compile.log 2>&1
gpu-test: gpu-harness stream-unit
	$(PYTHON) sim/test_gpu_configs.py
	$(PYTHON) tools/gpu_config_fixtures.py --gpu-config $(GPU_CONFIG)
	build/gpu-$(GPU_CONFIG)/width-640/serial_obj/Vserial_harness 7 build/gpu-$(GPU_CONFIG)/width-640/fixtures/scene.commands --profile --max-cycles=1980 | tee build/gpu-$(GPU_CONFIG)/width-640/rtl-test.log

.PHONY: slug-wireframe
slug-wireframe: gpu-harness
	$(PYTHON) sim/test_slug_wireframe.py
	$(PYTHON) tools/slug_wireframe_fixtures.py --gpu-config $(GPU_CONFIG)
	build/gpu-$(GPU_CONFIG)/width-640/serial_obj/Vserial_harness 7 build/gpu-$(GPU_CONFIG)/width-640/slug-wireframe/scene.commands --profile --max-cycles=1980 | tee build/gpu-$(GPU_CONFIG)/width-640/slug-wireframe/rtl-test.log

.PHONY: shadow
shadow: gpu-harness
	$(PYTHON) sim/test_shadow_demo.py
	$(PYTHON) tools/shadow_fixtures.py --gpu-config $(GPU_CONFIG)
	build/gpu-$(GPU_CONFIG)/width-640/serial_obj/Vserial_harness 7 build/gpu-$(GPU_CONFIG)/width-640/shadow/scene.commands --profile --max-cycles=1960

.PHONY: aspect
aspect: gpu-harness
	$(PYTHON) sim/test_display_aspect.py
	$(PYTHON) tools/aspect_fixtures.py --gpu-config $(GPU_CONFIG)
	build/gpu-$(GPU_CONFIG)/width-640/serial_obj/Vserial_harness 7 build/gpu-$(GPU_CONFIG)/width-640/aspect/scene.commands --profile --max-cycles=1960
