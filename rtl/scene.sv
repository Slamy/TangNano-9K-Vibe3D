`include "rtl/render_config.svh"
`timescale 1ns/1ps
// Scene ownership, streamed descriptors, textures and admission checking.
module scene #(parameter CLOCK_HZ=63000000, BAUD=3000000) (

    input wire clk, reset, frame_start, uart_rx,
    output wire uart_tx,
`ifdef VIBE3D_GPU_106
    input wire [11:0] descriptor_address,
`else
    input wire [10:0] descriptor_address,
`endif
    input wire renderer_busy,
    output wire [31:0] descriptor_data,
    input wire [8:0] bin_address,
    output reg large_scene,
    output wire [15:0] bin_data,
    output reg [15:0] background, fog_color,
    output reg fog_enabled,homogeneous_enabled,
    output wire fog_write, fog_bank,
    output reg [3:0] fog_shift,
    output wire [5:0] fog_address,
    output wire [7:0] fog_data,
    output reg texture_write,
    output reg [15:0] texture_address,
    output reg [15:0] texture_data,
    input wire [15:0] measured_max,
    input wire deadline_error,scanline_clipped
);
    localparam RENDER_WIDTH=640;
    reg active_bank, active_valid;
    reg staged_fog_enabled,staged_homogeneous_enabled;
    reg [15:0] staged_fog_color;
    wire fog_color_write, fog_color_high;
    reg [3:0] staged_fog_shift;
    wire fog_shift_write;
    always @(posedge clk) if(fog_shift_write) staged_fog_shift<=fog_data[3:0];
    assign fog_bank=back_bank;
    wire back_bank=~active_bank;
    reg [6:0] active_count;
    wire stream_start,stream_abort,stream_crc_ok,stream_available,stream_empty,stream_pop;
    wire stream_done,stream_replay,stream_header_take,stream_need_byte;
    wire [2:0] stream_header_index;
    wire [7:0] stream_header_data;
    wire [3:0] stream_error;
    wire stream_read_valid,stream_read_bin,stream_write,stream_write_bin;
`ifdef VIBE3D_GPU_106
    wire [11:0] stream_read_address,stream_write_address;
`else
    wire [10:0] stream_read_address,stream_write_address;
`endif
    wire [31:0] stream_word_buffer,stream_write_data;
`ifdef VIBE3D_GPU_106
    reg [11:0] scan_address;
`else
    reg [10:0] scan_address;
`endif
    reg stream_validate,frame_result_ready,frame_replayed;
    reg [3:0] frame_status;
    reg word_last,scan_last_descriptor,scan_bin_phase;
    reg command_duplicate;
    wire stream_read_grant=stream_read_valid && !renderer_busy;
    wire stream_descriptor_grant=stream_read_grant && !stream_read_bin;
    wire stream_bin_grant=stream_read_grant && stream_read_bin;
    reg [1:0] stream_read_tags,stream_bin_tags;
    wire stream_read_response=stream_read_tags[1];
    // Descriptor reads have two RAM stages. Bins use the existing texture
    // data register as a delay while streaming, when texture writes are idle.
    wire [31:0] stream_read_data=stream_bin_tags[1] ? {16'd0,texture_data} : descriptor_data;
`ifdef VIBE3D_GPU_106
    wire [11:0] front_address=stream_descriptor_grant ? stream_read_address : descriptor_address;
`else
    wire [10:0] front_address=stream_descriptor_grant ? stream_read_address : descriptor_address;
`endif
    wire [8:0] front_bin_address=stream_bin_grant ? stream_read_address[8:0] : bin_address;
    always @(posedge clk) begin
        if(reset) begin stream_read_tags<=0;stream_bin_tags<=0;end
        else begin
            stream_read_tags<={stream_read_tags[0],stream_read_grant};
            stream_bin_tags<={stream_bin_tags[0],stream_read_bin};
        end
    end
    frame_stream decoder (
        .clk(clk),.reset(reset),.start(stream_start),.abort(stream_abort),
        .byte_valid(stream_available),.byte_data(payload_data),.byte_pop(stream_pop),
        .target_count(triangle_count),.active_count(active_count),.active_valid(active_valid),.generation(generation),
        .header_take(stream_header_take),.header_data(stream_header_data),.header_index(stream_header_index),.need_byte(stream_need_byte),
        .done(stream_done),.replay(stream_replay),.error(stream_error),
        .fog_write(fog_write),.fog_shift_write(fog_shift_write),.fog_color_write(fog_color_write),.fog_color_high(fog_color_high),.fog_address(fog_address),.fog_data(fog_data),
        .read_valid(stream_read_valid),.read_bin(stream_read_bin),.read_address(stream_read_address),
        .read_ready(stream_read_grant),.read_response(stream_read_response),.read_data(stream_read_data),
        .word_buffer(stream_word_buffer),
        .write_valid(stream_write),.write_bin(stream_write_bin),.write_address(stream_write_address),.write_data(stream_write_data));
    // Four or five 512-word banks per scene preserve aligned 32-bit accesses
    // and the original two-clock descriptor read latency.
