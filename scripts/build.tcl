# Invoked from the project root by tools/gowin.sh.
set_device -device_version C GW1NR-LV9QN88PC6/I5
set_option -top_module top
set_option -output_base_name vibe3d
set_option -verilog_std sysv2017
# Use Gowin's default native synthesis engine (accepted tool names differ
# between EDA releases).
set_option -opt_goal area
# SUG1220: placement 2 prioritizes timing; route 1 searches for better routing.
set_option -timing_driven 1
set_option -place_option 2
set_option -route_option 1
set_option -dsp_style auto
foreach source {divider geometry fragments renderer uart serial_link scene video_core tmds_encoder hdmi_tx top} {
    add_file -type verilog "rtl/${source}.sv"
}
add_file -type cst constraints/tangnano9k.cst
add_file -type sdc constraints/tangnano9k.sdc
run all
