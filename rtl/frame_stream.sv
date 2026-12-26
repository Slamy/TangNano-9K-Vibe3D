`include "rtl/render_config.svh"
`timescale 1ns/1ps
// Word-pair XOR patches. Baselines always come from the immutable active scene.
// A private scratch word keeps byte rotations off the Scene validation path.
module frame_stream (
    input wire clk,reset,start,abort,
    input wire byte_valid,
    input wire [7:0] byte_data,
    output wire byte_pop,need_byte,
    input wire [6:0] target_count,active_count,
    input wire active_valid,
    input wire [15:0] generation,
    output reg header_take,
    output reg [7:0] header_data,
    output reg [2:0] header_index,
    output reg done,replay,
    output reg [3:0] error,
    output wire fog_write,fog_shift_write,fog_color_write, fog_color_high,
    output wire [5:0] fog_address,
    output wire [7:0] fog_data,
    output reg read_valid,
    output wire read_bin,
`ifdef VIBE3D_GPU_106
    output reg [11:0] read_address,
`else
    output reg [10:0] read_address,
`endif
    input wire read_ready,read_response,
    input wire [31:0] read_data,
    output reg [31:0] word_buffer,
    output wire write_valid,write_bin,
`ifdef VIBE3D_GPU_106
    output reg [11:0] write_address,
`else
    output reg [10:0] write_address,
`endif
    output wire [31:0] write_data
);
    localparam [4:0] IDLE=5'd0;
    localparam [4:0] HEADER=5'd1;
    localparam [4:0] SOURCE=5'd2;
    localparam [4:0] CONTROL=5'd3;
    localparam [4:0] RUN=5'd4;
    localparam [4:0] LOAD=5'd5;
    localparam [4:0] READ_LO=5'd6;
    localparam [4:0] WAIT_LO=5'd7;
    localparam [4:0] READ_HI=5'd8;
    localparam [4:0] WAIT_HI=5'd9;
    localparam [4:0] FIND=5'd10;
    localparam [4:0] LITERAL=5'd11;
    localparam [4:0] WRITE_LO=5'd12;
    localparam [4:0] WRITE_HI=5'd13;
    localparam [4:0] ADVANCE=5'd14;
    localparam [4:0] FINISH=5'd15;
    localparam [4:0] FOG=5'd16;
    reg [4:0] state;
    reg fog_enabled;
    reg fog_gain_bad,fog_shift_bad;
    reg [6:0] fog_cursor;
    assign fog_shift_write=(state==FOG) && byte_accept && fog_cursor==0 && !fog_shift_bad;
    assign fog_write=(state==FOG) && byte_accept && fog_cursor>=1 && fog_cursor<=64 && !fog_gain_bad;
    assign fog_color_write=(state==FOG) && byte_accept && fog_cursor>=65;
    assign fog_color_high=fog_cursor==66;
    assign fog_address=fog_cursor[5:0]-1'b1;
    assign fog_data=byte_data;
    reg keyframe,source_zero,is_bin,second;
    reg target_large,active_large;
    // Header counts settle well before patches; decode their layout once.
    always @(posedge clk) begin
        target_large<=target_count>64;active_large<=active_count>64;
    end
    reg target_next_low,target_current_low,base_low_ok,base_ok;
`ifdef VIBE3D_GPU_106
    reg [8:0] source_base;
`else
    reg [7:0] source_base;
`endif
    reg [6:0] record_index;
    reg word_load;
    reg [31:0] word_value;
    reg byte_primed;
    reg byte_zero,source_zero_byte,source_bad,flag_bad,count_bad,run_count_bad;
    reg base_low_match,base_high_match,next_low_match,next_high_match,current_low_match,current_high_match;
`ifdef VIBE3D_GPU_106
    reg [8:0] run_end,run_limit;
