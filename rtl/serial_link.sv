`include "rtl/render_config.svh"
`timescale 1ns/1ps
// COBS transport. Streaming may stage inactive RAM before CRC, never commit it.
module serial_link #(parameter CLOCK_HZ=63000000, BAUD=3000000) (
    input wire clk, reset, rx,
    output wire tx,
    output reg request_valid,
    output reg [7:0] opcode,
    output reg [15:0] sequence_id, payload_length,
    input wire [7:0] payload_address,
    output reg [7:0] payload_data,
    output reg duplicate,
    input wire reply_start, reply_replay,
    input wire [5:0] reply_length,
    input wire [255:0] reply_data,
    output reg reply_done,
    output reg stream_start,stream_abort,stream_crc_ok,
    output reg stream_available,
    output wire stream_empty,
    input wire stream_pop,
    output reg [15:0] protocol_errors
);
    wire [7:0] uart_rx_data;
    wire uart_rx_valid,uart_rx_error,tx_ready;
    reg [7:0] rx_data;
    reg rx_valid,rx_error,rx_zero;
    // Classify the delimiter alongside the sampled byte. Keep the eight-bit
    // zero reduction out of the parser's FIFO pointer/reset enable path.
    always @(posedge clk) begin
        rx_data<=uart_rx_data;
        rx_zero<=uart_rx_data==0;
        rx_valid<=!reset && uart_rx_valid;
        rx_error<=!reset && uart_rx_error;
    end
    reg [7:0] tx_data;
    reg tx_valid;
    uart #(.CLOCK_HZ(CLOCK_HZ),.BAUD(BAUD)) port0 (
        .clk(clk),.reset(reset),.rx(rx),.tx(tx),.rx_data(uart_rx_data),
        .rx_valid(uart_rx_valid),.rx_error(uart_rx_error),.tx_data(tx_data),.tx_valid(tx_valid),.tx_ready(tx_ready));
    (* ram_style="distributed" *) reg [7:0] payload[0:255] /* synthesis syn_ramstyle="distributed_ram" */;
    reg payload_write;
    reg [7:0] payload_write_address,payload_write_data;
    always @(posedge clk) begin
        payload_write<=!reset && !request_valid && !transmitting && decoded_valid && payload_position && (!stream_mode || !stream_full);
        payload_write_address<=stream_mode ? stream_wp[7:0] : buffer_index;
        payload_write_data<=decoded_data;
        if(payload_write) payload[payload_write_address]<=payload_write_data;
    end
    reg [8:0] stream_wp,stream_rp;
    reg stream_mode;
    always @(posedge clk) if(reset) stream_mode<=0;else stream_mode<=opcode==8'h16;
    wire stream_full=stream_wp[8]!=stream_rp[8] && stream_wp[7:0]==stream_rp[7:0];
    assign stream_empty=stream_wp==stream_rp;
    always @(posedge clk) begin
        payload_data<=payload[stream_mode ? stream_rp[7:0] : payload_address];
        if(reset || stream_start || stream_abort) begin stream_rp<=0;stream_available<=0;end
        else begin
            if(stream_pop) stream_rp<=stream_rp+1'b1;
            stream_available<=!stream_empty && !stream_pop && !payload_write;
        end
    end
    function automatic [15:0] crc_byte(input [15:0] crc, input [7:0] value);
        reg [15:0] c;
        integer i;
        begin
            c=crc^{value,8'b0};
            for(i=0;i<8;i=i+1) c=c[15] ? (c<<1)^16'h1021 : c<<1;
            crc_byte=c;
        end
    endfunction
    wire [15:0] next_crc=crc_byte(tx_state[1] ? tx_crc : rx_crc, tx_state[1] ? raw_registered : decoded_data);
    reg stream_overflow;
    always @(posedge clk) begin
        if(reset) stream_overflow<=0;
        else stream_overflow<=decoded_valid && payload_position && stream_mode && stream_full;
    end
    reg [13:0] decoded_count;
    reg [13:0] decoded_next;
    always @(posedge clk) decoded_next<=decoded_count+14'd1;
    reg [7:0] remaining;
    reg pending_zero, bad_packet;
    reg [15:0] rx_crc, received_crc;
    reg [7:0] version;
    reg [22:0] timeout_count;
    reg receive_active,timeout_expired,protocol_error_event;
    always @(posedge clk) begin
        receive_active<=decoded_count!=0 || pending_zero || remaining!=0;
        if(reset || rx_valid || request_valid || transmitting) timeout_expired<=0;
        else timeout_expired<=receive_active && timeout_count==CLOCK_HZ/10-2;
        if(reset) protocol_errors<=0;
        else if(protocol_error_event) protocol_errors<=protocol_errors+1'b1;
    end
    wire decoded_valid_early=rx_valid && !rx_zero && (remaining!=0 || pending_zero);
    wire [7:0] decoded_data_early=remaining!=0 ? rx_data : 8'd0;
    reg decoded_valid;
    reg [7:0] decoded_data;
    always @(posedge clk) begin
        if(reset) decoded_valid<=0;
        else decoded_valid<=decoded_valid_early && !request_valid && !transmitting;
        decoded_data<=decoded_data_early;
    end
    reg [5:0] header_select;
    reg in_crc,payload_position,crc_low_position,crc_high_position,count_room;
    reg [7:0] buffer_index;
    always @(posedge clk) begin
        header_select<=decoded_count<6 ? (6'd1<<decoded_count) : 6'd0;
        in_crc<=decoded_count<6 || decoded_count<payload_end;
        payload_position<=decoded_count>=6 && decoded_count<payload_end && (stream_mode || decoded_count<262);
        crc_low_position<=decoded_count>=6 && decoded_count==payload_end;
        crc_high_position<=decoded_count>=6 && decoded_count==crc_high_index;
        count_room<=decoded_count<(stream_mode ? 10248 : 264);
        buffer_index<=decoded_count[7:0]-8'd6;
    end
    reg packet_ready,packet_nonempty,packet_complete;
    always @(posedge clk) begin
        packet_ready<=!bad_packet && remaining==0 && decoded_count==packet_size &&
            length_valid && version==1 && received_crc==rx_crc;
        packet_complete<=remaining==0 && decoded_count==packet_size && length_valid && version==1;
        packet_nonempty<=decoded_count!=0 || remaining!=0;
    end
    reg cache_reply_ok,cache_reply_preserve;
    // Reply body settles in Scene before REPLY_LAUNCH asserts reply_start.
    always @(posedge clk) begin
        cache_reply_ok<=opcode!=8'h16 || reply_data[7:0]==0;
        cache_reply_preserve<=cache_opcode==8'h16 && (reply_data[7:0]==7 || reply_data[7:0]==8);
    end
    reg cache_valid;
    reg [15:0] cache_seq, cache_crc;
    reg [7:0] cache_opcode;
    reg [15:0] cache_length;
    always @(posedge clk) begin
        if(reset) duplicate<=0;
        else duplicate<=cache_valid && cache_seq==sequence_id && cache_crc==received_crc &&
            cache_opcode==opcode && cache_length==payload_length;
    end
    // Length fields settle hundreds of clocks before the next UART byte.
    reg [13:0] payload_end,crc_high_index,packet_size;
    reg length_valid;
    always @(posedge clk) begin
        payload_end<=payload_length[13:0]+14'd6;
        crc_high_index<=payload_length[13:0]+14'd7;
        packet_size<=payload_length[13:0]+14'd8;
`ifdef VIBE3D_GPU_106
        length_valid<=payload_length<=(stream_mode ? 13312 : 256);
`else
        length_valid<=payload_length<=(stream_mode ? 10240 : 256);
`endif
    end
    // Scene retains reply_data through transmission and until the next
    // non-replayed response. Use that same storage for cached ACK bodies.
    reg [15:0] tx_state,return_state;
    reg [5:0] index,raw_length,run_start,run_end,next_start;
    localparam [15:0] T0=16'd1<<0;
    localparam [15:0] T1=16'd1<<1;
    localparam [15:0] T2=16'd1<<2;
    localparam [15:0] T3=16'd1<<3;
    localparam [15:0] T4=16'd1<<4;
    localparam [15:0] T5=16'd1<<5;
    localparam [15:0] T6=16'd1<<6;
    localparam [15:0] T7=16'd1<<7;
    localparam [15:0] T8=16'd1<<8;
    localparam [15:0] T9=16'd1<<9;
    localparam [15:0] T10=16'd1<<10;
    localparam [15:0] T11=16'd1<<11;

    localparam [15:0] T12=16'd1<<12,T13=16'd1<<13;
    localparam [15:0] T14=16'd1<<14,T15=16'd1<<15;
    reg [5:0] next_index;
    always @(posedge clk) next_index<=index+6'd1;
    reg [7:0] code;
    reg [15:0] tx_crc;
    reg run_final;
    wire transmitting=!tx_state[0];
    reg [7:0] raw_byte;
    // Scene replies contain at most 16 bytes (HELLO).
    reg [3:0] response_index;
    reg crc_complete,raw_complete;
    always @(posedge clk) begin
        response_index<=index[3:0]-4'd6;
        crc_complete<=index==raw_length-6'd2;
        raw_complete<=index==raw_length;
    end
    reg [7:0] raw_registered,payload_byte;
    always @(posedge clk) payload_byte<=reply_data[response_index*8+:8];
    always @(posedge clk) raw_registered<=raw_byte;
    always_comb begin
        case(index)
            0: raw_byte=1;
            1: raw_byte=opcode|8'h80;
            2: raw_byte=sequence_id[7:0];
            3: raw_byte=sequence_id[15:8];
            4: raw_byte=raw_length-8;
            5: raw_byte=0;
            default: begin
                if(index==raw_length-2) raw_byte=tx_crc[7:0];
                else if(index==raw_length-1) raw_byte=tx_crc[15:8];
                else raw_byte=payload_byte;
            end
        endcase
    end
    always @(posedge clk) begin
        if(reset) begin
            stream_start<=0;stream_abort<=0;stream_crc_ok<=0;stream_wp<=0;
            request_valid<=0; opcode<=0; sequence_id<=0; payload_length<=0;
            decoded_count<=0; remaining<=0; pending_zero<=0; bad_packet<=0;
            rx_crc<=16'hffff; received_crc<=0; version<=0; timeout_count<=0;
            cache_valid<=0; cache_seq<=0; cache_crc<=0; cache_opcode<=0; cache_length<=0;
            tx_state<=T0; tx_valid<=0; tx_data<=0; reply_done<=0; protocol_error_event<=0;
            index<=0; raw_length<=0; code<=0; tx_crc<=0; return_state<=T0;
            run_start<=0; run_end<=0; next_start<=0; run_final<=0;
        end else begin
            tx_valid<=0; reply_done<=0;stream_start<=0;stream_abort<=0;protocol_error_event<=0;
            if(stream_overflow) begin bad_packet<=1;stream_abort<=1;stream_wp<=0;end
            if(!request_valid && !transmitting) begin
                if(rx_valid) timeout_count<=0;
                else if(receive_active) begin
                    if(timeout_expired) begin
                        decoded_count<=0; remaining<=0; pending_zero<=0; bad_packet<=0;
                        rx_crc<=16'hffff; protocol_error_event<=1; timeout_count<=0;
                        if(stream_mode) begin stream_abort<=1;stream_wp<=0;end
                    end else timeout_count<=timeout_count+1'b1;
                end
                if(rx_error) begin bad_packet<=1; protocol_error_event<=1; if(stream_mode) begin stream_abort<=1;stream_wp<=0;end end
                if(rx_valid) begin
                    if(rx_zero) begin
                        if(packet_ready || (stream_mode && packet_complete)) request_valid<=1;
                        if(stream_mode && packet_nonempty) begin
                            stream_crc_ok<=packet_ready;
                            if(!packet_ready) begin stream_abort<=1;stream_wp<=0;end
                        end
                        if(!packet_ready && packet_nonempty) protocol_error_event<=1;
                        decoded_count<=0; remaining<=0; pending_zero<=0; bad_packet<=0; rx_crc<=16'hffff;
                    end else if(remaining==0) begin
                        remaining<=rx_data-1'b1; pending_zero<=rx_data!=255;
                    end else remaining<=remaining-1'b1;
                end
                if(decoded_valid) begin
                    if(count_room) decoded_count<=decoded_next;
                    else bad_packet<=1;
                    if(in_crc) rx_crc<=next_crc;
                    if(header_select[0]) version<=decoded_data;
                    if(header_select[1]) begin
                        opcode<=decoded_data;
                        if(decoded_data==8'h16 && version==1) begin stream_start<=1;stream_wp<=0;stream_crc_ok<=0;end
                    end
                    if(header_select[2]) sequence_id[7:0]<=decoded_data;
                    if(header_select[3]) sequence_id[15:8]<=decoded_data;
                    if(header_select[4]) payload_length[7:0]<=decoded_data;
                    if(header_select[5]) payload_length[15:8]<=decoded_data;
                    if(payload_position) begin
                        if(stream_mode) begin
                            if(!stream_full) stream_wp<=stream_wp+1'b1;
                        end
                    end
                    if(crc_low_position) received_crc[7:0]<=decoded_data;
                    if(crc_high_position) received_crc[15:8]<=decoded_data;
                end
            end
            tx_state<=0;
            case(1'b1) // synthesis parallel_case
                tx_state[0]: begin
                    tx_state<=16'd1<<0;
 if(reply_start && request_valid) begin
                    next_start<=0;
                    if(reply_replay && duplicate) tx_state<=T8;
                    else begin
                        raw_length<=reply_length+8; index<=0; tx_crc<=16'hffff; tx_state<=T10;
                        if(cache_reply_ok) begin
                            cache_valid<=1;cache_seq<=sequence_id;cache_crc<=received_crc;
                            cache_opcode<=opcode;cache_length<=payload_length;
                        end else if(!cache_reply_preserve) cache_valid<=0;
                    end
                end
                end
                tx_state[1]: begin
                    tx_state<=16'd1<<1;
 if(crc_complete) begin next_start<=0; tx_state<=T8; end
                else begin tx_crc<=next_crc; index<=next_index; tx_state<=T10; end
                end
                tx_state[8]: begin
                    tx_state<=16'd1<<8;
 begin index<=next_start; run_start<=next_start; tx_state<=T11; end
                end
                tx_state[2]: begin
                    tx_state<=16'd1<<2;
 if(raw_complete || raw_registered==0) begin
                    code<={2'd0,next_index}-{2'd0,run_start}; run_end<=index; run_final<=raw_complete;
                    next_start<=next_index; index<=run_start; tx_state<=T3;
                end else begin index<=next_index; tx_state<=T11; end
                end
                tx_state[3]: begin
                    tx_state<=16'd1<<3;
 if(tx_ready) begin
                    tx_data<=code; tx_valid<=1; tx_state<=T5;
                    return_state<=run_start!=run_end ? T4 : (run_final ? T7 : T8);
                end
                end
                tx_state[4]: begin
                    tx_state<=16'd1<<4;
 if(tx_ready) begin
                    tx_data<=raw_registered; tx_valid<=1; tx_state<=T5; index<=next_index;
                    return_state<=next_index!=run_end ? T4 : (run_final ? T7 : T8);
                end
                end
                tx_state[5]: begin
                    tx_state<=16'd1<<5;
 if(!tx_ready) tx_state<=T6;
                end
                tx_state[6]: begin
                    tx_state<=16'd1<<6;
 if(tx_ready) tx_state<=return_state;
                end
                tx_state[7]: begin
                    tx_state<=16'd1<<7;
 if(tx_ready) begin tx_data<=0; tx_valid<=1; tx_state<=T5; return_state<=T9; end
                end
                tx_state[9]: begin
                    tx_state<=16'd1<<9;
 begin request_valid<=0; reply_done<=1; tx_state<=T0; end
                end
                tx_state[10]: begin
                    tx_state<=16'd1<<10;
 tx_state<=T12;
                end
                tx_state[12]: begin
                    tx_state<=16'd1<<12;
 tx_state<=T14;
                end
                tx_state[11]: begin
                    tx_state<=16'd1<<11;
 tx_state<=T13;
                end
                tx_state[13]: begin
                    tx_state<=16'd1<<13;
 tx_state<=T15;
                end
                tx_state[14]: tx_state<=T1;
                tx_state[15]: tx_state<=T2;
                default: begin end
            endcase
        end
    end
endmodule