`ifdef VIBE3D_GPU_106
    (* ram_style="block" *) reg [31:0] d00[0:511],d01[0:511],d02[0:511],d03[0:511],d04[0:511];
    (* ram_style="block" *) reg [31:0] d10[0:511],d11[0:511],d12[0:511],d13[0:511],d14[0:511];
    reg [31:0] r00,r01,r02,r03,r04,r10,r11,r12,r13,r14;
    reg [2:0] select0,select1;
`else
    (* ram_style="block" *) reg [31:0] d00[0:511],d01[0:511],d02[0:511],d03[0:511];
    (* ram_style="block" *) reg [31:0] d10[0:511],d11[0:511],d12[0:511],d13[0:511];
    reg [31:0] r00,r01,r02,r03,r10,r11,r12,r13;
    reg [1:0] select0,select1;
`endif
    (* ram_style="block" *) reg [15:0] band_masks[0:1023];
    reg [31:0] data0;
    reg [31:0] data1;
    reg [15:0] primary_bin_data, back_bin_data;
    wire [31:0] scan_data=active_bank ? data0 : data1;
    assign descriptor_data=active_bank ? data1 : data0;
    assign bin_data=active_valid ? primary_bin_data : 16'd0;
    reg bin_write;
    reg [8:0] back_bin_address;
    reg [15:0] bin_write_data;
    // A 512-word bank stride fits the same 1024x16 RAM and needs no adder.
    wire [9:0] physical_main_bin={active_bank,front_bin_address};
    wire [9:0] physical_back_bin={back_bank,back_bin_address};
    reg upload_write;
`ifdef VIBE3D_GPU_106
    reg [11:0] upload_address;
    reg [11:0] descriptor_base;
`else
    reg [10:0] upload_address;
    reg [10:0] descriptor_base;
`endif
    wire memory_write=upload_write;
    wire [31:0] memory_data=stream_word_buffer;
`ifdef VIBE3D_GPU_106
    wire [11:0] inactive_address=scan_address;
    wire [11:0] address0=active_bank ? inactive_address : front_address;
    wire [11:0] address1=active_bank ? front_address : inactive_address;
`else
    wire [10:0] inactive_address=scan_address;
    wire [10:0] address0=active_bank ? inactive_address : front_address;
    wire [10:0] address1=active_bank ? front_address : inactive_address;
`endif
    always @(posedge clk) begin
`ifdef VIBE3D_GPU_106
        if(memory_write && !back_bank) case(upload_address[11:9])
`else
        if(memory_write && !back_bank) case(upload_address[10:9])
`endif
            0:d00[upload_address[8:0]]<=memory_data;
            1:d01[upload_address[8:0]]<=memory_data;
            2:d02[upload_address[8:0]]<=memory_data;
            3:d03[upload_address[8:0]]<=memory_data;
`ifdef VIBE3D_GPU_106
            4:d04[upload_address[8:0]]<=memory_data;
`endif
            default: begin end
        endcase
`ifdef VIBE3D_GPU_106
        if(memory_write && back_bank) case(upload_address[11:9])
`else
        if(memory_write && back_bank) case(upload_address[10:9])
`endif
            0:d10[upload_address[8:0]]<=memory_data;
            1:d11[upload_address[8:0]]<=memory_data;
            2:d12[upload_address[8:0]]<=memory_data;
            3:d13[upload_address[8:0]]<=memory_data;
`ifdef VIBE3D_GPU_106
            4:d14[upload_address[8:0]]<=memory_data;
