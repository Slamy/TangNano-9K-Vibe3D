`timescale 1ns/1ps
// Isolated mapper/register/RAM test. Full-chip timing is checked by full.tcl.
module timing_top(input wire clk,reset_n,output reg [31:0] checksum);
    reg [10:0] address=0;
    reg [1:0] phase=0;
    reg [31:0] pattern=32'h5abcbceb;
    wire [31:0] value;
    wire [8:0] map_row;
    wire [1:0] map_bank;
    wire [3:0] map_lane;
    reg [8:0] row;
    reg [1:0] bank;
    reg [3:0] lane;
    reg write_enable;
    reg [31:0] write_data;
    descriptor_address_map mapper(.address(address),.row(map_row),.bank(map_bank),.lane(map_lane));
    always @(posedge clk) begin
        row<=map_row;bank<=map_bank;lane<=map_lane;
        write_enable<=reset_n && phase==0;write_data<=pattern;
        if(!reset_n) begin address<=0;phase<=0;pattern<=32'h5abcbceb;checksum<=0;end
        else begin
            address<=address==1727 ? 0 : address+1'b1;
            phase<=phase==2 ? 0 : phase+1'b1;
            pattern<={pattern[30:0],pattern[31]^pattern[21]^pattern[1]^pattern[0]};
            checksum<=checksum^value;
        end
    end
    descriptor_ram ram(.clk(clk),.reset(!reset_n),.read_row(row),.read_bank(bank),.read_lane(lane),
        .write_start_row(row),.write_start_bank(bank),.write_start_lane(lane),
        .write_enable(write_enable),.write_data(write_data),.read_data(value));
endmodule
