`timescale 1ns/1ps
// Explicit power-on hold, asynchronous assertion and per-domain release.
module reset_control (
    input wire reference_clk,render_clk,pixel_clk,
    input wire reset_n,video_locked,render_locked,
    output wire reset_render,reset_pixel,
    output reg reset_serializer=1'b1
);
    wire clock_fault=!reset_n || !video_locked || !render_locked;
    (* async_reg="true" *) reg [2:0] reference_reset=3'b111;
    reg [7:0] hold_count=0;
    reg startup_ready=0;
    always @(posedge reference_clk or posedge clock_fault)
        if(clock_fault) reference_reset<=3'b111;
        else reference_reset<={reference_reset[1:0],1'b0};
    always @(posedge reference_clk) begin
        if(reference_reset[2]) begin hold_count<=0;startup_ready<=0;end
        else if(!startup_ready) begin
            hold_count<=hold_count+1'b1;
            if(&hold_count) startup_ready<=1;
        end
    end
    // A single registered ready bit avoids a counter-decode glitch releasing
    // reset early. At 27 MHz the hold is approximately 9.6 microseconds.
    wire reset_async=clock_fault || reference_reset[2] || !startup_ready;
    (* async_reg="true" *) reg [2:0] rf=3'b111,rp=3'b111;
    always @(posedge render_clk or posedge reset_async)
        if(reset_async) rf<=3'b111;
        else rf<={rf[1:0],1'b0};
    always @(posedge pixel_clk or posedge reset_async)
        if(reset_async) rp<=3'b111;
        else rp<={rp[1:0],1'b0};
    assign reset_render=rf[2];
    assign reset_pixel=rp[2];
    // Keep the serializer reset off the high-fanout core reset net. Its local
    // release register must meet recovery at both 126 MHz clock edges.
    always @(posedge pixel_clk or posedge reset_pixel)
        if(reset_pixel) reset_serializer<=1;
        else reset_serializer<=0;
endmodule