`endif
            default: begin end
        endcase
`ifdef VIBE3D_GPU_106
        r00<=d00[address0[8:0]]; r01<=d01[address0[8:0]]; r02<=d02[address0[8:0]]; r03<=d03[address0[8:0]]; r04<=d04[address0[8:0]];
        r10<=d10[address1[8:0]]; r11<=d11[address1[8:0]]; r12<=d12[address1[8:0]]; r13<=d13[address1[8:0]]; r14<=d14[address1[8:0]];
        select0<=address0[11:9]; select1<=address1[11:9];
        data0<=select0==0 ? r00 : (select0==1 ? r01 : (select0==2 ? r02 : (select0==3 ? r03 : r04)));
        data1<=select1==0 ? r10 : (select1==1 ? r11 : (select1==2 ? r12 : (select1==3 ? r13 : r14)));
`else
        r00<=d00[address0[8:0]]; r01<=d01[address0[8:0]]; r02<=d02[address0[8:0]]; r03<=d03[address0[8:0]];
        r10<=d10[address1[8:0]]; r11<=d11[address1[8:0]]; r12<=d12[address1[8:0]]; r13<=d13[address1[8:0]];
        select0<=address0[10:9]; select1<=address1[10:9];
        data0<=select0==0 ? r00 : (select0==1 ? r01 : (select0==2 ? r02 : r03));
        data1<=select1==0 ? r10 : (select1==1 ? r11 : (select1==2 ? r12 : r13));
`endif
        if(bin_write) begin
            band_masks[physical_back_bin]<=bin_write_data;
            back_bin_data<=bin_write_data;
        end else back_bin_data<=band_masks[physical_back_bin];
        primary_bin_data<=band_masks[physical_main_bin];
    end
    wire request_valid, duplicate, reply_done;
    wire [7:0] opcode, payload_data;
    wire [15:0] sequence_id, payload_length, protocol_errors;
    reg [7:0] payload_address;
    reg reply_start, reply_replay;
    reg [5:0] reply_length;
    reg [2:0] reply_kind;
    reg [7:0] reply_status;
    reg [255:0] reply_data;
    serial_link #(.CLOCK_HZ(CLOCK_HZ),.BAUD(BAUD)) link (
        .clk(clk),.reset(reset),.rx(uart_rx),.tx(uart_tx),
        .request_valid(request_valid),.opcode(opcode),.sequence_id(sequence_id),.payload_length(payload_length),
        .payload_address(payload_address),.payload_data(payload_data),.duplicate(duplicate),
        .stream_start(stream_start),.stream_abort(stream_abort),.stream_crc_ok(stream_crc_ok),
        .stream_available(stream_available),.stream_empty(stream_empty),.stream_pop(stream_pop),
        .reply_start(reply_start),.reply_replay(reply_replay),.reply_length(reply_length),
        .reply_data(reply_data),.reply_done(reply_done),.protocol_errors(protocol_errors));
    reg [4:0] word_index;
    reg [1:0] texture_id;
    reg [17:0] prepared_q;
    reg prepared_extra,prepared_wrap;
    reg [20:0] prepared_region;
    reg wrap_invalid;
    wire [6:0] wrap_mask_u=7'd127 >> prepared_region[17:15];
    wire [6:0] wrap_mask_v=7'd127 >> prepared_region[20:18];
    wire signed [15:0] checked_a={{2{word_buffer[13]}},word_buffer[13:0]};
    wire signed [15:0] checked_b={word_buffer[30],word_buffer[30:16]};
    wire signed [31:0] checked_c={{3{word_buffer[28]}},word_buffer[28:0]};
    always @(posedge clk) wrap_invalid<= (|(prepared_region[6:0]&wrap_mask_u)) ||
        (|(prepared_region[13:7]&wrap_mask_v)) ||
`ifdef VIBE3D_GPU_106
        prepared_region[14];
`else
        (prepared_region[14] && ((|prepared_region[13:12]) || prepared_region[20:18]<2));
