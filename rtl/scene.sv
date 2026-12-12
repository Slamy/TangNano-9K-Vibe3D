`timescale 1ns/1ps
// Scene ownership, projected triangle setup, shared textures and admission checking.
module scene #(parameter CLOCK_HZ=63000000, BAUD=1000000) (
    input wire clk, reset, frame_start, uart_rx,
    output wire uart_tx,
    input wire [10:0] descriptor_address,
    output wire [31:0] descriptor_data,
    input wire [7:0] bin_address,
    output wire [15:0] bin_data,
    output reg [15:0] background,
    output reg texture_write,
    output reg [13:0] texture_address,
    output reg [15:0] texture_data,
    input wire [15:0] measured_max,
    input wire deadline_error
);
    reg active_bank, active_valid;
    wire back_bank=~active_bank;
    // Explicit 512-word banks prevent synthesis rounding 1152 words to 2048.
    (* ram_style="block" *) reg [31:0] d00[0:511],d01[0:511],d02[0:511];
    (* ram_style="block" *) reg [31:0] d10[0:511],d11[0:511],d12[0:511];
    reg [31:0] r00,r01,r02,r10,r11,r12;
    reg [1:0] select0,select1;
    (* ram_style="block" *) reg [15:0] band_masks[0:479];
    reg [31:0] data0;
    reg [31:0] data1;
    reg [15:0] primary_bin_data, back_bin_data;
    wire [10:0] check_address;
    wire [7:0] check_bin_address;
    wire [31:0] check_data=active_bank ? data0 : data1;
    assign descriptor_data=active_bank ? data1 : data0;
    assign bin_data=active_valid ? primary_bin_data : 16'd0;
    reg bin_write;
    reg [7:0] back_bin_address;
    reg [15:0] bin_write_data;
    wire [8:0] physical_main_bin=(active_bank ? 9'd240 : 9'd0)+bin_address;
    wire [8:0] physical_back_bin=(back_bank ? 9'd240 : 9'd0)+back_bin_address;
    wire setup_write;
    wire [4:0] setup_word;
    wire [31:0] setup_data;
    reg [10:0] descriptor_base;
    wire [10:0] setup_address=descriptor_base+setup_word;
    wire [10:0] address0=active_bank ? check_address : descriptor_address;
    wire [10:0] address1=active_bank ? descriptor_address : check_address;
    always @(posedge clk) begin
        if(setup_write && !back_bank) case(setup_address[10:9])
            0:d00[setup_address[8:0]]<=setup_data;
            1:d01[setup_address[8:0]]<=setup_data;
            2:d02[setup_address[8:0]]<=setup_data;
            default: begin end
        endcase
        if(setup_write && back_bank) case(setup_address[10:9])
            0:d10[setup_address[8:0]]<=setup_data;
            1:d11[setup_address[8:0]]<=setup_data;
            2:d12[setup_address[8:0]]<=setup_data;
            default: begin end
        endcase
        r00<=d00[address0[8:0]]; r01<=d01[address0[8:0]]; r02<=d02[address0[8:0]];
        r10<=d10[address1[8:0]]; r11<=d11[address1[8:0]]; r12<=d12[address1[8:0]];
        select0<=address0[10:9]; select1<=address1[10:9];
        data0<=select0==0 ? r00 : (select0==1 ? r01 : r02);
        data1<=select1==0 ? r10 : (select1==1 ? r11 : r12);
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
        .reply_start(reply_start),.reply_replay(reply_replay),.reply_length(reply_length),
        .reply_data(reply_data),.reply_done(reply_done),.protocol_errors(protocol_errors));
    reg setup_load, setup_start;
    reg [3:0] setup_load_word, word_index;
    reg [31:0] setup_load_data;
    reg [1:0] texture_id;
    wire setup_done, setup_invalid, setup_degenerate;
    wire signed [15:0] setup_min_y, setup_max_y;
    geometry setup (
        .clk(clk),.reset(reset),.load(setup_load),.start(setup_start),
        .load_word(setup_load_word),.load_data(setup_load_data),.texture_id(texture_id),
        .busy(),.done(setup_done),.invalid(setup_invalid),.degenerate(setup_degenerate),
        .min_y(setup_min_y),.max_y(setup_max_y),.descriptor_write(setup_write),
        .write_word(setup_word),.write_data(setup_data));
    reg check_start;
    reg [8:0] check_y;
    wire check_done, check_busy;
    wire [15:0] check_cycles;
    renderer #(.BUDGET_ONLY(1)) validator (
        .clk(clk),.reset(reset),.line_start(check_start),.line_y(check_y),
        .texture_write(1'b0),.texture_address(14'd0),.texture_data(16'd0),.background(16'd0),
        .descriptor_address(check_address),.descriptor(check_data),
        .bin_address(check_bin_address),.bin_data(back_bin_data),
        .busy(check_busy),.done(check_done),.write_valid(),.write_x(),.write_color(),.write_pair(),
        .cycles(check_cycles),.max_cycles());
    reg [2:0] batch_count;
    always @(posedge clk) begin
        case(payload_length)
            50: batch_count<=1; 100: batch_count<=2; 150: batch_count<=3;
            200: batch_count<=4; 250: batch_count<=5; default: batch_count<=0;
        endcase
    end
    reg command_pending;
    always @(posedge clk) if(reset) command_pending<=0; else command_pending<=request_valid;
    reg op_hello,op_status,op_begin,op_draw,op_present,op_abort,op_texture;
    always @(posedge clk) begin
        op_hello<=opcode==8'h01; op_status<=opcode==8'h02; op_begin<=opcode==8'h10;
        op_draw<=opcode==8'h11; op_present<=opcode==8'h12; op_abort<=opcode==8'h13; op_texture<=opcode==8'h20;
    end
    reg length_empty,length_two,texture_length_ok,capacity_exceeded;
    reg slot_invalid,reserved_nonzero,texture_header_invalid,draw_last;
    always @(posedge clk) begin
        length_empty<=payload_length==0;
        length_two<=payload_length==2;
        texture_length_ok<=payload_length>=6 && payload_length<=256 && !payload_length[0];
        capacity_exceeded<={1'b0,triangle_count}+{5'd0,batch_count}>8'd64;
        draw_last<=cursor==payload_length;
        slot_invalid<=payload_data>2;
        reserved_nonzero<=payload_data!=0;
        texture_header_invalid<=payload_data==0 || payload_data>126 ||
            payload_length!=4+{payload_data,1'b0} || texture_offset>4095 ||
            {1'b0,texture_offset}+{9'd0,payload_data}>17'd4096;
    end
    reg building, poisoned;
    reg [6:0] triangle_count;
    reg [15:0] staged_background, generation, predicted_max, active_max;
    reg [8:0] busiest_line;
    reg [15:0] checked_cost;
    reg checked_new_max;
    always @(posedge clk) begin
        checked_cost<=check_cycles+16'd2;
        checked_new_max<=checked_cost>predicted_max;
    end
    reg [26:0] state, read_return;
    localparam [26:0] IDLE=27'd1<<0;
    localparam [26:0] REPLY=27'd1<<1;
    localparam [26:0] BEGIN_CLEAR=27'd1<<2;
    localparam [26:0] DRAW_META=27'd1<<3;
    localparam [26:0] DRAW_RESERVED=27'd1<<4;
    localparam [26:0] DRAW_BYTES=27'd1<<5;
    localparam [26:0] DRAW_WORD=27'd1<<6;
    localparam [26:0] SETUP_START=27'd1<<7;
    localparam [26:0] SETUP_WAIT=27'd1<<8;
    localparam [26:0] BIN_READ=27'd1<<9;
    localparam [26:0] BIN_WAIT=27'd1<<10;
    localparam [26:0] BIN_UPDATE=27'd1<<11;
    localparam [26:0] BIN_NEXT=27'd1<<12;
    localparam [26:0] TEXTURE_HEADER=27'd1<<13;
    localparam [26:0] TEXTURE_LOW=27'd1<<14;
    localparam [26:0] TEXTURE_HIGH=27'd1<<15;
    localparam [26:0] TEXTURE_NEXT=27'd1<<16;
    localparam [26:0] CHECK_START=27'd1<<17;
    localparam [26:0] CHECK_WAIT=27'd1<<18;
    localparam [26:0] PRESENT_WAIT=27'd1<<19;
    localparam [26:0] DRAW_NEXT=27'd1<<20;
    localparam [26:0] PAYLOAD_WAIT=27'd1<<21;
    localparam [26:0] REPLY_BUILD=27'd1<<22;
    localparam [26:0] REPLY_LAUNCH=27'd1<<23;
    localparam [26:0] PAYLOAD_WAIT2=27'd1<<24;
    localparam [26:0] CHECK_SETTLE=27'd1<<25, CHECK_RESULT=27'd1<<26;
    reg [8:0] cursor;
    reg [1:0] byte_no;
    reg [31:0] word_buffer;
    reg [5:0] band, last_band;
    reg [7:0] clear_index;
    reg [15:0] texture_offset;
    reg [7:0] texel_count;
    reg [7:0] header_index;
    reg [7:0] texture_low;
    reg region_empty;
    reg [15:0] first_line;
    reg signed [15:0] last_line;
    always @(posedge clk) begin
        region_empty<=last_line<0 || first_line>479 || first_line>last_line;
        first_line<=(setup_min_y+16'd7)>>4;
        last_line<=($signed(setup_max_y)-16'sd8)>>>4;
    end
    task automatic read_payload(input [7:0] address, input [26:0] ret);
        begin payload_address<=address; read_return<=ret; state<=PAYLOAD_WAIT; end
    endtask
    task automatic respond(input [7:0] status);
        begin reply_status<=status; reply_kind<=0; state<=REPLY_BUILD; end
    endtask
    always @(posedge clk) begin
        if(reset) begin
            active_bank<=0; active_valid<=0; background<=0; generation<=0;
            descriptor_base<=0; bin_write<=0; back_bin_address<=0; bin_write_data<=0;
            payload_address<=0; reply_start<=0; reply_replay<=0; reply_data<=0; reply_length<=0; reply_kind<=0; reply_status<=0;
            setup_load<=0; setup_start<=0; setup_load_word<=0; word_index<=0; setup_load_data<=0; texture_id<=0;
            check_start<=0; check_y<=0; building<=0; poisoned<=0; triangle_count<=0;
            staged_background<=0; active_max<=0; predicted_max<=0; busiest_line<=0; state<=IDLE; read_return<=IDLE;
            cursor<=0; byte_no<=0; word_buffer<=0; band<=0; last_band<=0; clear_index<=0;
            texture_offset<=0; texel_count<=0; header_index<=0; texture_low<=0;
            texture_write<=0; texture_address<=0; texture_data<=0;
        end else begin
            bin_write<=0; texture_write<=0; setup_load<=0; setup_start<=0; check_start<=0; reply_start<=0;
            if(state[17] || state[18]) back_bin_address<=check_bin_address;
            state<=0;
            case(1'b1) // synthesis parallel_case
                state[21]: begin
                    state<=27'd1<<21;
 state<=PAYLOAD_WAIT2;
                end
                state[24]: begin
                    state<=27'd1<<24;
 state<=read_return;
                end
                state[22]: begin
                    state<=27'd1<<22;
 begin
                    reply_data<=0; reply_data[7:0]<=reply_status;
                    case(reply_kind)
                        1: begin
                            reply_data[15:8]<=1; reply_data[23:16]<=64; reply_data[31:24]<=3;
                            reply_data[47:32]<=720; reply_data[63:48]<=480;
                            reply_data[95:64]<=BAUD; reply_data[111:96]<=1800;
                            reply_data[127:112]<=2002; reply_length<=16;
                        end
                        2: begin
                            reply_data[23:8]<=generation;
                            reply_data[31:24]<={5'd0,poisoned,building,active_valid};
                            reply_data[39:32]<={1'b0,triangle_count}; reply_data[55:40]<=active_max;
                            reply_data[71:56]<={7'd0,busiest_line}; reply_data[87:72]<=measured_max;
                            reply_data[95:88]<={7'd0,deadline_error}; reply_data[111:96]<=protocol_errors;
                            reply_length<=14;
                        end
                        3: begin
                            reply_data[23:8]<=generation; reply_data[39:24]<=predicted_max;
                            reply_data[55:40]<={7'd0,busiest_line}; reply_length<=7;
                        end
                        4: begin
                            reply_data[23:8]<=predicted_max; reply_data[39:24]<={7'd0,busiest_line}; reply_length<=5;
                        end
                        default: reply_length<=1;
                    endcase
                    state<=REPLY_LAUNCH;
                end
                end
                state[23]: begin
                    state<=27'd1<<23;
 begin reply_start<=1; reply_replay<=0; state<=REPLY; end
                end
                state[0]: begin
                    state<=27'd1<<0;
 if(command_pending) begin
                    reply_replay<=0;
                    if(duplicate) begin reply_start<=1; reply_replay<=1; state<=REPLY; end
                    else case(1'b1) // synthesis parallel_case
                        op_hello: if(!length_empty) respond(2);
                        else begin reply_status<=0; reply_kind<=1; state<=REPLY_BUILD; end
                        op_status: if(!length_empty) respond(2);
                        else begin reply_status<=0; reply_kind<=2; state<=REPLY_BUILD; end
                        op_begin: if(!length_two) respond(2);
                        else begin cursor<=0; header_index<=0; read_payload(0,TEXTURE_HEADER); end
                        op_draw: if(!building || poisoned) respond(3);
                        else if(batch_count==0) begin poisoned<=1; respond(2); end
                        else if(capacity_exceeded) begin poisoned<=1; respond(4); end
                        else begin cursor<=0; read_payload(0,DRAW_META); end
                        op_present: if(!length_empty) respond(2);
                        else if(!building || poisoned) respond(3);
                        else begin predicted_max<=0; busiest_line<=0; check_y<=0; state<=CHECK_START; end
                        op_abort: if(!length_empty) respond(2);
                        else begin building<=0; poisoned<=0; triangle_count<=0; respond(0); end
                        op_texture: if(!texture_length_ok) respond(2);
                        else begin cursor<=0; header_index<=0; read_payload(0,TEXTURE_HEADER); end
                        default: respond(1);
                    endcase
                end
                end
                state[1]: begin
                    state<=27'd1<<1;
 if(reply_done) state<=IDLE;
                end
                state[13]: begin
                    state<=27'd1<<13;
 begin
                    // Also assemble the two-byte BEGIN_SCENE background here.
                    if(op_begin) begin
                        if(header_index==0) begin staged_background[7:0]<=payload_data; read_payload(1,TEXTURE_HEADER); header_index<=1; end
                        else begin
                            staged_background[15:8]<=payload_data; clear_index<=0; state<=BEGIN_CLEAR;
                            building<=1; poisoned<=0; triangle_count<=0; descriptor_base<=0;
                        end
                    end else begin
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
                                if(texture_header_invalid) respond(2);
                                else begin cursor<=4; read_payload(4,TEXTURE_LOW); end
                            end
                            default: respond(2);
                        endcase
                    end
                end
                end
                state[2]: begin
                    state<=27'd1<<2;
 begin
                    bin_write<=1; back_bin_address<=clear_index; bin_write_data<=0;
                    if(clear_index==239) respond(0);
                    else clear_index<=clear_index+1'b1;
                end
                end
                state[3]: begin
                    state<=27'd1<<3;
 begin
                    texture_id<=payload_data[1:0];
                    if(slot_invalid) begin poisoned<=1; respond(2); end
                    else begin cursor<=cursor+1'b1; read_payload(cursor+1'b1,DRAW_RESERVED); end
                end
                end
                state[4]: begin
                    state<=27'd1<<4;
 if(reserved_nonzero) begin poisoned<=1; respond(2); end
                else begin
                    cursor<=cursor+1'b1; byte_no<=0;
                    word_index<=0; read_payload(cursor+1'b1,DRAW_BYTES);
                end
                end
                state[5]: begin
                    state<=27'd1<<5;
 begin
                    word_buffer[byte_no*8+:8]<=payload_data;
                    cursor<=cursor+1'b1; payload_address<=cursor+1'b1;
                    if(byte_no==3) state<=DRAW_WORD;
                    else begin byte_no<=byte_no+1'b1; read_payload(cursor+1'b1,DRAW_BYTES); end
                end
                end
                state[6]: begin
                    state<=27'd1<<6;
 begin
                    setup_load_data<=word_buffer; setup_load_word<=word_index; setup_load<=1;
                    if(word_index==11) state<=SETUP_START;
                    else begin word_index<=word_index+1'b1; byte_no<=0; state<=DRAW_BYTES; end
                end
                end
                state[7]: begin
                    state<=27'd1<<7;
 begin setup_start<=1; state<=SETUP_WAIT; end
                end
                state[8]: begin
                    state<=27'd1<<8;
 if(setup_done) begin
                    if(setup_invalid) begin poisoned<=1; respond(5); end
                    else if(setup_degenerate || region_empty) state<=DRAW_NEXT;
                    else begin band<=first_line[8:3]; last_band<=last_line[8:3]; state<=BIN_READ; end
                end
                end
                state[9]: begin
                    state<=27'd1<<9;
 begin back_bin_address<={band,2'b00}+triangle_count[5:4]; state<=BIN_WAIT; end
                end
                state[10]: begin
                    state<=27'd1<<10;
 state<=BIN_UPDATE;
                end
                state[11]: begin
                    state<=27'd1<<11;
 begin bin_write_data<=back_bin_data|(16'd1<<triangle_count[3:0]); bin_write<=1; state<=BIN_NEXT; end
                end
                state[12]: begin
                    state<=27'd1<<12;
 if(band==last_band) state<=DRAW_NEXT;
                else begin band<=band+1'b1; state<=BIN_READ; end
                end
                state[20]: begin
                    state<=27'd1<<20;
 begin
                    triangle_count<=triangle_count+1'b1; descriptor_base<=descriptor_base+11'd18;
                    if(draw_last) respond(0);
                    else state<=DRAW_META;
                end
                end
                state[14]: begin
                    state<=27'd1<<14;
 begin texture_low<=payload_data; cursor<=cursor+1'b1; read_payload(cursor+1'b1,TEXTURE_HIGH); end
                end
                state[15]: begin
                    state<=27'd1<<15;
 begin
                    texture_data<={payload_data,texture_low}; texture_address<={texture_id,texture_offset[11:0]}; texture_write<=1;
                    cursor<=cursor+1'b1; payload_address<=cursor+1'b1; state<=TEXTURE_NEXT;
                end
                end
                state[16]: begin
                    state<=27'd1<<16;
 if(texel_count==1) respond(0);
                else begin texel_count<=texel_count-1'b1; texture_offset<=texture_offset+1'b1; state<=TEXTURE_LOW; end
                end
                state[17]: begin
                    state<=27'd1<<17;
 begin check_start<=1; state<=CHECK_WAIT; end
                end
                state[18]: begin
                    state<=27'd1<<18;
 if(check_done) state<=CHECK_SETTLE;
                end
                state[25]: begin
                    state<=27'd1<<25;
 state<=CHECK_RESULT;
                end
                state[26]: begin
                    state<=27'd1<<26;
 begin
                    if(checked_new_max) begin predicted_max<=checked_cost; busiest_line<=check_y; end
                    if(check_y==479) state<=PRESENT_WAIT;
                    else begin check_y<=check_y+1'b1; state<=CHECK_START; end
                end
                end
                state[19]: begin
                    state<=27'd1<<19;
 begin
                    if(predicted_max>=1800) begin reply_status<=6; reply_kind<=4; state<=REPLY_BUILD; end
                    else if(frame_start) begin
                        active_bank<=~active_bank; active_valid<=1; background<=staged_background; active_max<=predicted_max;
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
