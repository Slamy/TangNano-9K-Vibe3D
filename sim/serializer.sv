`timescale 1ns/1ps
// Exercise the installed Gowin OSER10 model, including the forwarded clock.
module serializer;
    reg fast=0,pixel=0,reset=1;
    always #2 fast=~fast;
    always #10 pixel=~pixel;
    reg [9:0] word=10'h155;
    reg changing=0;
    always @(negedge pixel) if(changing) word<=word+10'd37;
    wire [9:0] words[0:2];
    assign words[0]=word;
    assign words[1]=~word;
    assign words[2]=10'b0000011111;
    wire [2:0] p,n;
    GSR GSR(.GSRI(1'b1));
    genvar lane;
    generate for(lane=0;lane<3;lane=lane+1) begin: lanes
        wire serial;
        OSER10 #(.GSREN("false"),.LSREN("true")) tx(.Q(serial),
            .D0(words[lane][0]),.D1(words[lane][1]),.D2(words[lane][2]),.D3(words[lane][3]),.D4(words[lane][4]),
            .D5(words[lane][5]),.D6(words[lane][6]),.D7(words[lane][7]),.D8(words[lane][8]),.D9(words[lane][9]),
            .PCLK(pixel),.FCLK(fast),.RESET(reset));
        ELVDS_OBUF differential(.I(serial),.O(p[lane]),.OB(n[lane]));
    end endgenerate
    reg previous_clock=0,aligned=0;
    reg [9:0] captured,complement,previous_word;
    integer bit_no=0,words_seen=0,changed_words=0;
    always @(fast) begin
        #0.1;
        if(!reset) begin
            if(p[2] && !previous_clock) begin aligned=1; bit_no=0; end
            if(aligned) begin
                if(p!==~n) $fatal(1,"differential outputs");
                captured[bit_no]=p[0]; complement[bit_no]=p[1]; bit_no=bit_no+1;
                if(bit_no==10) begin
                    words_seen=words_seen+1;
                    if(words_seen>20) begin
                        if(complement!==~captured) $fatal(1,"lane alignment");
                        if(changed_words>0 && captured!==((previous_word+10'd37)&10'h3ff))
                            $fatal(1,"LSB-first word order: got %h after %h",captured,previous_word);
                        if(captured!=10'h155 || changed_words>0) changed_words=changed_words+1;
                        previous_word=captured;
                    end
                    aligned=0;
                end
            end
            previous_clock=p[2];
        end
    end
    initial begin
        repeat(5) @(negedge pixel); reset=0;
        repeat(100) @(negedge pixel); changing=1;
        repeat(200) @(negedge pixel);
        if(changed_words<190) $fatal(1,"not enough serialized words");
        $display("PASS Gowin OSER10 LSB-first serialization, forwarded clock and differential lane alignment");
        $finish;
    end
    initial begin #100000; $fatal(1,"serializer timeout"); end
endmodule