`endif

    reg op_stream;
    reg command_pending;
    always @(posedge clk) if(reset) command_pending<=0; else command_pending<=request_valid;
    reg op_features,op_hello,op_status,op_texture;
    always @(posedge clk) begin
        op_stream<=opcode==8'h16;op_features<=opcode==8'h03;op_hello<=opcode==8'h01;op_status<=opcode==8'h02;op_texture<=opcode==8'h20;
    end
    reg length_empty,length_short,texture_length_ok;
    reg slot_invalid,texture_header_invalid;
    reg [8:0] expected_texture_length;
    reg [16:0] texture_end;
    always @(posedge clk) begin
        expected_texture_length<=9'd4+(texture_id==1 ? {payload_data,1'b0} : {1'b0,payload_data});
        texture_end<={1'b0,texture_offset}+{9'd0,payload_data};
    end
    always @(posedge clk) begin
        length_short<=payload_length<8;length_empty<=payload_length==0;
        texture_length_ok<=payload_length>=5 && payload_length<=256;
        slot_invalid<=payload_data>1;
        texture_header_invalid<=payload_data==0 || payload_data>(texture_id==1 ? 252/2 : 252) ||
            payload_length!={7'd0,expected_texture_length} ||
`ifdef VIBE3D_GPU_106
            texture_offset>=(texture_id==1 ? 256 : 16384) ||
            texture_end>(texture_id==1 ? 256 : 16384);
`else
            texture_offset>=(texture_id==1 ? 256 : 20480) ||
            texture_end>(texture_id==1 ? 256 : 20480);
`endif
    end
    reg building, poisoned;
    reg [6:0] triangle_count;
    reg [15:0] staged_background, generation;
    reg [31:0] state, read_return;
    localparam [31:0] IDLE=32'd1<<0;
    localparam [31:0] REPLY=32'd1<<1;
    localparam [31:0] DRAW_WORD=32'd1<<6;
    localparam [31:0] UPLOAD_SETTLE=32'd1<<7;
    localparam [31:0] UPLOAD_NEXT=32'd1<<8;
    localparam [31:0] PRESENT_SETTLE=32'd1<<9;
    localparam [31:0] TEXTURE_HEADER=32'd1<<13;
    localparam [31:0] TEXTURE_LOW=32'd1<<14;
    localparam [31:0] TEXTURE_HIGH=32'd1<<15;
    localparam [31:0] TEXTURE_NEXT=32'd1<<16;
    localparam [31:0] TEXTURE_SETTLE=32'd1<<17;
    localparam [31:0] PRESENT_WAIT=32'd1<<19;
    localparam [31:0] PAYLOAD_WAIT=32'd1<<21;
    localparam [31:0] REPLY_BUILD=32'd1<<22;
    localparam [31:0] REPLY_LAUNCH=32'd1<<23;
    localparam [31:0] PAYLOAD_WAIT2=32'd1<<24;
    // Keep descriptor-range comparisons out of the command FSM enable path.
    reg [6:0] descriptor_errors;
    reg descriptor_invalid;
    reg [6:0] descriptor_predicates,descriptor_word_types;
    always @(posedge clk) begin
        descriptor_predicates[0] <= (word_buffer[15:0]>7680 || word_buffer[28:16]>7680);
        descriptor_predicates[1] <= (word_buffer[13:0]>RENDER_WIDTH*16 || word_buffer[28:16]>7680 || (!word_buffer[31] && (|prepared_region[2:0])));
        descriptor_predicates[2] <= (word_buffer[17:0]<4);
        descriptor_predicates[3] <= !prepared_wrap && word_buffer[17:0]>prepared_q;
        descriptor_predicates[4] <=
                         (checked_a>7680 || checked_a< -7680 || checked_b>RENDER_WIDTH*16 || checked_b< -RENDER_WIDTH*16 ||
                          (!prepared_wrap && (word_buffer[15:14]!={2{word_buffer[13]}} || word_buffer[31]!=word_buffer[30])));
        descriptor_predicates[5] <=
                         (checked_c>134217728 || checked_c< -134217728 ||
                          (!prepared_wrap && word_buffer[31:29]!={3{word_buffer[28]}}));
        descriptor_predicates[6] <= ((prepared_wrap && (word_buffer[1:0]==2 ? word_buffer[3] : (word_buffer[1] || wrap_invalid))) || ((word_buffer[1]==word_buffer[0]) && (word_buffer[31:24]>128 || prepared_extra)) ||
                         ((word_buffer[1]!=word_buffer[0]) && word_buffer[3]) || (word_buffer[3] && (word_buffer[13:4]>=RENDER_WIDTH || word_buffer[23:14]>=RENDER_WIDTH ||
                                           word_buffer[13:4]>word_buffer[23:14])));
        descriptor_word_types[0]<=word_index==0;descriptor_word_types[1]<=word_index==1;
        descriptor_word_types[2]<=word_index==2;descriptor_word_types[3]<=word_index==3 || word_index==4;
        descriptor_word_types[4]<=word_index==5 || word_index==7 || word_index==9;
        descriptor_word_types[5]<=word_index==6 || word_index==8 || word_index==10;
        descriptor_word_types[6]<=word_index==17;
        descriptor_errors<=descriptor_predicates & descriptor_word_types;
        descriptor_invalid<=|descriptor_errors;
        word_last<=word_index==23;
        scan_last_descriptor<=clear_index+8'd1==triangle_count;
    end
    localparam [31:0] STREAM_RECEIVE=32'd1<<30,SCAN_SETTLE=32'd1<<31;
    localparam [31:0] SCAN_READ=32'd1<<10,SCAN_WAIT=32'd1<<11,SCAN_CAPTURE=32'd1<<12;
    localparam [31:0] SCAN_BIN_READ=32'd1<<27,SCAN_BIN_WAIT=32'd1<<28,SCAN_BIN_CHECK=32'd1<<29;
    reg scanned_bin_bad;
    always @(posedge clk) scanned_bin_bad<=(back_bin_data & ~allowed_bin)!=0;
    localparam [31:0] DRAW_CHECK=32'd1<<3, PAYLOAD_WAIT3=32'd1<<4;
    reg [8:0] cursor;
    reg [31:0] word_buffer;
    reg [8:0] clear_index;
    reg [15:0] texture_offset;
    reg [7:0] texel_count;
    reg [7:0] header_index;
    reg [7:0] texture_low;
    reg [8:0] bin_offset;
    reg [2:0] bin_group_7;
    reg [15:0] allowed_bin,allowed_low;
    reg allowed_group_before,allowed_group_equal;
