`include "rtl/render_config.svh"
`timescale 1ns / 1ps
module top #(parameter UART_BAUD=3000000) (
    input wire clk,
    reset_n,
    input wire uart_rx,
    output wire uart_tx,
    output wire [3:0] hdmi_p,
    hdmi_n,
    output wire [5:0] led_n
);
    wire fast_clk, render_clk, pixel_clk, locked;
    // 25.2 MHz pixels and 126 MHz DDR serialization for VGA.
    rPLL #(
        .FCLKIN("27"),
        .IDIV_SEL(2),
        .FBDIV_SEL(13),
        .ODIV_SEL(4),
        .DYN_IDIV_SEL("false"),
        .DYN_FBDIV_SEL("false"),
        .DYN_ODIV_SEL("false"),
        .PSDA_SEL("0000"),
        .DUTYDA_SEL("1000"),
        .DYN_DA_EN("false"),
        .CLKOUT_FT_DIR(1'b1),
        .CLKOUTP_FT_DIR(1'b1),
        .CLKOUT_DLY_STEP(0),
        .CLKOUTP_DLY_STEP(0),
        .CLKFB_SEL("internal"),
        .CLKOUT_BYPASS("false"),
        .CLKOUTP_BYPASS("false"),
        .CLKOUTD_BYPASS("false"),
        .DYN_SDIV_SEL(2),
        .CLKOUTD_SRC("CLKOUT"),
        .CLKOUTD3_SRC("CLKOUT"),
        .DEVICE("GW1NR-9C")
    ) pll (
        .CLKIN(clk),
        .CLKOUT(fast_clk),
        .LOCK(locked),
        .CLKOUTP(),
        .CLKOUTD(),
        .CLKOUTD3(),
        .RESET(!reset_n),
        .RESET_P(1'b0),
        .CLKFB(1'b0),
        .FBDSEL(6'b0),
        .IDSEL(6'b0),
        .ODSEL(6'b0),
        .PSDA(4'b0),
        .DUTYDA(4'b0),
        .FDLY(4'b0)
    );
    wire render_locked;
    rPLL #(
        .FCLKIN("27"),
        .IDIV_SEL(2),
        .FBDIV_SEL(6),
        .ODIV_SEL(8),
        .DYN_IDIV_SEL("false"),
        .DYN_FBDIV_SEL("false"),
        .DYN_ODIV_SEL("false"),
        .PSDA_SEL("0000"),
        .DUTYDA_SEL("1000"),
        .DYN_DA_EN("false"),
        .CLKOUT_FT_DIR(1'b1),
        .CLKOUTP_FT_DIR(1'b1),
        .CLKOUT_DLY_STEP(0),
        .CLKOUTP_DLY_STEP(0),
        .CLKFB_SEL("internal"),
        .CLKOUT_BYPASS("false"),
        .CLKOUTP_BYPASS("false"),
        .CLKOUTD_BYPASS("false"),
        .DYN_SDIV_SEL(2),
        .CLKOUTD_SRC("CLKOUT"),
        .CLKOUTD3_SRC("CLKOUT"),
        .DEVICE("GW1NR-9C")
    ) render_pll (
        .CLKIN(clk),
        .CLKOUT(render_clk),
        .LOCK(render_locked),
        .CLKOUTP(),
        .CLKOUTD(),
        .CLKOUTD3(),
        .RESET(!reset_n),
        .RESET_P(1'b0),
        .CLKFB(1'b0),
        .FBDSEL(6'b0),
        .IDSEL(6'b0),
        .ODSEL(6'b0),
        .PSDA(4'b0),
        .DUTYDA(4'b0),
        .FDLY(4'b0)
    );
    CLKDIV #(
        .DIV_MODE("5"),
        .GSREN("false")
    ) div5 (
        .HCLKIN(fast_clk),
        .CLKOUT(pixel_clk),
        .RESETN(locked && reset_n),
        .CALIB (1'b1)
    );
    wire reset_render,reset_pixel,reset_serializer;
    reset_control startup (.reference_clk(clk),.render_clk(render_clk),.pixel_clk(pixel_clk),
        .reset_n(reset_n),.video_locked(locked),.render_locked(render_locked),
        .reset_render(reset_render),.reset_pixel(reset_pixel),.reset_serializer(reset_serializer));
    wire [7:0] r, g, b;
    wire de, hs, vs, ready, error;
    wire [9:0] video_x, video_y;
    video_core #(.UART_BAUD(UART_BAUD)) core (
        .uart_rx(uart_rx), .uart_tx(uart_tx),
        .render_clk(render_clk),
        .pixel_clk(pixel_clk),
        .reset_render(reset_render),
        .reset_pixel(reset_pixel),
        .red(r),
        .green(g),
        .blue(b),
        .de(de),
        .hsync(hs),
        .vsync(vs),
        .x(),
        .y(),
        .video_x(video_x),
        .video_y(video_y),
        .geometry_ready(ready),
        .deadline_error(error),
        .max_cycles()
    );
    wire [9:0] words[0:3];
    hdmi_tx tx (
        .clk(pixel_clk),
        .reset(reset_pixel),
        .de(de),
        .red(r),
        .green(g),
        .blue(b),
        .hsync(hs),
        .vsync(vs),
        .x(video_x),
        .y(video_y),
        .blue_word(words[0]),
        .green_word(words[1]),
        .red_word(words[2])
    );
    assign words[3] = 10'b0000011111;
    genvar c;
    generate
        for (c = 0; c < 4; c = c + 1) begin : lanes
            wire serial;
            OSER10 #(
                .GSREN("false"),
                .LSREN("true")
            ) serializer (
                .Q(serial),
                .D0(words[c][0]),
                .D1(words[c][1]),
                .D2(words[c][2]),
                .D3(words[c][3]),
                .D4(words[c][4]),
                .D5(words[c][5]),
                .D6(words[c][6]),
                .D7(words[c][7]),
                .D8(words[c][8]),
                .D9(words[c][9]),
                .PCLK(pixel_clk),
                .FCLK(fast_clk),
                .RESET(reset_serializer)
            );
            ELVDS_OBUF differential (
                .I (serial),
                .O (hdmi_p[c]),
                .OB(hdmi_n[c])
            );
        end
    endgenerate
    reg [23:0] heartbeat;
    always @(posedge pixel_clk)
        if (reset_pixel) heartbeat <= 0;
        else heartbeat <= heartbeat + 1'b1;
    assign led_n = {3'b111, ~heartbeat[23], ~error, ~ready};
endmodule
