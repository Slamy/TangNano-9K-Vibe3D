SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
PYTHON ?= python3
VERILATOR ?= verilator
IVERILOG ?= iverilog
VVP ?= vvp
YOSYS ?= yosys
JOBS ?= 4
GOWIN_HOME ?= /opt/GOWIN/IDE
CORE = rtl/divider.sv rtl/geometry.sv rtl/fragments.sv rtl/renderer.sv rtl/uart.sv rtl/serial_link.sv rtl/scene.sv
VIDEO = $(CORE) rtl/video_core.sv
RTL = $(VIDEO) rtl/tmds_encoder.sv rtl/hdmi_tx.sv rtl/top.sv
ASSETS = assets/sine.hex assets/reciprocal.hex assets/texture.hex assets/textures.hex assets/texture_0.hex assets/texture_1.hex assets/texture_2.hex
VFLAGS = -Wno-WIDTH

.PHONY: all assets test units serializer hdmi render reference video lint synth gowin program clean host serial precision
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
build/serial.commands build/serial-quick.commands build/serial-precision.commands &: tools/serial_fixtures.py tools/vibe3d.py tools/serial_demo.py $(ASSETS) | build
	$(PYTHON) tools/serial_fixtures.py > build/serial-fixtures.log
build/serial_obj/Vserial_harness: $(VIDEO) sim/serial.cpp sim/serial_harness.sv $(ASSETS) | build
	$(VERILATOR) --cc --exe --build -j $(JOBS) $(VFLAGS) --top-module serial_harness --Mdir build/serial_obj $(VIDEO) sim/serial_harness.sv $(CURDIR)/sim/serial.cpp > build/serial_compile.log 2>&1
host: | build
	$(PYTHON) sim/test_host.py > build/host_test.log 2>&1
serial: build/serial.commands build/serial-quick.commands build/serial_obj/Vserial_harness
	build/serial_obj/Vserial_harness | tee build/serial_test.log
	for phase in {1..13}; do build/serial_obj/Vserial_harness $$phase build/serial-quick.commands; done | tee build/serial_phase_test.log
precision: build/serial-precision.commands build/serial_obj/Vserial_harness
	build/serial_obj/Vserial_harness 0 build/serial-precision.commands | tee build/serial_precision_test.log
render reference video: serial
lint: $(ASSETS) | build
	$(VERILATOR) --lint-only $(VFLAGS) --top-module top $(RTL) $(GOWIN_HOME)/bin/prim_syn.v > build/lint.log 2>&1
synth: $(ASSETS) | build
	$(YOSYS) -Q -T -p 'read_verilog -sv $(RTL); synth_gowin -top top; stat' > build/synthesis.log 2>&1
gowin: $(ASSETS)
	GOWIN_HOME="$(GOWIN_HOME)" bash tools/gowin.sh
	$(PYTHON) tools/check_timing.py impl/pnr/vibe3d.tr
program:
	openFPGALoader -b tangnano9k impl/pnr/vibe3d.fs
test: units serializer hdmi host serial lint
clean:
	rm -rf build impl