`ifdef VIBE3D_GPU_106
    wire [8:0] bin_words=triangle_count>64 ? 9'd420 : 9'd240;
    // Bin validation visits words sequentially; track the group directly.
    wire [2:0] bin_group=triangle_count>64 ? bin_group_7 : {1'b0,bin_offset[1:0]};
`else
    wire [8:0] bin_words=triangle_count>64 ? 9'd300 : 9'd240;
    // 16 and 256 are both 1 modulo 5. Small nibble lookups avoid the
    // long constant-divider path while preserving the validation latency.
    function automatic [2:0] mod5_nibble(input [3:0] value);
        case(value)
            0,5,10,15: mod5_nibble=0;
            1,6,11: mod5_nibble=1;
            2,7,12: mod5_nibble=2;
            3,8,13: mod5_nibble=3;
            default: mod5_nibble=4;
        endcase
    endfunction
    wire [3:0] mod5_sum={1'b0,mod5_nibble(bin_offset[3:0])}+
        {1'b0,mod5_nibble(bin_offset[7:4])}+{3'd0,bin_offset[8]};
    wire [3:0] mod5_offset=mod5_sum>=5 ? mod5_sum-4'd5 : mod5_sum;
    wire [2:0] bin_group=triangle_count>64 ? mod5_offset[2:0] : {1'b0,bin_offset[1:0]};
`endif
    always @(posedge clk) begin
        for(integer i=0;i<16;i=i+1) allowed_low[i]<=triangle_count[3:0]>i;
        allowed_group_before<=triangle_count[6:4]>bin_group;
        allowed_group_equal<=triangle_count[6:4]==bin_group;
        allowed_bin<={16{allowed_group_before}} | ({16{allowed_group_equal}} & allowed_low);
    end
    task automatic read_payload(input [7:0] address, input [31:0] ret);
        begin payload_address<=address; read_return<=ret; state<=PAYLOAD_WAIT; end
    endtask
    task automatic respond(input [7:0] status);
        begin reply_status<=status; reply_kind<=0; state<=REPLY_BUILD; end
    endtask
    task automatic respond_frame(input [3:0] status);
        begin reply_status<={4'd0,status};reply_kind<=status==7 || status==8 ? 6 : 0;state<=REPLY_BUILD;end
    endtask
    always @(posedge clk) begin
        command_duplicate<=duplicate && !op_stream;
        stream_validate<=stream_done && stream_empty && stream_error==0 && !stream_replay && stream_crc_ok && !length_short;
        frame_result_ready<=!stream_crc_ok || length_short || (stream_empty && stream_need_byte && !stream_done) || (stream_done && stream_empty);
        frame_status<=!stream_crc_ok ? 8 : ((length_short || (stream_empty && stream_need_byte && !stream_done)) ? 2 :
            ((stream_replay && !duplicate) ? 7 : stream_error));
        frame_replayed<=stream_crc_ok && !length_short && stream_done && stream_empty && stream_replay && duplicate;
    end
    always @(posedge clk) begin
        if(reset) scan_address<=0;
        else if(state[10]) scan_address<=descriptor_base+word_index;
        if(reset) word_buffer<=0;
        else if(state[12]) word_buffer<=scan_data;
        if(reset) texture_data<=0;
        else if(stream_read_tags[0] && stream_bin_tags[0]) texture_data<=primary_bin_data;
        else if(state[14] && op_texture && texture_id==0) texture_data<={8'd0,payload_data};
        else if(state[15]) texture_data<={payload_data,texture_low};
    end
    always @(posedge clk) begin
        if(reset) begin
            fog_enabled<=0;homogeneous_enabled<=0;fog_shift<=0;staged_fog_enabled<=0;staged_homogeneous_enabled<=0;large_scene<=0;active_bank<=0;scan_bin_phase<=0; active_valid<=0;active_count<=0; background<=0; generation<=0;
            descriptor_base<=0; bin_write<=0; back_bin_address<=0; bin_write_data<=0;
            payload_address<=0; reply_start<=0; reply_replay<=0; reply_data<=0; reply_length<=0; reply_kind<=0; reply_status<=0;
            upload_write<=0;upload_address<=0;word_index<=0;texture_id<=0;prepared_q<=0;
            building<=0; poisoned<=0; triangle_count<=0;
            staged_background<=0; staged_fog_color<=0; fog_color<=0; state<=IDLE; read_return<=IDLE;
            cursor<=0;clear_index<=0;
            bin_offset<=0;bin_group_7<=0; texture_offset<=0; texel_count<=0; header_index<=0; texture_low<=0;
            texture_write<=0; texture_address<=0;
        end else begin
            if(fog_color_write) begin
                if(fog_color_high) staged_fog_color[15:8]<=fog_data;
                else staged_fog_color[7:0]<=fog_data;
            end
            bin_write<=0; texture_write<=0; upload_write<=0; reply_start<=0;
            state<=0;
            case(1'b1) // synthesis parallel_case
                state[21]: begin
                    state<=32'd1<<21;
 state<=PAYLOAD_WAIT2;
                end
                state[24]: begin
                    state<=32'd1<<24;
 state<=PAYLOAD_WAIT3;
                end
                state[4]: begin
                    state<=read_return;
                end
                state[22]: begin
                    state<=32'd1<<22;
 begin
                    reply_data<=0; reply_data[7:0]<=reply_status;
                    case(reply_kind)
                        1: begin
`ifdef VIBE3D_GPU_106
                            reply_data[15:8]<=1; reply_data[23:16]<=106; reply_data[31:24]<=1;
`else
                            reply_data[15:8]<=1; reply_data[23:16]<=80; reply_data[31:24]<=1;
`endif
                            reply_data[47:32]<=RENDER_WIDTH; reply_data[63:48]<=480;
                            reply_data[95:64]<=BAUD; reply_data[111:96]<=`VIBE3D_LINE_ISSUE_LIMIT;
                            reply_data[127:112]<=2000; reply_length<=16;
                        end
                        2: begin
                            reply_data[23:8]<=generation;
                            reply_data[31:24]<={5'd0,poisoned,building,active_valid};
                            // Preserve reply sizes; 0xffff means no prediction.
                            reply_data[39:32]<={1'b0,triangle_count}; reply_data[55:40]<=16'hffff;
                            reply_data[71:56]<=16'hffff; reply_data[87:72]<=measured_max;
                            reply_data[95:88]<={6'd0,scanline_clipped,deadline_error}; reply_data[111:96]<=protocol_errors;
                            reply_length<=14;
                        end
                        3: begin
                            reply_data[23:8]<=generation; reply_data[39:24]<=16'hffff;
                            reply_data[55:40]<=16'hffff; reply_length<=7;
                        end
                        5: begin reply_data[23:8]<=16'd65535; reply_length<=3; end
                        6: begin reply_data[23:8]<=generation;reply_length<=3;end
                        default: reply_length<=1;
                    endcase
                    state<=REPLY_LAUNCH;
                end
                end
                state[23]: begin
                    state<=32'd1<<23;
 begin reply_start<=1; reply_replay<=0; state<=REPLY; end
                end
                state[0]: begin
                    state<=32'd1<<0;
 if(stream_start) begin
                    building<=1;poisoned<=0;staged_fog_enabled<=0;staged_homogeneous_enabled<=0;triangle_count<=0;state<=STREAM_RECEIVE;
                end else if(command_pending) begin
                    reply_replay<=0;
                    if(command_duplicate) begin reply_start<=1;reply_replay<=1;state<=REPLY;end
                    else if(op_stream) state<=STREAM_RECEIVE;
                    else case(1'b1) // synthesis parallel_case
                        op_features: if(!length_empty) respond(2);
                        else begin reply_status<=0; reply_kind<=5; state<=REPLY_BUILD; end
                        op_hello: if(!length_empty) respond(2);
                        else begin reply_status<=0; reply_kind<=1; state<=REPLY_BUILD; end
                        op_status: if(!length_empty) respond(2);
                        else begin reply_status<=0; reply_kind<=2; state<=REPLY_BUILD; end
                        op_texture: if(!texture_length_ok) respond(2);
                        else begin cursor<=0; header_index<=0; read_payload(0,TEXTURE_HEADER); end
                        default: respond(1);
                    endcase
                end
                end
                state[30]: begin
                    state<=STREAM_RECEIVE;
                    if(stream_write) begin
                        if(stream_write_bin) begin
                            bin_write<=1;back_bin_address<=stream_write_address[8:0];bin_write_data<=stream_write_data[15:0];
                        end else begin
                            upload_write<=1;upload_address<=stream_write_address;
                        end
                    end
                    if(stream_header_take) case(stream_header_index)
                        0: begin staged_fog_enabled<=stream_header_data[1];staged_homogeneous_enabled<=stream_header_data[2];end
                        1: triangle_count<=stream_header_data[6:0];
                        2: staged_background[7:0]<=stream_header_data;
                        3: staged_background[15:8]<=stream_header_data;
                        default: begin end
                    endcase
                    if(stream_abort) begin
                        building<=0;poisoned<=1;
                        if(!request_valid) state<=IDLE;
                    end
                    if(command_pending) begin
                        if(stream_validate) begin
                            descriptor_base<=0;word_index<=0;clear_index<=0;bin_offset<=0;bin_group_7<=0;back_bin_address<=0;
                            state<=triangle_count==0 ? SCAN_BIN_READ : SCAN_READ;
                        end else if(frame_replayed) begin
                            building<=0;poisoned<=0;reply_status<=0;reply_kind<=3;state<=REPLY_BUILD;
                        end else if(frame_result_ready) begin building<=0;poisoned<=1;respond_frame(frame_status);end
                    end
                end
                state[1]: begin
                    state<=32'd1<<1;
 if(reply_done) state<=IDLE;
                end
                state[13]: begin
                    state<=32'd1<<13;
 begin
                        case(header_index)
                            0: begin
                                texture_id<=payload_data[1:0];
                                if(slot_invalid) respond(2);
                                else begin read_payload(1,TEXTURE_HEADER); header_index<=1; end
                            end
                            1: begin texture_offset[7:0]<=payload_data; read_payload(2,TEXTURE_HEADER); header_index<=2; end
                            2: begin texture_offset[15:8]<=payload_data; read_payload(3,TEXTURE_HEADER); header_index<=3; end
                            3: begin
                                texel_count<=payload_data;
                                cursor<=4;state<=TEXTURE_SETTLE;
                            end
                            default: respond(2);
                        endcase
                end
                end
                state[3]: state<=UPLOAD_SETTLE;
                state[6]: begin
                    state<=32'd1<<6;
 begin
                    // Packets are CRC checked before entering this state.
                    // Range checks keep malformed descriptors within the
                    // renderer's arithmetic and memory addressing contract.
                    if (descriptor_invalid) begin
                        poisoned<=1;respond(5);
                    end else begin
                        if(word_index==0) prepared_region[2:0]<=word_buffer[31:29];
                        if(word_index==1) prepared_wrap<=word_buffer[31];
                        case(word_index)
                            5: begin prepared_region[13:12]<=word_buffer[15:14]; prepared_region[18]<=word_buffer[31]; end
                            6: prepared_region[5:3]<=word_buffer[31:29];
                            7: begin prepared_region[15:14]<=word_buffer[15:14]; prepared_region[19]<=word_buffer[31]; end
                            8: prepared_region[8:6]<=word_buffer[31:29];
                            9: begin prepared_region[17:16]<=word_buffer[15:14]; prepared_region[20]<=word_buffer[31]; end
                            10: prepared_region[11:9]<=word_buffer[31:29];
                            default: begin end
                        endcase
                        if(word_index==1) prepared_extra<=|{word_buffer[30:29],word_buffer[15:14]};
                        if(word_index>=2 && word_index<=4) prepared_extra<=prepared_extra || (|word_buffer[31:18]);
                        if(word_index==2) prepared_q<=word_buffer[17:0];
                        if(word_last) begin
`ifdef VIBE3D_GPU_106
                            word_index<=0;descriptor_base<=descriptor_base+12'd24;clear_index<=clear_index+1'b1;
`else
                            word_index<=0;descriptor_base<=descriptor_base+11'd24;clear_index<=clear_index+1'b1;
`endif
                            if(scan_last_descriptor) begin bin_offset<=0;bin_group_7<=0;back_bin_address<=0;state<=SCAN_BIN_READ;end
                            else state<=SCAN_READ;
                        end else begin word_index<=word_index+1'b1;state<=SCAN_READ;end
                    end
                end
                end
                state[7]: state<=UPLOAD_NEXT;
                state[8]: state<=DRAW_WORD;
                state[14]: begin
                    state<=32'd1<<14;
 begin
                    if(texture_id==0) begin
                        texture_address<={1'b0,texture_offset[14:0]}; texture_write<=1;
                        cursor<=cursor+1'b1; payload_address<=cursor+1'b1; state<=TEXTURE_NEXT;
                    end else begin texture_low<=payload_data; cursor<=cursor+1'b1; read_payload(cursor+1'b1,TEXTURE_HIGH); end
                end
                end
                state[15]: begin
                    state<=32'd1<<15;
 begin
                        texture_address<={1'b1,7'd0,texture_offset[7:0]}; texture_write<=1;
                        cursor<=cursor+1'b1; payload_address<=cursor+1'b1; state<=TEXTURE_NEXT;
                end
                end
                state[16]: begin
                    state<=32'd1<<16;
 if(texel_count==1) respond(0);
                else begin texel_count<=texel_count-1'b1;texture_offset<=texture_offset+1'b1;state<=TEXTURE_LOW;end
                end
                state[10]: begin scan_bin_phase<=0;state<=SCAN_WAIT;end
                state[11]: state<=SCAN_SETTLE;
                state[31]: state<=scan_bin_phase ? SCAN_BIN_CHECK : SCAN_CAPTURE;
                state[12]: state<=DRAW_CHECK;
                state[27]: begin scan_bin_phase<=1;state<=SCAN_BIN_WAIT;end
                state[28]: state<=SCAN_SETTLE;
                state[29]: begin
                    if(scanned_bin_bad) begin poisoned<=1;respond(5);end
                    else if(bin_offset==bin_words-1'b1) begin
                        state<=PRESENT_SETTLE;
                    end else begin bin_offset<=bin_offset+1'b1;bin_group_7<=bin_group_7==6 ? 0 : bin_group_7+1'b1;back_bin_address<=back_bin_address+1'b1;state<=SCAN_BIN_READ;end
                end
                // Range checks are complete. Wait only for VBlank; scanout's
                // hard deadline bounds overloaded lines without a dry run.
                state[9]: state<=PRESENT_WAIT;
                state[17]: begin
                    if(texture_header_invalid) respond(2);
                    else read_payload(4,TEXTURE_LOW);
                end
                state[19]: begin
                    state<=32'd1<<19;
 begin
                    if(frame_start) begin
                        active_bank<=~active_bank; active_valid<=1;active_count<=triangle_count;large_scene<=triangle_count>64; background<=staged_background;fog_color<=staged_fog_color;fog_enabled<=staged_fog_enabled;homogeneous_enabled<=staged_homogeneous_enabled;fog_shift<=staged_fog_shift;
                        generation<=generation+1'b1; building<=0;
                        reply_status<=0; reply_kind<=3; state<=REPLY_BUILD;
                    end
                end
                end
                default: begin end
            endcase
        end
    end
endmodule
