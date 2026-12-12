`timescale 1ns / 1ps
module tmds_encoder (
    input wire clk,
    reset,
    de,
    input wire [7:0] data,
    input wire [1:0] control,
    output reg [9:0] symbol
);
    reg [8:0] qm;
    reg [3:0] ones, qm_ones;
    reg signed [5:0] balance, disparity;
    reg use_xnor;
    integer i;
    always_comb begin
        qm = 0;
        ones = 0;
        qm_ones = 0;
        for (i = 0; i < 8; i = i + 1) ones = ones + {3'b0, data[i]};
        use_xnor = (ones > 4) || (ones == 4 && !data[0]);
        qm[0] = data[0];
        for (i = 1; i < 8; i = i + 1) qm[i] = qm[i-1] ^ data[i] ^ use_xnor;
        qm[8] = !use_xnor;
        for (i = 0; i < 8; i = i + 1) qm_ones = qm_ones + {3'b0, qm[i]};
        balance = $signed({1'b0, qm_ones, 1'b0}) - 6'sd8;
    end
    always @(posedge clk) begin
        if (reset) begin
            symbol <= 10'b1101010100;
            disparity <= 0;
        end else if (!de) begin
            disparity <= 0;
            case (control)
                0: symbol <= 10'b1101010100;
                1: symbol <= 10'b0010101011;
                2: symbol <= 10'b0101010100;
                3: symbol <= 10'b1010101011;
            endcase
        end else if (disparity == 0 || balance == 0) begin
            symbol <= {~qm[8], qm[8], qm[8] ? qm[7:0] : ~qm[7:0]};
            disparity <= disparity + (qm[8] ? balance : -balance);
        end else if ((disparity > 0 && balance > 0) || (disparity < 0 && balance < 0)) begin
            symbol <= {1'b1, qm[8], ~qm[7:0]};
            disparity <= disparity + (qm[8] ? 6'sd2 : 6'sd0) - balance;
        end else begin
            symbol <= {1'b0, qm[8], qm[7:0]};
            disparity <= disparity + balance - (qm[8] ? 6'sd0 : 6'sd2);
        end
    end
endmodule
