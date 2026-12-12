`timescale 1ns / 1ps
// Minimal RGB HDMI transmitter for CTA VIC 3. One AVI InfoFrame per frame
// identifies 720x480 as 16:9; no audio, pixel repetition, or HDCP is emitted.
module hdmi_tx (
    input wire clk,
    reset,
    de,
    input wire [7:0] red,
    green,
    blue,
    input wire hsync,
    vsync,
    input wire [9:0] x,
    y,
    output wire [9:0] blue_word,
    green_word,
    red_word
);
    function automatic [7:0] bch(input [55:0] data, input integer bits);
        reg [7:0] parity;
        integer i;
        begin
            parity = 0;
            for (i = 0; i < 56; i = i + 1)
            if (i < bits) parity = (parity >> 1) ^ ((parity[0] ^ data[i]) ? 8'h83 : 8'h00);
            bch = parity;
        end
    endfunction
    // AVI v2, length 13: RGB, underscan, active format = picture format,
    // picture aspect 16:9, full RGB range, VIC 3, no pixel repetition.
    // PB0=0x2a makes HB0+HB1+HB2+PB0..PB13 zero modulo 256.
    localparam [23:0] AVI_HEADER = 24'h0d0282;
    localparam [55:0] AVI_SUB0 = 56'h0000030828122a;
    localparam [31:0] HEADER_CODEWORD = {bch({32'b0, AVI_HEADER}, 24), AVI_HEADER};
    localparam [63:0] SUB0_CODEWORD = {bch(AVI_SUB0, 56), AVI_SUB0};
    // The remaining three seven-byte subpackets and their parity are zero.
    function automatic [9:0] terc4(input [3:0] nibble);
        begin
            case (nibble)
                0:  terc4 = 10'b1010011100;
                1:  terc4 = 10'b1001100011;
                2:  terc4 = 10'b1011100100;
                3:  terc4 = 10'b1011100010;
                4:  terc4 = 10'b0101110001;
                5:  terc4 = 10'b0100011110;
                6:  terc4 = 10'b0110001110;
                7:  terc4 = 10'b0100111100;
                8:  terc4 = 10'b1011001100;
                9:  terc4 = 10'b0100111001;
                10: terc4 = 10'b0110011100;
                11: terc4 = 10'b1011000110;
                12: terc4 = 10'b1010001110;
                13: terc4 = 10'b1001110001;
                14: terc4 = 10'b0101100011;
                15: terc4 = 10'b1011000011;
            endcase
        end
    endfunction
    wire next_active_line = (y < 479 || y == 524);
    wire video_preamble = next_active_line && x >= 848 && x < 856;
    wire video_guard = next_active_line && x >= 856;
    // A single packet in vertical blank: 8 preamble + 2 guard + 32 payload
    // + 2 guard clocks. Both sync signals remain encoded in channel zero.
    wire island_preamble = y == 480 && x >= 800 && x < 808;
    wire island_guard = y == 480 && ((x >= 808 && x < 810) || (x >= 842 && x < 844));
    wire island_payload = y == 480 && x >= 810 && x < 842;
    wire [4:0] packet_index = x[4:0] - 5'd10;  // (x-810) modulo 32
    wire [5:0] sub_bit0 = {packet_index, 1'b0}, sub_bit1 = {packet_index, 1'b1};
    wire [9:0] encoded_blue, encoded_green, encoded_red;
    tmds_encoder b (
        .clk(clk),
        .reset(reset),
        .de(de),
        .data(blue),
        .control({vsync, hsync}),
        .symbol(encoded_blue)
    );
    tmds_encoder g (
        .clk(clk),
        .reset(reset),
        .de(de),
        .data(green),
        .control({1'b0, video_preamble || island_preamble}),
        .symbol(encoded_green)
    );
    tmds_encoder r (
        .clk(clk),
        .reset(reset),
        .de(de),
        .data(red),
        .control({1'b0, island_preamble}),
        .symbol(encoded_red)
    );
    reg [1:0] mode;
    reg [9:0] aux_blue, aux_green, aux_red;
    always @(posedge clk) begin
        if (reset) begin
            mode <= 0;
            aux_blue <= 0;
            aux_green <= 0;
            aux_red <= 0;
        end else begin
            mode <= island_guard ? 2'd2 : island_payload ? 2'd3 : video_guard ? 2'd1 : 2'd0;
            aux_blue <= terc4(
                island_guard ? {2'b11,vsync,hsync} :
                {1'b1,HEADER_CODEWORD[packet_index],vsync,hsync}
            );
            aux_green <= terc4({3'b0, SUB0_CODEWORD[sub_bit0]});
            aux_red <= terc4({3'b0, SUB0_CODEWORD[sub_bit1]});
        end
    end
    // Mode and auxiliary symbols have the same latency as the video encoders.
    assign blue_word=mode==1 ? 10'b1011001100 : mode==2 || mode==3 ? aux_blue : encoded_blue;
    assign green_word=mode==1 || mode==2 ? 10'b0100110011 : mode==3 ? aux_green : encoded_green;
    assign red_word=mode==1 ? 10'b1011001100 : mode==2 ? 10'b0100110011 : mode==3 ? aux_red : encoded_red;
endmodule
