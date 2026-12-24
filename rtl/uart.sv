`timescale 1ns/1ps
module uart #(parameter CLOCK_HZ=63000000, BAUD=3000000) (
    input wire clk, reset, rx,
    output reg tx,
    output reg [7:0] rx_data,
    output reg rx_valid, rx_error,
    input wire [7:0] tx_data,
    input wire tx_valid,
    output wire tx_ready
);
    localparam BIT_CLOCKS=(CLOCK_HZ+BAUD/2)/BAUD;
    (* async_reg="true" *) reg [1:0] rx_sync;
    localparam COUNT_WIDTH=$clog2(BIT_CLOCKS);
    reg [COUNT_WIDTH-1:0] rx_count, tx_count;
    reg [3:0] rx_bit, tx_bits;
    reg [7:0] rx_shift;
    reg [9:0] tx_shift;
    reg receiving;
    // At 63 MHz, 4 Mbaud is 15.75 clocks/bit. Use three 16-clock
    // periods and one 15-clock period. Integral-rate builds are unchanged.
    localparam FRACTIONAL_4M=(CLOCK_HZ==63000000 && BAUD==4000000);
    reg [1:0] rx_phase,tx_phase;
    wire [COUNT_WIDTH-1:0] rx_reload=FRACTIONAL_4M && rx_phase==3 ? 14 : BIT_CLOCKS-1;
    wire [COUNT_WIDTH-1:0] tx_reload=FRACTIONAL_4M && tx_phase==3 ? 14 : BIT_CLOCKS-1;
    assign tx_ready=tx_bits==0;
    always @(posedge clk) begin
        if(reset) begin
            rx_sync<=3; receiving<=0; rx_count<=0; rx_bit<=0; rx_shift<=0;
            rx_valid<=0; rx_error<=0; rx_data<=0; rx_phase<=0; tx_phase<=0;
            tx<=1; tx_count<=0; tx_bits<=0; tx_shift<=10'h3ff;
        end else begin
            rx_sync<={rx_sync[0],rx}; rx_valid<=0; rx_error<=0;
            if(!receiving) begin
                if(!rx_sync[1]) begin receiving<=1; rx_bit<=0; rx_count<=BIT_CLOCKS/2-1; rx_phase<=0; end
            end else if(rx_count!=0) rx_count<=rx_count-1'b1;
            else begin
                rx_count<=rx_reload;
                if(FRACTIONAL_4M) rx_phase<=rx_phase+1'b1;
                if(rx_bit==0) begin
                    if(rx_sync[1]) receiving<=0;
                    else rx_bit<=1;
                end else if(rx_bit<=8) begin rx_shift[rx_bit-1]<=rx_sync[1]; rx_bit<=rx_bit+1'b1; end
                else begin
                    receiving<=0;
                    if(rx_sync[1]) begin rx_data<=rx_shift; rx_valid<=1; end
                    else rx_error<=1;
                end
            end
            if(tx_ready) begin
                if(tx_valid) begin
                    tx_shift<={1'b1,tx_data,1'b0}; tx<=0;
                    tx_count<=BIT_CLOCKS-1; tx_phase<=1; tx_bits<=10;
                end
            end else if(tx_count!=0) tx_count<=tx_count-1'b1;
            else begin
                tx_count<=tx_reload; if(FRACTIONAL_4M) tx_phase<=tx_phase+1'b1; tx_shift<={1'b1,tx_shift[9:1]};
                tx<=tx_shift[1]; tx_bits<=tx_bits-1'b1;
            end
        end
    end
endmodule
