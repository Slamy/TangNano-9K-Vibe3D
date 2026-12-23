`timescale 1ns/1ps
// One exact scanline edge step. State uses Euclidean quotient/remainder;
// setup must supply 0 <= remainder, step_remainder < denominator. A load
// supplies the first covered line, and advance prepares the next one.
module edge_walker (
    input wire clk, reset, load, advance,
    input wire signed [10:0] initial_x,
    input wire [16:0] initial_remainder,
    input wire signed [13:0] delta_x,
    input wire [16:0] delta_remainder, denominator,
    input wire left_edge,
    output wire signed [11:0] bound,
    output reg signed [10:0] x_floor,
    output reg [16:0] remainder,
    output reg signed [13:0] step_x,
    output reg [16:0] step_remainder
);
    wire [17:0] sum = {1'b0,remainder}+{1'b0,step_remainder};
    wire carry = sum >= {1'b0,denominator};
    wire [17:0] corrected = carry ? sum-{1'b0,denominator} : sum;
    wire signed [14:0] next_x = $signed(x_floor)+$signed(step_x)+$signed({14'd0,carry});
    assign bound = $signed({x_floor[10],x_floor}) + $signed({11'd0,(left_edge && remainder!=0)});
    always @(posedge clk) begin
        if(reset) begin x_floor<=0; remainder<=0; step_x<=0; step_remainder<=0; end
        else if(load) begin
            x_floor<=initial_x; remainder<=initial_remainder;
            step_x<=delta_x; step_remainder<=delta_remainder;
        end else if(advance) begin
            x_floor<=next_x[10:0]; remainder<=corrected[16:0];
        end
    end
endmodule