`else
    reg [8:0] run_end;
`endif
    reg [2:0] header_cursor;
    reg block_last_word,record_last,scene_empty;
    reg [7:0] word_index;
    reg [3:0] mask,high_mask;
    reg [4:0] run_words;
    reg [1:0] lane;
    reg [15:0] next_generation;
    always @(posedge clk) next_generation<=generation+16'd1;
    wire takes_byte=(state==HEADER) || (state==FOG) || (state==SOURCE) || (state==CONTROL) || (state==RUN) || (state==LITERAL) || (state==FINISH);
`ifdef VIBE3D_GPU_106
    // Completion is registered once more to shorten the decoder output path.
    reg done_internal;
    always @(posedge clk) if(reset || abort || start) done<=0; else done<=done_internal;
    assign need_byte=takes_byte && (state!=FINISH || done);
`define VIBE3D_DONE done_internal
`else
    assign need_byte=takes_byte;
`define VIBE3D_DONE done
`endif
    wire byte_accept=byte_valid && byte_primed;
    assign byte_pop=byte_accept && takes_byte;
    always @(posedge clk) begin
        if(reset || abort || start) begin header_take<=0;header_index<=0;header_data<=0;end
        else begin
            header_take<=byte_accept && (state==HEADER);
            if(byte_accept && (state==HEADER)) begin header_index<=header_cursor;header_data<=byte_data;end
        end
`ifdef VIBE3D_GPU_106
        run_limit<=is_bin ? (target_large ? 210 : 120) : 24;
        block_last_word<=word_index==(is_bin ? (target_large ? 209 : 119) : 23);
`else
        block_last_word<=word_index==(is_bin ? (target_large ? 149 : 119) : 23);
`endif
        record_last<=record_index+7'd1==target_count;
        scene_empty<=target_count==0;
    end
    // Register the request when entering a RAM-read state. This keeps
    // binary FSM decode out of the renderer's live RAM-address mux path.
    always @(posedge clk) begin
        if(reset || abort || start) read_valid<=0;
        else if(((state==LOAD) && !source_zero) || ((state==WAIT_LO) && read_response && is_bin)) read_valid<=1;
        else if(read_ready) read_valid<=0;
    end
`ifdef VERILATOR
    always @(posedge clk) if(!reset && !abort && !start)
        assert(read_valid==((state==READ_LO) || (state==READ_HI))) else $fatal(1,"baseline read request state");
`endif
    assign read_bin=is_bin;
    always @(posedge clk) begin
        if(reset) begin read_address<=0;write_address<=0;word_buffer<=0;end
        else begin
`ifdef VIBE3D_GPU_106
            if(state==LOAD) write_address<=is_bin ? {3'd0,word_index,1'b0} :
`else
            if(state==LOAD) write_address<=is_bin ? {2'd0,word_index,1'b0} :
