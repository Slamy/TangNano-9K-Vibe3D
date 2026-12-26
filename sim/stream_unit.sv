`timescale 1ns/1ps
module stream_unit;
    reg clk=0,reset=1,start=0,abort=0,byte_valid=0;
    reg [7:0] byte_data=0;
    reg [15:0] generation=16'hffff;
    reg [6:0] target_count=0;
    wire byte_pop,need_byte,done,replay,header_take;
    wire [2:0] header_index;
    wire [7:0] header_data;
    wire [3:0] error;
    wire read_valid,read_bin,write_valid,write_bin,word_load;
    wire [10:0] read_address,write_address;
    wire [31:0] write_data,word_value;
    wire [31:0] word_buffer;
    reg [1:0] read_tags=0;
    integer cycles=0,writes=0;
    reg [1:0] literal_test=0;
    function automatic [7:0] expected_byte(input integer byte_index);
        reg [7:0] mask;
        begin
            mask=((byte_index/8)*73)&255;
            expected_byte=literal_test==2 ? 8'd0 : (byte_index[0] ? 8'hbe : 8'hef);
            if(literal_test!=0 && mask[byte_index%8]) expected_byte=expected_byte ^ byte_index[7:0];
        end
    endfunction
    wire [15:0] expected_data={expected_byte(writes*2+1),expected_byte(writes*2)};
    wire read_ready=read_valid && cycles%5==0;
    always #5 clk=~clk;
    frame_stream dut(.clk(clk),.reset(reset),.start(start),.abort(abort),
        .byte_valid(byte_valid),.byte_data(byte_data),.byte_pop(byte_pop),.need_byte(need_byte),
        .target_count(target_count),.active_count(7'd0),.active_valid(1'b1),.generation(generation),
        .header_take(header_take),.header_data(header_data),.header_index(header_index),.done(done),.replay(replay),.error(error),.fog_write(),.fog_shift_write(),.fog_color_write(),.fog_color_high(),.fog_address(),.fog_data(),
        .read_valid(read_valid),.read_bin(read_bin),.read_address(read_address),.read_ready(read_ready),
        .read_response(read_tags[1]),.read_data(32'h0000beef),.word_buffer(word_buffer),
        .write_valid(write_valid),.write_bin(write_bin),.write_address(write_address),.write_data(write_data));
    always @(posedge clk) begin
        cycles<=cycles+1;read_tags<={read_tags[0],read_ready};
        if(header_take && header_index==1) target_count<=header_data;
        if(write_valid) begin
            if(!write_bin || write_address!=writes || write_data!={16'd0,expected_data}) $fatal(1,"bad wrap-frame bin write");
            writes<=writes+1;
        end
    end
    task automatic send_byte(input [7:0] value);
        @(negedge clk);byte_data=value;byte_valid=1;
        do @(posedge clk);while(!byte_pop);
        @(negedge clk);byte_valid=0;
    endtask
    task automatic header(input [15:0] base_gen,target_gen,input keyframe=0);
        @(negedge clk);start=1;
        @(negedge clk);start=0;
        send_byte(keyframe);send_byte(0);send_byte(0);send_byte(0);
        send_byte(base_gen[7:0]);send_byte(base_gen[15:8]);
        send_byte(target_gen[7:0]);send_byte(target_gen[15:8]);
    endtask
    task automatic sparse_bins;
        integer mask;
        for(integer pair_no=0;pair_no<60;pair_no=pair_no+1) begin
            mask=(pair_no*73)&255;
            send_byte(mask);
            if(mask==0) send_byte(1);
            else for(integer b=0;b<8;b=b+1)
                if(mask&(1<<b)) send_byte((pair_no*8+b)&255);
        end
    endtask
    initial begin
        repeat(3) @(negedge clk);reset=0;
        header(16'hffff,0);
        repeat(7) begin send_byte(0);send_byte(8);end
        send_byte(0);send_byte(4);
        wait(done);@(negedge clk);
        if(error || replay || writes!=240) $fatal(1,"generation wrap failed");
        generation=0;writes=0;
        header(16'hffff,0);
        wait(done); @(negedge clk);
        if(!done || !replay || error || writes) $fatal(1,"wrapped retry failed");
        header(16'hffff,1);
        wait(done); @(negedge clk);
        if(!done || error!=7 || replay || writes) $fatal(1,"wrong baseline accepted");
        writes=0;literal_test=1;
        header(0,1);
        sparse_bins;
        wait(done);@(negedge clk);
        if(error || replay || writes!=240) $fatal(1,"literal byte order failed");
        generation=1;writes=0;literal_test=2;
        header(0,2,1);
        sparse_bins;
        wait(done);@(negedge clk);
        if(error || replay || writes!=240) $fatal(1,"keyframe literal byte order failed");
        $display("PASS stream literal masks, generation wrap, replay, baseline rejection and stalled RAM reads");
        $finish;
    end
    initial begin #20000000; $fatal(1,"stream unit timeout");end
endmodule
