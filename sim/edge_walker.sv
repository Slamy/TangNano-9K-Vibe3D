`timescale 1ns/1ps
module edge_walker_test;
 reg clk=0; always #5 clk=~clk;
 reg reset=1,load=0,advance=0,left_edge=0;
 reg signed [10:0] initial_x=0;
 reg [16:0] initial_remainder=0,delta_remainder=0,denominator=0;
 reg signed [13:0] delta_x=0;
 wire signed [11:0] bound;
 wire signed [10:0] x_floor;
 wire [16:0] remainder,step_remainder;
 wire signed [13:0] step_x;
 edge_walker dut(.*);
 integer f,n,x,r,dx,dr,d,left,expect_x,expect_r,expect_bound;
 initial begin
  f=$fopen("build/edge-vectors.txt","r"); if(!f) $fatal(1,"missing edge vectors");
  repeat(2) @(negedge clk); reset=0;
  while(!$feof(f)) begin
   n=$fscanf(f,"%d %d %d %d %d %d %d %d %d\n",x,r,dx,dr,d,left,expect_x,expect_r,expect_bound);
   if(n==9) begin
    @(negedge clk); initial_x=x; initial_remainder=r; delta_x=dx; delta_remainder=dr; denominator=d; left_edge=left; load=1; advance=0;
    @(negedge clk); load=0; advance=1;
    @(negedge clk); advance=0;
    if($signed(x_floor)!==expect_x || remainder!==expect_r || $signed(bound)!==expect_bound)
     $fatal(1,"edge mismatch got %0d %0d %0d expected %0d %0d %0d",$signed(x_floor),remainder,$signed(bound),expect_x,expect_r,expect_bound);
   end
  end
  $display("PASS incremental edge walker RTL"); $finish;
 end
endmodule