`endif
                ({5'd0,record_index}<<4)+({5'd0,record_index}<<3)+word_index;
            else if(state==WRITE_LO && is_bin) write_address[0]<=1;
`ifdef VIBE3D_GPU_106
            if((state==LOAD)) read_address<=is_bin ? {3'd0,word_index,1'b0} : {source_base,3'd0}+word_index;
`else
            if((state==LOAD)) read_address<=is_bin ? {2'd0,word_index,1'b0} : {source_base,3'd0}+word_index;
`endif
            else if((state==WAIT_LO) && read_response && is_bin) read_address[0]<=1;
            if(word_load) word_buffer<=word_value;
        end
        if(reset || start || abort || byte_pop) byte_primed<=0;
        else byte_primed<=byte_valid;
        // The FIFO head is held for a complete clock before it can be popped.
        // Arithmetic and comparisons finish here, ahead of the FSM enables.
        byte_zero<=byte_data==0;source_zero_byte<=byte_data==128;
`ifdef VIBE3D_GPU_106
        source_bad<=keyframe || byte_data>=106 || byte_data>=active_count;
        // Fog frames carry an explicit RGB565 color and must set format bit 4.
        flag_bad<=byte_data>31 || byte_data[4]!=byte_data[1];count_bad<=byte_data>106;
`else
        source_bad<=keyframe || byte_data>=80 || byte_data>=active_count;
        flag_bad<=byte_data>31 || byte_data[4]!=byte_data[1];count_bad<=byte_data>80;
`endif
        fog_gain_bad<=byte_data>128;fog_shift_bad<=byte_data>12;
        run_count_bad<=byte_data==0 || byte_data>8;
        run_end<={1'b0,word_index}+{byte_data,1'b0};
        base_low_match<=byte_data==generation[7:0];base_high_match<=byte_data==generation[15:8];
        next_low_match<=byte_data==next_generation[7:0];next_high_match<=byte_data==next_generation[15:8];
        current_low_match<=byte_data==generation[7:0];current_high_match<=byte_data==generation[15:8];
    end
    assign write_valid=(state==WRITE_LO) || (state==WRITE_HI);
    assign write_bin=is_bin;
    assign write_data=is_bin ? ((state==WRITE_HI) ? {16'd0,word_buffer[31:16]} : {16'd0,word_buffer[15:0]}) : word_buffer;
    always_comb begin
        word_load=0;word_value=0;
        case(1'b1) // synthesis parallel_case
            (state==LOAD): word_load=source_zero;
            (state==WAIT_LO): begin word_load=read_response;word_value=read_data;end
            (state==WAIT_HI): begin word_load=read_response;word_value={read_data[15:0],word_buffer[15:0]};end
            (state==FIND), (state==LITERAL): begin
                // Four byte rotations restore the original little-endian word.
                // Only one eight-bit XOR is needed, with no lane-write mux.
                word_load=(state==LITERAL) ? byte_accept : !mask[0];
                word_value={word_buffer[7:0]^((state==LITERAL) ? byte_data : 8'd0),word_buffer[31:8]};
            end
            default: begin end
        endcase
    end
    task automatic fail(input [3:0] code);
        begin error<=code;`VIBE3D_DONE<=1;state<=FINISH; end
    endtask
    always @(posedge clk) begin
        if(reset || abort) begin
            state<=IDLE;`VIBE3D_DONE<=0;error<=0;replay<=0;header_cursor<=0;
            keyframe<=0;fog_enabled<=0;fog_cursor<=0;source_zero<=0;is_bin<=0;second<=0;source_base<=0;record_index<=0;
            word_index<=0;mask<=0;high_mask<=0;run_words<=0;lane<=0;
            target_next_low<=0;target_current_low<=0;base_low_ok<=0;base_ok<=0;
        end else if(start) begin
            state<=HEADER;header_cursor<=0;`VIBE3D_DONE<=0;error<=0;replay<=0;
            record_index<=0;word_index<=0;is_bin<=0;run_words<=0;
        end else begin
            state<=0;
            case(state)
            HEADER: begin state<=HEADER; if(byte_accept) begin
                header_cursor<=header_cursor+1'b1;
                case(header_cursor)
                    0: if(flag_bad) fail(2); else begin keyframe<=byte_data[0];fog_enabled<=byte_data[1];end
                    1: if(count_bad) fail(4);
                    4: base_low_ok<=keyframe ? byte_zero : (active_valid && base_low_match && (target_large==active_large));
                    5: base_ok<=base_low_ok && (keyframe ? byte_zero : base_high_match);
                    6: begin target_next_low<=next_low_match; target_current_low<=current_low_match; end
                    7: begin
                        if(target_next_low && next_high_match && base_ok) begin
                            is_bin<=scene_empty;source_zero<=keyframe;
                            fog_cursor<=0;state<=fog_enabled ? FOG : (scene_empty ? CONTROL : SOURCE);
                        end else if(target_current_low && current_high_match && active_valid) begin
                            replay<=1;`VIBE3D_DONE<=1;state<=FINISH;
                        end else fail(7);
                    end
                    default: begin end
                endcase
            end
            end
            FOG: begin state<=FOG; if(byte_accept) begin
                if((fog_cursor==0 && fog_shift_bad) || (fog_cursor>=1 && fog_cursor<=64 && fog_gain_bad)) fail(2);
                else if(fog_cursor==66) state<=scene_empty ? CONTROL : SOURCE;
                else fog_cursor<=fog_cursor+1'b1;
            end end
            SOURCE: begin state<=SOURCE; if(byte_accept) begin
                if(source_zero_byte) source_zero<=1;
                else if(source_bad) fail(2);
`ifdef VIBE3D_GPU_106
                else begin source_zero<=0;source_base<=({2'b0,byte_data[6:0]}<<1)+{2'b0,byte_data[6:0]}; end
`else
                else begin source_zero<=0;source_base<=({1'b0,byte_data[6:0]}<<1)+{1'b0,byte_data[6:0]}; end
`endif
                if(source_zero_byte || !source_bad) state<=CONTROL;
            end
            end
            CONTROL: begin state<=CONTROL; if(byte_accept) begin
                if(byte_zero) state<=RUN;
                else begin mask<=byte_data[3:0];high_mask<=byte_data[7:4];second<=0;run_words<=0;state<=LOAD; end
            end
            end
            RUN: begin state<=RUN; if(byte_accept) begin
`ifdef VIBE3D_GPU_106
                if(run_count_bad || run_end>run_limit) fail(2);
`else
                if(run_count_bad || run_end>(is_bin ? (target_large ? 150 : 120) : 24)) fail(2);
`endif
                else begin run_words<={byte_data[3:0],1'b0};mask<=0;state<=LOAD; end
            end
            end
            LOAD: begin state<=LOAD; begin
                lane<=0;
                if(source_zero) state<=mask==0 ? WRITE_LO : FIND;
                else state<=READ_LO;
            end
            end
            READ_LO: begin state<=READ_LO; if(read_ready) state<=WAIT_LO;
            end
            WAIT_LO: begin state<=WAIT_LO; if(read_response) state<=is_bin ? READ_HI : (mask==0 ? WRITE_LO : FIND);
            end
            READ_HI: begin state<=READ_HI; if(read_ready) state<=WAIT_HI;
            end
            WAIT_HI: begin state<=WAIT_HI; if(read_response) state<=mask==0 ? WRITE_LO : FIND;
            end
            FIND: begin state<=FIND; if(mask[0]) state<=LITERAL;
                  else begin
                      mask<=mask>>1;
                      if(lane==3) state<=WRITE_LO;else lane<=lane+1'b1;
                  end
            end
            LITERAL: begin state<=LITERAL; if(byte_accept) begin
                mask<=mask>>1;
                if(lane==3) state<=WRITE_LO; else begin lane<=lane+1'b1;state<=FIND;end
            end
            end
            WRITE_LO: begin state<=WRITE_LO; state<=is_bin ? WRITE_HI : ADVANCE;
            end
            WRITE_HI: begin state<=WRITE_HI; state<=ADVANCE;
            end
            ADVANCE: begin state<=ADVANCE; begin
                if(block_last_word) begin
                    word_index<=0;
                    if(is_bin) begin `VIBE3D_DONE<=1;state<=FINISH;end
                    else if(record_last) begin is_bin<=1;source_zero<=keyframe;state<=CONTROL;end
                    else begin record_index<=record_index+1'b1;state<=SOURCE;end
                end else begin
                    word_index<=word_index+1'b1;
                    if(run_words>1) begin run_words<=run_words-1'b1;state<=LOAD;end
                    else if(run_words==1) begin run_words<=0;state<=CONTROL;end
                    else if(!second) begin second<=1;mask<=high_mask;state<=LOAD;end
                    else state<=CONTROL;
                end
            end
            end
            FINISH: begin state<=FINISH; if(byte_accept && error==0 && !replay) error<=2;
            end
            default: state<=IDLE;
            endcase
        end
    end
`undef VIBE3D_DONE
endmodule
