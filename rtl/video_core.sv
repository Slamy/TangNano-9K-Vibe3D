`include "rtl/render_config.svh"
`timescale 1ns / 1ps
// Portable core. Only clocks and physical TMDS serialization are board specific.
module video_core #(parameter UART_BAUD=3000000) (
    input wire render_clk,
    pixel_clk,
    reset_render,
    reset_pixel,
    input wire uart_rx,
    output wire uart_tx,
    output reg [7:0] red,
    green,
    blue,
    output reg de,
    hsync,
    vsync,
    output reg [9:0] x,
    y,
    output reg [9:0] video_x,
    video_y,
    output wire geometry_ready,
    output wire deadline_error,
    output wire [15:0] max_cycles
);
    localparam RENDER_WIDTH=640;
    // Two scanlines, each split into even/odd pixels for paired clearing.
    reg [15:0] line0_even[0:RENDER_WIDTH/2-1], line0_odd[0:RENDER_WIDTH/2-1];
    reg [15:0] line1_even[0:RENDER_WIDTH/2-1], line1_odd[0:RENDER_WIDTH/2-1];
    reg frame_toggle, request_toggle, generation;
    reg [8:0] request_y;
    reg request_generation;
    (* async_reg="true" *) reg [1:0] frame_sync, request_sync, ready_sync, error_sync;
    reg frame_seen, request_seen, ready_seen;
    reg ready_toggle, ready_generation;
    reg [8:0] ready_y;
    reg [8:0] job_y;
    reg job_generation;
    reg line_start;
    wire render_busy, render_done, write_valid, write_pair;
    wire line_clipped;
    reg clipped_render;
    wire [ 9:0] write_x;
    wire [15:0] write_color;
    wire [15:0] cycles;
    reg error_render, error_pixel;
    (* async_reg="true" *) reg [1:0] pixel_fault_sync;
    assign deadline_error = error_pixel || error_sync[1];
`ifdef VIBE3D_GPU_106
    wire [11:0] descriptor_address;
`else
    wire [10:0] descriptor_address;
