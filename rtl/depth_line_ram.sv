`timescale 1ns/1ps
// GW1NR-9C supports true dual-port BSRAM, but not byte write enables.
// Clear uses both ports for distinct full 18-bit words. Rasterization uses
// port A to write completed fragments and port B for one-clock depth reads.
module depth_line_ram #(
`ifdef VIBE3D_RAM_MODEL
    parameter HARDWARE=1
`elsif VERILATOR
    parameter HARDWARE=0
`else
    parameter HARDWARE=1
`endif
) (
    input wire clk,clear,
    input wire [8:0] clear_pair,
    input wire write_enable,read_enable,
    input wire [9:0] write_address,read_address,
    input wire [17:0] write_data,
    output wire [17:0] read_data
);
    wire [9:0] address_a=clear ? {clear_pair,1'b0} : write_address;
    wire [9:0] address_b=clear ? {clear_pair,1'b1} : read_address;
    generate if(HARDWARE) begin: native
        DPX9B #(.BIT_WIDTH_0(18),.BIT_WIDTH_1(18),
            .READ_MODE0(0),.READ_MODE1(0),.WRITE_MODE0(0),.WRITE_MODE1(0)) memory (
            .CLKA(clk),.CLKB(clk),.CEA(clear || write_enable),.CEB(clear || read_enable),
            .OCEA(1'b0),.OCEB(1'b0),.RESETA(1'b0),.RESETB(1'b0),
            .BLKSELA(3'd0),.BLKSELB(3'd0),.WREA(1'b1),.WREB(clear),
            // Both byte lanes permanently enabled: no partial writes.
            .ADA({address_a,4'b0011}),.ADB({address_b,4'b0011}),
            .DIA(clear ? 18'd0 : write_data),.DIB(18'd0),.DOA(),.DOB(read_data));
    end else begin: behavioral
        reg [17:0] memory[0:1023];
        reg [17:0] value;
        always @(posedge clk) begin
            if(clear || write_enable) memory[address_a]<=clear ? 18'd0 : write_data;
            if(clear) memory[address_b]<=0;
            else if(read_enable) value<=memory[address_b];
        end
        assign read_data=value;
    end endgenerate
endmodule
