`timescale 1ns/1ps
module dither_unit;
    reg clk=0,reset=1,clear=0,valid=0;
    always #5 clk=~clk;
    reg [9:0] clear_x=0,x=0;
    reg [1:0] y_low=0;
    reg [2:0] face=0;
    reg solid=1,gouraud=0,vertex_color=1,wrap_uv=0,texture_write=0;
    reg [15:0] base_color=16'hffff,background=0,texture_address=0,texture_data=0;
    reg [7:0] light_gain=128,pixel_light=0,pixel_blue=0;
    reg [20:0] wrap_region=0;
    reg signed [31:0] q=0,uq=0,vq=0;
    wire write_valid;
    wire [9:0] write_x;
    wire [15:0] write_color;
    wire fog_enabled=0,fog_color_enabled=0,fog_write=0,fog_bank=0;
    wire [3:0] fog_shift=0;
    wire [5:0] fog_address=0; wire [7:0] fog_data=0;
    fragments dut(.*);
    integer which=0,writes=0,r_sum=0,g_sum=0,b_sum=0;
    integer ranks[0:15]='{0,8,2,10,12,4,14,6,3,11,1,9,15,7,13,5};
    integer rank,r,g,b;
    reg checking=0;
    always @(negedge clk) if(checking && write_valid) begin
        rank=ranks[y_low*4+write_x];
        case(which)
            0: begin r=4+(rank<2);g=16+(rank<4);b=2+(rank<2);end
            1: begin r=31;g=63;b=31;end
            2: begin r=0;g=0;b=0;end
            3: begin r=15+(rank<8);g=31+(rank<8);b=15+(rank<8);end
            default: $fatal(1,"keyed black/fraction wrote colour or depth");
        endcase
        if(write_color!==((r<<11)|(g<<5)|b))
            $fatal(1,"dither phase: case %0d x %0d y %0d got %h expected %h",which,write_x,y_low,write_color,(r<<11)|(g<<5)|b);
        writes=writes+1;r_sum=r_sum+r;g_sum=g_sum+g;b_sum=b_sum+b;
    end
    task automatic run_case(input integer n);
        which=n;writes=0;r_sum=0;g_sum=0;b_sum=0;
        vertex_color=n!=3;light_gain=n==3 ? 64 : 128;
        face=n>=4 ? 4 : 0;
        uq=n==1 ? (248<<22) : ((n==4 ? 1 : (n==0 ? 33 : 0))<<22);
        vq=n==1 ? (252<<22) : ((n==0 ? 65 : 0)<<22);
        pixel_blue=n==1 ? 248 : (n==0 ? 17 : 0);
        for(integer row=0;row<4;row=row+1) begin
            @(negedge clk);checking=0;y_low=row;clear=1;clear_x=0;
            @(negedge clk);clear_x=2;
            @(negedge clk);clear=0;checking=1;
            for(integer col=0;col<4;col=col+1) begin
                x=col;q=20000<<12;valid=1;
                @(negedge clk);
            end
            valid=0;
            repeat(14) @(negedge clk);
        end
        if(writes!=(n>=4 ? 0 : 16)) $fatal(1,"dither write count case %0d: %0d",n,writes);
        if(n==0 && (r_sum!=66 || g_sum!=260 || b_sum!=34)) $fatal(1,"dither changed average brightness");
        if(n==3 && (r_sum!=248 || g_sum!=504 || b_sum!=248)) $fatal(1,"lit dither average brightness");
        checking=0;
    endtask
    initial begin
        repeat(4) @(negedge clk);reset=0;
        for(integer n=0;n<6;n=n+1) run_case(n);
        $display("PASS dither XY alignment, fractional RGB, lighting, mean brightness, black/white endpoints and pre-dither keying");
        $finish;
    end
endmodule