`endif
    wire [31:0] descriptor_data;
    wire [8:0] bin_address;
    wire large_scene;
    wire [15:0] bin_data, background, fog_color;
    wire fog_enabled,fog_write,fog_bank,homogeneous_enabled;
    wire [3:0] fog_shift;
    wire [5:0] fog_address;
    wire [7:0] fog_data;
    wire texture_write;
    wire [15:0] texture_address;
    wire [15:0] texture_data;
    assign geometry_ready=1'b1;
    wire descriptor_read,bin_read;
    scene #(.BAUD(UART_BAUD)) commands (

        .clk(render_clk),.reset(reset_render),.frame_start(frame_sync[1]!=frame_seen),
        .uart_rx(uart_rx),.uart_tx(uart_tx),.descriptor_address(descriptor_address),
        .descriptor_data(descriptor_data),.renderer_busy(render_busy),.bin_address(bin_address),.bin_data(bin_data),.large_scene(large_scene),
        .background(background),.fog_color(fog_color),.fog_enabled(fog_enabled),.homogeneous_enabled(homogeneous_enabled),.fog_write(fog_write),.fog_shift(fog_shift),.fog_bank(fog_bank),.fog_address(fog_address),.fog_data(fog_data),.texture_write(texture_write),.texture_address(texture_address),
        .texture_data(texture_data),.measured_max(max_cycles),.deadline_error(error_render || pixel_fault_sync[1]),.scanline_clipped(clipped_render));
    renderer draw (

        .clk(render_clk),.reset(reset_render),.line_start(line_start),.line_y(job_y),
        .background(background),.fog_color(fog_color),.fog_enabled(fog_enabled),.homogeneous_enabled(homogeneous_enabled),.fog_write(fog_write),.fog_shift(fog_shift),.fog_bank(fog_bank),.fog_address(fog_address),.fog_data(fog_data),.descriptor_address(descriptor_address),.descriptor(descriptor_data),.descriptor_read(descriptor_read),.bin_read(bin_read),
        .bin_address(bin_address),.bin_data(bin_data),.large_scene(large_scene),.texture_write(texture_write),
        .texture_address(texture_address),.texture_data(texture_data),
        .busy(render_busy),.done(render_done),.write_valid(write_valid),.write_x(write_x),
        .write_color(write_color),.write_pair(write_pair),.cycles(cycles),.max_cycles(max_cycles),.clipped(line_clipped));
    always @(posedge render_clk) begin
        if (write_valid) begin
            if (job_y[0]) begin
                if (write_pair || !write_x[0]) line1_even[write_x[9:1]] <= write_color;
                if (write_pair || write_x[0]) line1_odd[write_x[9:1]] <= write_color;
            end else begin
                if (write_pair || !write_x[0]) line0_even[write_x[9:1]] <= write_color;
                if (write_pair || write_x[0]) line0_odd[write_x[9:1]] <= write_color;
            end
        end
        if (reset_render) begin
            pixel_fault_sync<=0;
            frame_sync <= 0;
            request_sync <= 0;
            frame_seen <= 0;
            request_seen <= 0;
            ready_toggle <= 0;
            line_start <= 0;
            error_render <= 0;
            clipped_render <= 0;
            job_y <= 0;
            job_generation <= 0;
            ready_y <= 0;
            ready_generation <= 0;
        end else begin
            pixel_fault_sync<={pixel_fault_sync[0],error_pixel};
            frame_sync   <= {frame_sync[0], frame_toggle};
            request_sync <= {request_sync[0], request_toggle};
            frame_seen   <= frame_sync[1];
            line_start   <= 0;
            if (request_sync[1] != request_seen) begin
                request_seen <= request_sync[1];
                if (render_busy || !geometry_ready || line_start) error_render <= 1;
                else begin
                    job_y <= request_y;
                    job_generation <= request_generation;
                    line_start <= 1;
                end
            end
            if (render_done) begin
                ready_y <= job_y;
                ready_generation <= job_generation;
                ready_toggle <= ~ready_toggle;
                if(line_clipped) clipped_render<=1;
                if (cycles >= `VIBE3D_LINE_COMPLETE_LIMIT) error_render <= 1;
            end
        end
    end

    reg [1:0] bank_valid;
    reg [8:0] bank_y[0:1];
    reg bank_generation[0:1];
    reg line_ok, armed;
    reg [15:0] read0_even, read0_odd, read1_even, read1_odd;
    reg bank_d, odd_d, de_d, hs_d, vs_d;
    reg [9:0] sample_x;
    reg [9:0] x_d, y_d;
    wire bank_matches=bank_valid[y[0]] && bank_y[y[0]]==y[8:0] && bank_generation[y[0]]==generation;
    wire [15:0] pixel565=bank_d ? (odd_d ? read1_odd : read1_even) : (odd_d ? read0_odd : read0_even);
    always @(posedge pixel_clk) begin
        if (x < 640) begin
            read0_even <= line0_even[sample_x[9:1]];
            read0_odd  <= line0_odd[sample_x[9:1]];
            read1_even <= line1_even[sample_x[9:1]];
            read1_odd  <= line1_odd[sample_x[9:1]];
        end
        if (reset_pixel) begin
            x <= 0;
            y <= 480;
            frame_toggle <= 0;
            request_toggle <= 0;
            generation <= 0;
            request_y <= 0;
            request_generation <= 0;
            ready_sync <= 0;
            ready_seen <= 0;
            error_sync <= 0;
            error_pixel <= 0;
            bank_valid <= 0;
            line_ok <= 0;
            armed <= 0;
            bank_y[0] <= 0;
            bank_y[1] <= 0;
            bank_generation[0] <= 0;
            bank_generation[1] <= 0;
            de_d <= 0;
            hs_d <= 1;
            vs_d <= 1;
            bank_d <= 0;
            odd_d <= 0;
            sample_x<=0;
            red <= 0;
            green <= 0;
            blue <= 0;
            de <= 0;
            hsync <= 1;
            vsync <= 1;
            x_d <= 0;
            y_d <= 480;
            video_x <= 0;
            video_y <= 480;
        end else begin
            ready_sync <= {ready_sync[0], ready_toggle};
            error_sync <= {error_sync[0], error_render};
            if (ready_sync[1] != ready_seen) begin
                ready_seen <= ready_sync[1];
                bank_valid[ready_y[0]] <= 1;
                bank_y[ready_y[0]] <= ready_y;
                bank_generation[ready_y[0]] <= ready_generation;
            end
            if (x == 799) begin
                x <= 0;
                y <= y == 524 ? 10'd0 : y + 1'b1;
            end else x <= x + 1'b1;
            if (x == 0) begin
                if (y == 480) begin
                    frame_toggle <= ~frame_toggle;
                    generation   <= ~generation;
                end
                if (y == 524 || y < 479) begin
                    request_y <= y == 524 ? 9'd0 : y[8:0] + 1'b1;
                    request_generation <= generation;
                    request_toggle <= ~request_toggle;
                    if (y == 524) armed <= 1;
                end
                if (y < 480) begin
                    line_ok <= bank_matches;
                    bank_valid[y[0]] <= 0;
                    if (armed && !bank_matches) error_pixel <= 1;
                end else line_ok <= 0;
            end
            bank_d <= y[0];
            odd_d <= sample_x[0];
            if(x==799) sample_x<=0;
            else if(x<640) sample_x<=sample_x+1'b1;
            x_d <= x;
            y_d <= y;
            video_x <= x_d;
            video_y <= y_d;
            de_d <= x < 640 && y < 480;
            // Read data and sync are delayed together by two pixel registers.
            hs_d <= !(x >= 656 && x < 752);
            vs_d <= !(y >= 490 && y < 492);
            de <= de_d;
            hsync <= hs_d;
            vsync <= vs_d;
            if (de_d && line_ok) begin
                red   <= {pixel565[15:11], pixel565[15:13]};
                green <= {pixel565[10:5], pixel565[10:9]};
                blue  <= {pixel565[4:0], pixel565[4:2]};
            end else begin
                red   <= 0;
                green <= 0;
                blue  <= 0;
            end
        end
    end
endmodule
