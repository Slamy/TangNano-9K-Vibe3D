SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
PYTHON ?= python3
VERILATOR ?= verilator
IVERILOG ?= iverilog
VVP ?= vvp
YOSYS ?= yosys
JOBS ?= 4
FRAMES ?= 512
GOWIN_HOME ?= /opt/GOWIN/IDE
CORE = rtl/divider.sv rtl/geometry.sv rtl/fragments.sv rtl/renderer.sv
VIDEO = $(CORE) rtl/video_core.sv
RTL = $(VIDEO) rtl/tmds_encoder.sv rtl/hdmi_tx.sv rtl/top.sv
ASSETS = assets/sine.hex assets/reciprocal.hex assets/texture.hex
VFLAGS = -Wno-WIDTH

.PHONY: all assets test units serializer hdmi render reference video lint synth gowin program clean
all: test
assets: $(ASSETS)
$(ASSETS) &: tools/gen_assets.py
	$(PYTHON) tools/gen_assets.py
build:
	mkdir -p build
build/units: sim/units.sv rtl/divider.sv rtl/fragments.sv rtl/tmds_encoder.sv $(ASSETS) | build
	$(IVERILOG) -g2012 -s units -o $@ rtl/divider.sv rtl/fragments.sv rtl/tmds_encoder.sv sim/units.sv > build/unit_compile.log 2>&1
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
build/render_obj/Vrenderer: $(CORE) sim/render.cpp $(ASSETS) | build
	$(VERILATOR) --cc --exe --build -j $(JOBS) $(VFLAGS) --top-module renderer --Mdir build/render_obj $(CORE) $(CURDIR)/sim/render.cpp > build/render_compile.log 2>&1
render: build/render_obj/Vrenderer
	rm -f build/frame_*.rgb565 build/frame_*.png
	$< $(FRAMES) | tee build/render_test.log
reference: render
	$(PYTHON) tools/reference.py
build/video_obj/Vvideo_core: $(VIDEO) sim/video.cpp $(ASSETS) | build
	$(VERILATOR) --cc --exe --build -j $(JOBS) $(VFLAGS) --top-module video_core --Mdir build/video_obj $(VIDEO) $(CURDIR)/sim/video.cpp > build/video_compile.log 2>&1
video: render build/video_obj/Vvideo_core
	for phase in {0..13}; do build/video_obj/Vvideo_core $$phase; done | tee build/video_test.log
	if [[ $(FRAMES) -ge 38 ]]; then build/video_obj/Vvideo_core 0 $(FRAMES); fi | tee -a build/video_test.log
lint: $(ASSETS) | build
	$(VERILATOR) --lint-only $(VFLAGS) --top-module top $(RTL) $(GOWIN_HOME)/bin/prim_syn.v > build/lint.log 2>&1
synth: $(ASSETS) | build
	$(YOSYS) -Q -T -p 'read_verilog -sv $(RTL); synth_gowin -top top; stat' > build/synthesis.log 2>&1
gowin: $(ASSETS)
	GOWIN_HOME="$(GOWIN_HOME)" bash tools/gowin.sh
program:
	openFPGALoader -b tangnano9k impl/pnr/vibe3d.fs
test: units serializer hdmi reference video lint
clean:
	rm -rf build impl
