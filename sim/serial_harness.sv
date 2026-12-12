`timescale 1ns/1ps
module serial_harness (
    input wire render_clk,pixel_clk,reset_render,reset_pixel,uart_rx,
    output wire uart_tx,
    output wire [7:0] red,green,blue,
    output wire de,hsync,vsync,deadline_error,
    output wire [9:0] video_x,video_y,raster_y,
    output wire [15:0] generation,predicted_max,actual_cycles,
    output wire [8:0] rendered_y,
    output wire render_done,
    output wire [26:0] command_state
);
    video_core core (.render_clk(render_clk),.pixel_clk(pixel_clk),.reset_render(reset_render),.reset_pixel(reset_pixel),
        .uart_rx(uart_rx),.uart_tx(uart_tx),.red(red),.green(green),.blue(blue),.de(de),.hsync(hsync),.vsync(vsync),
        .x(),.y(raster_y),.video_x(video_x),.video_y(video_y),.geometry_ready(),.deadline_error(deadline_error),.max_cycles());
    assign generation=core.commands.generation;
    assign predicted_max=core.commands.active_max;
    assign actual_cycles=core.cycles;
    assign rendered_y=core.job_y;
    assign render_done=core.render_done;
    assign command_state=core.commands.state;
endmodule
