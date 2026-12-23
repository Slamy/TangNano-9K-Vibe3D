`timescale 1ns/1ps
// Keep the registered edge estimate in a DSP even though only its low 37
// bits are needed. Narrow inference otherwise moves this sum into carry logic.
module edge_estimate #(
`ifdef VIBE3D_DSP_MODEL
    parameter HARDWARE=1
`elsif VERILATOR
    parameter HARDWARE=0
`else
    parameter HARDWARE=1
`endif
)(
    input wire clk,reset,enable,
    input wire signed [47:0] product,
    input wire signed [31:0] origin,
    output wire signed [47:0] value
);
    generate if(HARDWARE) begin: dsp
        wire [53:0] result;
        ALU54D #(.AREG(0),.BREG(0),.ASIGN_REG(0),.BSIGN_REG(0),
            .ACCLOAD_REG(0),.OUT_REG(1),.B_ADD_SUB(0),.C_ADD_SUB(0),
            .ALUD_MODE(0),.ALU_RESET_MODE("SYNC")) adder (
            .CLK(clk),.CE(enable),.RESET(reset),
            .A({{6{product[47]}},product}),.B({{22{origin[31]}},origin}),.CASI(55'd0),
            .ASIGN(1'b1),.BSIGN(1'b1),.ACCLOAD(1'b0),.DOUT(result),.CASO());
        assign value=result[47:0];
    end else begin: behavioral
        reg signed [47:0] result;
        always @(posedge clk) begin
            if(reset) result<=0;
            else if(enable) result<=product+origin;
        end
        assign value=result;
    end endgenerate
endmodule
