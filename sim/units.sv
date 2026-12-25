`timescale 1ns/1ps
module units;
    reg clk=0;
    always #5 clk=~clk;
    reg reset=1, start=0;
    reg signed [63:0] numerator,denominator;
    wire busy,done;
    wire signed [63:0] quotient,remainder;
    divider d(.*);
    wire signed [63:0] quotient32,remainder32,quotient53,remainder53,quotient29,remainder29;
    divider #(.DIVISOR_WIDTH(32),.NUMERATOR_WIDTH(32)) d32(
        .clk(clk),.reset(reset),.start(start),.numerator(numerator),.denominator(denominator),
        .busy(),.done(),.quotient(quotient32),.remainder(remainder32));
    divider #(.DIVISOR_WIDTH(32),.NUMERATOR_WIDTH(53)) d53(
        .clk(clk),.reset(reset),.start(start),.numerator(numerator),.denominator(denominator),
        .busy(),.done(),.quotient(quotient53),.remainder(remainder53));
    divider #(.DIVISOR_WIDTH(17),.NUMERATOR_WIDTH(29)) d29(
        .clk(clk),.reset(reset),.start(start),.numerator(numerator),.denominator(denominator),
        .busy(),.done(),.quotient(quotient29),.remainder(remainder29));
    wire signed [63:0] quotient_bound,remainder_bound;
    divider #(.DIVISOR_WIDTH(17),.NUMERATOR_WIDTH(29),.QUOTIENT_BITS(10)) dbound(
        .clk(clk),.reset(reset),.start(start),.numerator(numerator),.denominator(denominator),
        .busy(),.done(),.quotient(quotient_bound),.remainder(remainder_bound));
    task automatic check_div(input signed [63:0] n,v);
        begin
            @(negedge clk); numerator=n; denominator=v; start=1;
            @(negedge clk); start=0; numerator=64'h5a5a; denominator=7;
            wait(done); #1;
            if(quotient!==n/v || remainder!==n%v) $fatal(1,"divider %d / %d",n,v);
            if(n>=-64'sh10000000 && n<=64'shfffffff && v>=-131071 && v<=131071)
                begin
                    if(quotient29!==n/v || remainder29!==n%v) $fatal(1,"29/17-bit divider %d / %d",n,v);
                    if(n/v>=1024 || n/v<=-1024) begin
                        if(quotient_bound!==(n/v<0 ? -64'sd1024 : 64'sd1024)) $fatal(1,"bounded divider saturation");
                    end else if(quotient_bound!==n/v || remainder_bound!==n%v) $fatal(1,"bounded divider exact result");
                end
            if(n>=-64'sh80000000 && n<=64'sh7fffffff && v>=-64'sh80000000 && v<=64'sh7fffffff)
                if(quotient32!==n/v || remainder32!==n%v) $fatal(1,"32-bit divider %d / %d",n,v);
            if(n>=-64'sh10000000000000 && n<=64'shfffffffffffff && v>=-64'sh80000000 && v<=64'sh7fffffff)
                if(quotient53!==n/v || remainder53!==n%v) $fatal(1,"53-bit divider %d / %d",n,v);
        end
    endtask

    reg texture_write=0;
    reg [15:0] texture_address=0;
    reg [15:0] texture_data=0;
    reg clear=0, valid=0;
    reg [9:0] clear_x=0,x=0;
    reg [2:0] face=0;
    reg solid=0,gouraud=0,vertex_color=0;
    reg [7:0] pixel_light=128,pixel_blue=0;
    reg [1:0] y_low=0;
    reg wrap_uv=0;
    reg [20:0] wrap_region=0;
    reg [15:0] base_color=16'hffff,background=0;
    reg [7:0] light_gain=128;
    reg signed [31:0] q=0,uq=0,vq=0;
    wire write_valid;
    wire [9:0] write_x;
    wire [15:0] write_color;
    wire fog_enabled=0,fog_color_enabled=0,fog_write=0,fog_bank=0;
    wire [3:0] fog_shift=0;
    wire [5:0] fog_address=0; wire [7:0] fog_data=0;
    fragments #(.DITHER(0)) f(.*);
    integer writes=0;
    always @(posedge clk) if(write_valid) begin
        if(write_x>=256 || ^write_color===1'bx) $fatal(1,"invalid shader write");
        // Powers of two make u=1/2, v=1/4 exactly representable. Midpoint
        // reciprocal lookup samples just below texel (64,40), at (63,39).
        if(write_x>=202 && write_x<218 && write_color!==16'h1dbc)
            $fatal(1,"perspective normalization at x=%d: %h",write_x,write_color);
        if(write_x>=225 && write_x<241) begin
            if(write_color!==((((31*((write_x-225)*8))>>7)<<11)|(((63*((write_x-225)*8))>>7)<<5)|((31*((write_x-225)*8))>>7)))
                $fatal(1,"Gouraud pixel gain alignment at x=%d: %h",write_x,write_color);
        end
        if(write_x>=241 && write_x<=244 && write_color!==16'h320c)
            $fatal(1,"wrapped UV sample at x=%d: %h",write_x,write_color);
        writes=writes+1;
    end
    task automatic fragment(input integer depth_value, address);
        begin
            @(negedge clk); q=depth_value<<12; uq=depth_value<<11; vq=depth_value<<10; x=address; valid=1;
            @(negedge clk); valid=0;
            repeat(12) @(negedge clk);
        end
    endtask

    reg de=0;
    reg [7:0] data=0;
    reg [1:0] control=0;
    wire [9:0] symbol;
    tmds_encoder t(.*);
    integer actual_disparity=0;
    reg [7:0] decoded,qm;
    integer j,n,k;
    reg [9:0] expected_control;
    task automatic check_tmds(input [7:0] value,input active,input [1:0] ctl);
        begin
            @(negedge clk); data=value; de=active; control=ctl;
            @(posedge clk); #1;
            if(!active) begin
                case(ctl)
                    0:expected_control=10'b1101010100;
                    1:expected_control=10'b0010101011;
                    2:expected_control=10'b0101010100;
                    3:expected_control=10'b1010101011;
                endcase
                if(symbol!==expected_control) $fatal(1,"TMDS control");
                actual_disparity=0;
            end else begin
                qm=symbol[9] ? ~symbol[7:0] : symbol[7:0];
                decoded[0]=qm[0];
                for(j=1;j<8;j=j+1) decoded[j]=qm[j]^qm[j-1]^!symbol[8];
                if(decoded!==value) $fatal(1,"TMDS decode value=%h symbol=%b decoded=%h qm=%b",value,symbol,decoded,qm);
                for(j=0;j<10;j=j+1) actual_disparity=actual_disparity+(symbol[j] ? 1 : -1);
                if(actual_disparity>8 || actual_disparity< -8 || actual_disparity!=$signed(t.disparity))
                    $fatal(1,"TMDS disparity %d internal %d",actual_disparity,$signed(t.disparity));
            end
        end
    endtask
    initial begin
        repeat(4) @(negedge clk); reset=0;
        check_div(176916481,122880); check_div(-176916481,122880);
        check_div(-64'sh10000000,-131071); check_div(64'shfffffff,16);
        for(n=0;n<128;n=n+1) begin
            numerator=$signed($random)>>>3; denominator=($random & 131071);
            if(denominator==0) denominator=1;
            check_div(numerator,denominator);
        end
        for(n=1022;n<=1025;n=n+1) begin
            check_div(n*12345+17,12345); check_div(-n*12345-17,12345);
            check_div(n*12345+17,-12345); check_div(-n*12345-17,-12345);
        end
        check_div(100,3); check_div(-100,3); check_div(100,-3); check_div(-100,-3);
        check_div(-64'sh8000000000000000,1); check_div(64'sh7fffffffffffffff,17);
        check_div(17,-64'sh8000000000000000);
        check_div(-64'sh80000000,-1); check_div(-64'sh10000000000000,31);
        for(n=0;n<200;n=n+1) begin
            numerator={$random,$random}; denominator=$random;
            if(denominator==0) denominator=1;
            check_div(numerator,denominator);
        end
        for(n=0;n<128;n=n+1) begin
            numerator=$signed($random); denominator=$signed($random);
            if(denominator==0) denominator=1;
            check_div(numerator,denominator);
        end
        for(n=0;n<128;n=n+1) begin
            numerator=$signed({$random,$random})>>>12; denominator=$signed($random);
            if(denominator==0) denominator=1;
            check_div(numerator,denominator);
        end
        for(n=0;n<256;n=n+2) begin @(negedge clk); clear=1; clear_x=n; end
        @(negedge clk); clear=0;
        fragment(50000,20); fragment(40000,20); fragment(60000,20); fragment(60000,20);
        if(writes!=2) $fatal(1,"near/far/equal depth %d writes",writes);
        @(negedge clk); clear=1; clear_x=20;
        @(negedge clk); clear=0;
        fragment(40000,20);
        if(writes!=3) $fatal(1,"depth clear");
        for(n=0;n<32;n=n+1) begin
            @(negedge clk); q=50000<<12; uq=25000<<12; vq=12500<<12; x=100+n; valid=1;
        end
        @(negedge clk); valid=0;
        repeat(12) @(negedge clk);
        if(writes!=35) $fatal(1,"stream throughput %d",writes);
        fragment(50000,21); fragment(40000,21); fragment(60000,21);
        if(writes!=37) $fatal(1,"odd-bank depth ordering");
        @(negedge clk); clear=1; clear_x=20;
        @(negedge clk); clear=0;
        fragment(40000,20); fragment(40000,21);
        if(writes!=39) $fatal(1,"paired even/odd depth clear");
        for(n=2;n<18;n=n+1) fragment(1<<n,200+n);
        if(writes!=55) $fatal(1,"normalization stream");
        // A keyed hole may not occlude a later, more distant fragment.
        @(negedge clk); texture_write=1; texture_address=16'd5055; texture_data=0;
        @(negedge clk); texture_write=0; face=4;
        fragment(60000,220);
        if(writes!=55) $fatal(1,"transparent texel wrote color/depth");
        face=0; solid=1; fragment(40000,220); solid=0;
        if(writes!=56) $fatal(1,"transparent texel occluded background");
        face=0; fragment(50000,220);
        if(writes!=57 || write_color!==0) $fatal(1,"opaque black was discarded");
        solid=1; fragment(45000,220); solid=0;
        if(writes!=57) $fatal(1,"opaque black did not write depth");
        // Nonzero keyed texels must still write and occlude.
        face=4; solid=1; fragment(60000,221); solid=0; face=0; fragment(40000,221);
        if(writes!=58) $fatal(1,"keyed nonzero texel failed depth test");
        // Last index address and palette entry, then recolor an active entry.
        // Keying tests decoded RGB565, never the numerical palette index.
        face=4;
        @(negedge clk); texture_write=1; texture_address=16'h80ff; texture_data=16'hf800;
        @(negedge clk); texture_address=16'd20479; texture_data=255;
        @(negedge clk); texture_write=0;
        q=50000<<12; uq=q; vq=q; x=222; valid=1;
        @(negedge clk); valid=0;
        repeat(12) @(negedge clk);
        if(writes!=59 || write_color!==16'hf800) $fatal(1,"last atlas index/palette entry");
        @(negedge clk); texture_write=1; texture_address=16'h80ff; texture_data=0;
        @(negedge clk); texture_write=0; x=223; valid=1;
        @(negedge clk); valid=0;
        repeat(12) @(negedge clk);
        if(writes!=59) $fatal(1,"nonzero index with black palette was not transparent");
        @(negedge clk); texture_write=1; texture_address=16'h8000; texture_data=16'h07e0;
        @(negedge clk); texture_address=16'd20479; texture_data=0;
        @(negedge clk); texture_write=0; x=224; valid=1;
        @(negedge clk); valid=0;
        repeat(12) @(negedge clk);
        if(writes!=60 || write_color!==16'h07e0) $fatal(1,"index zero incorrectly transparent");
        // A new intensity every clock must reach the matching texel after
        // the RAM delay, including the first and last pixel of a span.
        solid=1; gouraud=1; face=0; base_color=16'hffff;
        for(n=0;n<16;n=n+1) begin
            @(negedge clk); q=50000<<12; uq=0; vq=0; x=225+n; pixel_light=n*8; valid=1;
        end
        @(negedge clk); valid=0;
        repeat(12) @(negedge clk);
        if(writes!=76) $fatal(1,"Gouraud stream throughput");
        solid=0; gouraud=0;
        // Repeating a tile must use the fractional UVs even when uq/vq>q.
        solid=0; gouraud=0; wrap_uv=1; wrap_region=(21'd1<<15)|(21'd1<<18);
        for(n=0;n<4;n=n+1) begin
            @(negedge clk); q=50000<<12; uq=(25000+n*50000)<<12; vq=(12500+(n/2)*50000)<<12; x=241+n; valid=1;
        end
        @(negedge clk); valid=0;
        repeat(12) @(negedge clk);
        if(writes!=80) $fatal(1,"wrapped UV stream throughput");
        wrap_uv=0;
        face=0;
        for(k=0;k<4;k=k+1) check_tmds(0,0,k);
        for(k=0;k<4;k=k+1) for(n=0;n<256;n=n+1) check_tmds(n,1,0);
        check_tmds(0,0,0);
        $display("PASS signed divider, depth ordering/clear/streaming, all TMDS data/control symbols and disparity");
        $finish;
    end
    initial begin #10000000; $fatal(1,"unit test timeout"); end
endmodule
