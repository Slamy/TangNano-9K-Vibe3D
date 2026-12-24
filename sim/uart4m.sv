`timescale 1ps/1ps
module uart4m;
reg clk=0, reset=1, rx=1, tx_valid=0; reg [7:0] tx_data=0; wire tx,ready,rv,re; wire [7:0] data;
always #7936.508 clk=~clk;
uart #(.BAUD(4000000)) dut(.clk,.reset,.rx,.tx,.rx_data(data),.rx_valid(rv),.rx_error(re),.tx_data,.tx_valid,.tx_ready(ready));
integer received=0; integer expected=0;
always @(posedge clk) begin
 if(re) $fatal(1,"RX framing error");
 if(rv) begin if(data!==(expected & 255)) $fatal(1,"RX mismatch %d %d",data,expected); expected=expected+1; received=received+1; end
end
task send(input [7:0] value); integer j; begin rx=0; #250000; for(j=0;j<8;j=j+1) begin rx=value[j]; #250000; end rx=1; #250000; end endtask
task check_tx(input [7:0] value); integer j; reg [7:0] got; begin
 @(negedge clk); tx_data=value; tx_valid=1; @(negedge clk); tx_valid=0;
 #125000; if(tx!==0) $fatal(1,"start bit");
 for(j=0;j<8;j=j+1) begin #250000; got[j]=tx; end
 #250000; if(tx!==1 || got!==value) $fatal(1,"TX mismatch got %h expected %h",got,value);
 wait(ready); end endtask
integer i;
initial begin #100000; reset=0; #100000; fork
 begin for(i=0;i<256;i=i+1) send(i); end
 begin for(integer k=0;k<256;k=k+1) check_tx(k); end
 join
 #500000; if(received!=256) $fatal(1,"RX count %d",received);
 $display("PASS 4 Mbaud 256-byte concurrent RX/TX with independently timed 250ns bits"); $finish;
end
endmodule
