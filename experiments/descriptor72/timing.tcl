# Invoked from repository root through tools/gowin.sh. Keep the production
# bitstream and reports untouched while testing the packing adapter.
set root [pwd]
file mkdir build/descriptor72/timing
cd build/descriptor72/timing
set_device -device_version C GW1NR-LV9QN88PC6/I5
set_option -top_module timing_top
set_option -output_base_name descriptor72
set_option -verilog_std sysv2017
set_option -timing_driven 1
set_option -place_option 2
set_option -route_option 2
set_option -gen_text_timing_rpt 1
add_file -type verilog "$root/rtl/descriptor_ram.sv"
add_file -type verilog "$root/experiments/descriptor72/timing_top.sv"
add_file -type sdc "$root/experiments/descriptor72/timing.sdc"
run all
