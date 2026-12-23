`timescale 1ns/1ps
module dsp_unit;
    reg clk=0,reset=1,enable=0;
    reg signed [47:0] product=0;
    reg signed [31:0] origin=0;
    wire signed [47:0] actual,reference;
    reg [31:0] random_state=32'h328d71a9;
    GSR GSR(.GSRI(1'b1));
    always #5 clk=~clk;
    edge_estimate #(.HARDWARE(1)) hardware(.clk(clk),.reset(reset),.enable(enable),.product(product),.origin(origin),.value(actual));
    edge_estimate #(.HARDWARE(0)) model(.clk(clk),.reset(reset),.enable(enable),.product(product),.origin(origin),.value(reference));
    initial begin
        repeat(3) @(negedge clk);
        reset=0;
        for(integer i=0;i<10000;i=i+1) begin
            random_state=random_state^(random_state<<13);
            random_state=random_state^(random_state>>17);
            random_state=random_state^(random_state<<5);
            enable=random_state[9:8]!=0;
            product={random_state[15:0],random_state};origin={random_state[15:0],random_state[31:16]};
            @(negedge clk);
            if(actual!==reference) $fatal(1,"DSP mismatch: %h expected %h",actual,reference);
            reset=(i%997==0);
        end
        $display("PASS Gowin ALU54D registered signed sum: 10000 clocks, stalls, resets and wraparound");
        $finish;
    end
endmodule
