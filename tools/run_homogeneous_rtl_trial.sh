#!/usr/bin/env bash
# Rebuild and simulate only the isolated homogeneous-edge feasibility trial.
set -euo pipefail
cd "$(dirname "$0")/.."
project_root="$PWD"
trial_dir="build/homogeneous-rtl/repro"
result_dir="build/homogeneous-rtl"
python3 tools/setup_homogeneous_rtl.py --output "$trial_dir"
GOWIN_HOME="${GOWIN_HOME:-/opt/GOWIN/IDE}" bash tools/gowin.sh "$trial_dir/build.tcl" > "$result_dir/repro-gowin.log" 2>&1
python3 tools/check_timing.py "$trial_dir/impl/pnr/vibe3d.tr"
verilator --cc --exe --build -j 4 --assert -Wno-WIDTH -DVIBE3D_RENDER_WIDTH=640 \
    --top-module serial_harness --Mdir "$project_root/$result_dir/repro-baseline-obj" \
    rtl/depth_line_ram.sv rtl/edge_estimate.sv rtl/frame_stream.sv rtl/fragments.sv \
    rtl/renderer.sv rtl/uart.sv rtl/serial_link.sv rtl/scene.sv rtl/video_core.sv \
    "$project_root/sim/serial_harness.sv" "$project_root/sim/serial.cpp" > "$result_dir/repro-baseline-compile.log" 2>&1
(
    cd "$trial_dir"
    verilator --cc --exe --build -j 4 --assert -Wno-WIDTH -DVIBE3D_RENDER_WIDTH=640 \
        --top-module serial_harness --Mdir "$project_root/$result_dir/repro-obj" \
        rtl/depth_line_ram.sv rtl/edge_estimate.sv rtl/frame_stream.sv rtl/fragments.sv \
        rtl/renderer.sv rtl/uart.sv rtl/serial_link.sv rtl/scene.sv rtl/video_core.sv \
        "$project_root/sim/serial_harness.sv" "$project_root/sim/serial.cpp" > "$project_root/$result_dir/repro-compile.log" 2>&1
)
python3 sim/test_homogeneous_rtl_trial.py
python3 tools/homogeneous_rtl_trial.py | tee "$result_dir/repro-fixtures.log"
python3 tools/homogeneous_scene_trial.py | tee "$result_dir/repro-full-fixtures.log"
for fixture in mixed textured textured-baseline full-trial; do
    "$result_dir/repro-obj/Vserial_harness" 7 "$result_dir/$fixture.commands" --profile --max-cycles=1980 | tee "$result_dir/repro-$fixture.log"
done
"$result_dir/repro-baseline-obj/Vserial_harness" 7 "$result_dir/full-baseline.commands" --profile --max-cycles=1980 | tee "$result_dir/repro-full-baseline.log"
printf '%s\n' 'Experiment only; no FPGA was programmed and the production bitstream is unchanged.'
