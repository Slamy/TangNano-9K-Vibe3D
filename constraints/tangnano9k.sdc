create_clock -name oscillator -period 37.037037 [get_ports {clk}]
create_generated_clock -name tmds_clock -source [get_ports {clk}] -multiply_by 14 -divide_by 3 [get_pins {pll/CLKOUT}]
create_generated_clock -name render_clock -source [get_ports {clk}] -multiply_by 7 -divide_by 3 [get_pins {render_pll/CLKOUT}]
create_generated_clock -name pixel_clock -source [get_pins {pll/CLKOUT}] -divide_by 5 [get_pins {div5/CLKOUT}]
# Pixel and renderer clocks now use different PLLs. Their crossing points
# are explicit toggle synchronizers and stable, bundled payloads; do not
# blanket false-path the clock domains or the line RAMs.
# Only the first stage of each two-flop synchronizer may be asynchronous.
set_false_path -to [get_regs {core/frame_sync_0* core/request_sync_0* core/ready_sync_0* core/error_sync_0*}]
# Requests are sampled only after two synchronization stages and edge
# detection (at least two render periods = 31.746 ns after launch).
# Completions are sampled at least two pixel periods = 74.074 ns later.
# Limit each payload to 20 ns; it stays unchanged until the next scanline,
# so an ordinary same-edge hold check is not applicable to these bundles.
set_max_delay -from [get_regs {core/request_y* core/request_generation*}] -to [get_regs {core/job_y* core/job_generation*}] 20
set_false_path -hold -from [get_regs {core/request_y* core/request_generation*}] -to [get_regs {core/job_y* core/job_generation*}]
# The completion bundle also selects which bank-valid bit is written.
set_max_delay -from [get_regs {core/ready_y* core/ready_generation*}] -to [get_regs {core/bank_y* core/bank_generation* core/bank_valid*}] 20
set_false_path -hold -from [get_regs {core/ready_y* core/ready_generation*}] -to [get_regs {core/bank_y* core/bank_generation* core/bank_valid*}]
set_false_path -from [get_ports {reset_n}]

# Reset assertion is asynchronous by design. Only the preset pins of the
# three-stage reset-release synchronizers are exempt; their clocked shift
# paths and reset delivery to the core still receive normal timing checks.
set_false_path -to [get_pins {startup/rf_*/PRESET startup/rp_*/PRESET}]

# Asynchronous UART input: only the first synchronizer stage is exempt.
set_false_path -to [get_regs {core/commands/link/port0/rx_sync_0*}]
set_false_path -to [get_regs {core/pixel_fault_sync_0*}]
