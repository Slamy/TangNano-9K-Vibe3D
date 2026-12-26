`timescale 1ns/1ps
module serial_harness (
    input wire render_clk,pixel_clk,reset_render,reset_pixel,uart_rx,
    output wire uart_tx,
    output wire [9:0] render_width,
    output wire [7:0] red,green,blue,
    output wire de,hsync,vsync,deadline_error,
    output wire [9:0] video_x,video_y,raster_y,
    output wire [15:0] generation,actual_cycles,
    output wire [8:0] rendered_y,
    output wire render_done, prep_during_draw, fetch_during_prepare, three_stage_overlap,
    output wire [31:0] command_state,
    output wire request_ready,reply_ready,scanline_clipped
);
`ifdef VIBE3D_DSP_MODEL
    GSR GSR(.GSRI(1'b1));
`endif
    assign render_width=640;
    video_core core (.render_clk(render_clk),.pixel_clk(pixel_clk),.reset_render(reset_render),.reset_pixel(reset_pixel),

        .uart_rx(uart_rx),.uart_tx(uart_tx),.red(red),.green(green),.blue(blue),.de(de),.hsync(hsync),.vsync(vsync),
        .x(),.y(raster_y),.video_x(video_x),.video_y(video_y),.geometry_ready(),.deadline_error(deadline_error),.max_cycles());
    always @(posedge render_clk) if(!reset_render && core.write_valid && core.write_x>=RENDER_WIDTH)
        $fatal(1,"renderer wrote outside the scanline");
    assign generation=core.commands.generation;
    assign actual_cycles=core.cycles;
    assign rendered_y=core.job_y;
    assign render_done=core.render_done;
    assign prep_during_draw=core.draw.span_active && (core.draw.state[3] || (|core.draw.state[18:4]));
    assign fetch_during_prepare=core.draw.fetch_state==2 && (|core.draw.state[18:3]);
    assign three_stage_overlap=fetch_during_prepare && core.draw.span_active;
    assign command_state=core.commands.state;
    // Simulation-only timing taps; the synthesized FPGA interface is unchanged.
    assign request_ready=core.commands.link.request_valid;
    assign reply_ready=core.commands.reply_start;
    assign scanline_clipped=core.clipped_render;
endmodule
