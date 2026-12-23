`timescale 1ns/1ps
// Projected triangle setup. x/y Q4, attributes Q18; gradients Q30.
module geometry (
    input wire clk, reset, load, start,
    input wire [3:0] load_word,
    input wire [31:0] load_data,
    input wire [1:0] texture_id,
    input wire color_key, rectangle,
    output reg busy, done, invalid, degenerate,
    output reg signed [15:0] min_y, max_y,
    output reg descriptor_write,
    output reg [4:0] write_word,
    output reg [31:0] write_data
);
    localparam integer STATE_COUNT = 49;
    localparam [STATE_COUNT-1:0] ST_0 = 49'd1 << 0;
    localparam [STATE_COUNT-1:0] ST_1 = 49'd1 << 1;
    localparam [STATE_COUNT-1:0] ST_2 = 49'd1 << 2;
    localparam [STATE_COUNT-1:0] ST_3 = 49'd1 << 3;
    localparam [STATE_COUNT-1:0] ST_4 = 49'd1 << 4;
    localparam [STATE_COUNT-1:0] ST_5 = 49'd1 << 5;
    localparam [STATE_COUNT-1:0] ST_6 = 49'd1 << 6;
    localparam [STATE_COUNT-1:0] ST_7 = 49'd1 << 7;
    localparam [STATE_COUNT-1:0] ST_8 = 49'd1 << 8;
    localparam [STATE_COUNT-1:0] ST_10 = 49'd1 << 9;
    localparam [STATE_COUNT-1:0] ST_11 = 49'd1 << 10;
    localparam [STATE_COUNT-1:0] ST_12 = 49'd1 << 11;
    localparam [STATE_COUNT-1:0] ST_13 = 49'd1 << 12;
    localparam [STATE_COUNT-1:0] ST_14 = 49'd1 << 13;
    localparam [STATE_COUNT-1:0] ST_15 = 49'd1 << 14;
    localparam [STATE_COUNT-1:0] ST_16 = 49'd1 << 15;
    localparam [STATE_COUNT-1:0] ST_17 = 49'd1 << 16;
    localparam [STATE_COUNT-1:0] ST_18 = 49'd1 << 17;
    localparam [STATE_COUNT-1:0] ST_19 = 49'd1 << 18;
    localparam [STATE_COUNT-1:0] ST_20 = 49'd1 << 19;
    localparam [STATE_COUNT-1:0] ST_21 = 49'd1 << 20;
    localparam [STATE_COUNT-1:0] ST_22 = 49'd1 << 21;
    localparam [STATE_COUNT-1:0] ST_23 = 49'd1 << 22;
    localparam [STATE_COUNT-1:0] ST_29 = 49'd1 << 23;
    localparam [STATE_COUNT-1:0] ST_30 = 49'd1 << 24;
    localparam [STATE_COUNT-1:0] ST_31 = 49'd1 << 25;
    localparam [STATE_COUNT-1:0] ST_32 = 49'd1 << 26;
    localparam [STATE_COUNT-1:0] ST_33 = 49'd1 << 27;
    localparam [STATE_COUNT-1:0] ST_34 = 49'd1 << 28;
    localparam [STATE_COUNT-1:0] ST_35 = 49'd1 << 29;
    localparam [STATE_COUNT-1:0] ST_36 = 49'd1 << 30;
    localparam [STATE_COUNT-1:0] ST_38 = 49'd1 << 31;
    localparam [STATE_COUNT-1:0] ST_39 = 49'd1 << 32;
    localparam [STATE_COUNT-1:0] ST_40 = 49'd1 << 33;
    localparam [STATE_COUNT-1:0] ST_41 = 49'd1 << 34;
    localparam [STATE_COUNT-1:0] ST_42 = 49'd1 << 35;
    localparam [STATE_COUNT-1:0] ST_43 = 49'd1 << 36;
    localparam [STATE_COUNT-1:0] ST_44 = 49'd1 << 37;
    localparam [STATE_COUNT-1:0] ST_45 = 49'd1 << 38;
    localparam [STATE_COUNT-1:0] ST_48 = 49'd1 << 39;
    localparam [STATE_COUNT-1:0] ST_50 = 49'd1 << 40;
    localparam [STATE_COUNT-1:0] ST_51 = 49'd1 << 41;
    localparam [STATE_COUNT-1:0] ST_52 = 49'd1 << 42;
    localparam [STATE_COUNT-1:0] ST_53 = 49'd1 << 43;
    localparam [STATE_COUNT-1:0] ST_54 = 49'd1 << 44;
    localparam [STATE_COUNT-1:0] ST_80 = 49'd1 << 45;
    localparam [STATE_COUNT-1:0] ST_81 = 49'd1 << 46;
    localparam [STATE_COUNT-1:0] ST_82 = 49'd1 << 47;
    localparam [STATE_COUNT-1:0] ST_83 = 49'd1 << 48;
    // Explicit one-hot bits keep decode out of arithmetic and write enables.
    reg [STATE_COUNT-1:0] state;
    reg [1:0] edge_no;
    reg [2:0] component;
    reg signed [37:0] tmp;
    reg signed [52:0] numerator_work;
    reg signed [31:0] area;
    reg signed [15:0] px[0:2], py[0:2];
    reg [17:0] aq[0:2], au[0:2], av[0:2];
    reg signed [18:0] a0, a1, a2;
    reg signed [15:0] dx10, dx20, dy10, dy20;
    reg signed [18:0] da10, da20;
    always @(posedge clk) begin
        dx10 <= px[1] - px[0];
        dx20 <= px[2] - px[0];
        dy10 <= py[1] - py[0];
        dy20 <= py[2] - py[0];
        da10 <= a1 - a0;
        da20 <= a2 - a0;
    end
    wire [1:0] next_edge = edge_no == 2 ? 0 : edge_no + 1'b1;
    reg signed [15:0] edge_x0, edge_x1, edge_y0, edge_y1, current_a, current_b;
    reg edge_inclusive;
    reg signed [31:0] edge_constant;
    reg signed [15:0] min_pair, max_pair;
    always @(posedge clk) begin
        edge_x0 <= px[edge_no];
        edge_x1 <= px[next_edge];
        edge_y0 <= py[edge_no];
        edge_y1 <= py[next_edge];
        current_a <= edge_y0 - edge_y1;
        current_b <= edge_x1 - edge_x0;
        edge_inclusive <= edge_y1 < edge_y0 || (edge_y1 == edge_y0 && edge_x1 > edge_x0);
        min_pair <= py[0] < py[1] ? py[0] : py[1];
        max_pair <= py[0] > py[1] ? py[0] : py[1];
        min_y <= min_pair < py[2] ? min_pair : py[2];
        max_y <= max_pair > py[2] ? max_pair : py[2];
    end
    reg signed [18:0] select_a;
    reg signed [15:0] select_b;
    reg signed [34:0] product;
    reg signed [18:0] mul_a;
    reg signed [15:0] mul_b;
    always @(posedge clk) begin
        mul_a   <= select_a;
        mul_b   <= select_b;
        product <= mul_a * mul_b;
    end
    reg [1:0] multiply_wait;
    wire multiply_state=state[25] || state[26] || state[28] || state[29] ||
        state[33] || state[34] || state[35] || state[36];
    always_comb begin
        select_a=0; select_b=0;
        case (1'b1) // synthesis parallel_case
            state[25]: begin
                select_a = dx10;
                select_b = dy20;
            end
            state[26]: begin
                select_a = dx20;
                select_b = dy10;
            end
            state[28]: begin
                select_a = edge_x0;
                select_b = edge_y1;
            end
            state[29]: begin
                select_a = edge_x1;
                select_b = edge_y0;
            end
            state[33]: begin
                select_a = da10;
                select_b = dy20;
            end
            state[34]: begin
                select_a = da20;
                select_b = dy10;
            end
            state[35]: begin
                select_a = da20;
                select_b = dx10;
            end
            state[36]: begin
                select_a = da10;
                select_b = dx20;
            end
            default: begin
            end
        endcase
    end
    reg div_start;
    reg signed [63:0] div_num, div_den;
    wire div_done;
    wire signed [63:0] quotient;
    divider #(
        .DIVISOR_WIDTH  (28),
        .NUMERATOR_WIDTH(53)
    ) div_unit (
        .clk(clk),
        .reset(reset),
        .start(div_start),
        .numerator(div_num),
        .denominator(div_den),
        .busy(),
        .done(div_done),
        .quotient(quotient),
        .remainder()
    );
    task automatic divide(input signed [63:0] n, d, input [STATE_COUNT-1:0] ret);
        begin
            div_num <= n;
            div_den <= d;
            div_start <= 1;
            state <= ret;
        end
    endtask
    task automatic store_word(input [4:0] word_no, input [31:0] data);
        begin
            descriptor_write <= 1;
            write_word <= word_no;
            write_data <= data;
        end
    endtask
    reg input_error, validation_pending, validation_first;
    reg rectangle_invalid,rectangle_empty,rectangle_underflow;
    reg signed [15:0] exclusive_max_y;
    reg [9:0] rectangle_left,rectangle_right;
    always @(posedge clk) begin
        rectangle_invalid <= px[0]!=px[2] || py[0]!=py[1] || px[1]<=px[0] || py[2]<=py[0] ||
            aq[0]!=aq[1] || aq[0]!=aq[2];
        rectangle_left <= (px[0]+16'd7)>>4;
        rectangle_right <= (px[1]-16'd9)>>4;
        rectangle_underflow<=px[1]<9;
        rectangle_empty<=rectangle_underflow || rectangle_left>rectangle_right;
        exclusive_max_y<=max_y-16'd1;
    end
    reg [1:0] validation_kind;
    reg [31:0] validation_data;
    reg [17:0] validation_q;
    always @(posedge clk) begin
        if(load) case(load_word[1:0])
            0: begin px[load_word[3:2]]<=load_data[15:0]; py[load_word[3:2]]<=load_data[31:16]; end
            1: aq[load_word[3:2]]<=load_data[17:0];
            2: au[load_word[3:2]]<=load_data[17:0];
            3: av[load_word[3:2]]<=load_data[17:0];
        endcase
        if(reset) begin input_error<=0; validation_pending<=0; end
        else begin
            validation_pending<=load;
            if(load) begin
                validation_kind<=load_word[1:0]; validation_data<=load_data;
                validation_first<=load_word==0; validation_q<=aq[load_word[3:2]];
            end
            if(validation_pending) begin
                case(validation_kind)
                    0: begin
                        if(validation_first) input_error<=validation_data[15:0]>4096 || validation_data[31:16]>7680;
                        else if(validation_data[15:0]>4096 || validation_data[31:16]>7680) input_error<=1;
                    end
                    1: if(validation_data<4 || validation_data>262143) input_error<=1;
                    default: if(validation_data>{14'd0,validation_q}) input_error<=1;
                endcase
            end
        end
    end
    always @(posedge clk) begin
        if (reset) begin
            state <= ST_0;
            done <= 0; invalid<=0; degenerate<=0;
            busy <= 0;
            div_start <= 0;
            multiply_wait <= 0;
            edge_no <= 0;
            component <= 0;
            descriptor_write <= 0;
        end else begin
            done<=0;
            div_start <= 0;
            descriptor_write <= 0;
            write_word<=0; write_data<=0;
            multiply_wait<=0;
                state<=0;
                case (1'b1)  // synthesis parallel_case
                    state[0]: begin
                        state<=49'd1<<0;
 if(start) begin
                        busy<=1; invalid<=0; degenerate<=0;
                        store_word(17,{8'b0,rectangle_right,rectangle_left,rectangle,color_key,texture_id});
                        state<=ST_1;
                    end
                    end
                    state[1]: begin
                        state<=49'd1<<1;
 begin invalid<=input_error || (rectangle && rectangle_invalid); state<=(input_error || (rectangle && rectangle_invalid)) ? ST_48 : ST_29; end
                    end
                    state[23]: begin
                        state<=49'd1<<23;
 state <= ST_31;  // registered coordinate differences
                    end
                    state[25]: begin
                        state<=49'd1<<25;
 if(multiply_wait<2) multiply_wait<=multiply_wait+1'b1; else begin
                        tmp   <= product;
                        state <= ST_32;
                    end
                    end
                    state[26]: begin
                        state<=49'd1<<26;
 if(multiply_wait<2) multiply_wait<=multiply_wait+1'b1; else begin
                        area  <= tmp - product;
                        state <= ST_33;
                    end
                    end
                    state[27]: begin
                        state<=49'd1<<27;
 begin
                        if (area < 16 || (rectangle && rectangle_empty)) begin degenerate<=1; state <= ST_48; end
                        else begin
                            state <= ST_50;
                        end
                    end
                    end
                    state[28]: begin
                        state<=49'd1<<28;
 if(multiply_wait<3) multiply_wait<=multiply_wait+1'b1; else begin
                        store_word(5 + {edge_no, 1'b0}, {current_b, current_a});
                        tmp   <= product;
                        state <= ST_35;
                    end
                    end
                    state[29]: begin
                        state<=49'd1<<29;
 if(multiply_wait<2) multiply_wait<=multiply_wait+1'b1; else begin
                        edge_constant <= tmp - product;
                        state <= ST_36;
                    end
                    end
                    state[30]: begin
                        state<=49'd1<<30;
 begin
                        // Bias adjustment is registered separately from the product
                        // subtraction and edge-coordinate selection.
                        store_word(6 + {edge_no, 1'b0},
                                   edge_constant - (edge_inclusive ? 32'd0 : 32'd1));
                        if (edge_no == 2) begin
                            component <= 0;
                            state <= ST_38;
                        end else begin
                            edge_no <= edge_no + 1'b1;
                            state   <= ST_34;
                        end
                    end
                    end
                    state[31]: begin
                        state<=49'd1<<31;
 begin
                        case (component[2:1])
                            0: begin
                                a0 <= aq[0];
                                a1 <= aq[1];
                                a2 <= aq[2];
                            end
                            1: begin
                                a0 <= au[0];
                                a1 <= au[1];
                                a2 <= au[2];
                            end
                            default: begin
                                a0 <= av[0];
                                a1 <= av[1];
                                a2 <= av[2];
                            end
                        endcase
                        state <= ST_39;
                    end
                    end
                    state[32]: begin
                        state<=49'd1<<32;
 state <= component[0] ? ST_42 : ST_40;
                    end
                    state[33]: begin
                        state<=49'd1<<33;
 if(multiply_wait<2) multiply_wait<=multiply_wait+1'b1; else begin
                        tmp   <= product;
                        state <= ST_41;
                    end
                    end
                    state[35]: begin
                        state<=49'd1<<35;
 if(multiply_wait<2) multiply_wait<=multiply_wait+1'b1; else begin
                        tmp   <= product;
                        state <= ST_43;
                    end
                    end
                    state[34]: begin
                        state<=49'd1<<34;
 if(multiply_wait<2) multiply_wait<=multiply_wait+1'b1; else begin numerator_work <= (tmp-product)<<<16; state<=ST_44; end
                    end
                    state[36]: begin
                        state<=49'd1<<36;
 if(multiply_wait<2) multiply_wait<=multiply_wait+1'b1; else begin numerator_work <= (tmp-product)<<<16; state<=ST_44; end
                    end
                    state[37]: begin
                        state<=49'd1<<37;
 divide(numerator_work, {32'd0,area}, ST_83);
                    end
                    state[38]: begin
                        state<=49'd1<<38;
 begin
                        store_word(11 + component, quotient[31:0]);
                        if (quotient > 64'sh7fffffff || quotient < -64'sh80000000)
                            invalid <= 1;
                        if (component == 5) state <= ST_48;
                        else begin
                            component <= component + 1'b1;
                            state <= ST_38;
                        end
                    end
                    end
                    state[39]: begin
                        state<=49'd1<<39;
 begin done<=1; busy<=0; state<=ST_0; end
                    end
                    state[40]: begin
                        state<=49'd1<<40;
 begin
                        store_word(0, {exclusive_max_y, min_y});
                        state <= ST_51;
                    end
                    end
                    state[41]: begin
                        state<=49'd1<<41;
 begin
                        store_word(1, {py[0], px[0]});
                        state <= ST_52;
                    end
                    end
                    state[42]: begin
                        state<=49'd1<<42;
 begin
                        store_word(2, aq[0]);
                        state <= ST_53;
                    end
                    end
                    state[43]: begin
                        state<=49'd1<<43;
 begin
                        store_word(3, au[0]);
                        state <= ST_54;
                    end
                    end
                    state[44]: begin
                        state<=49'd1<<44;
 begin
                        store_word(4, av[0]);
                        edge_no <= 0;
                        state   <= ST_34;
                    end
                    end
                    state[48]: begin
                        state<=49'd1<<48;
 if (div_done) state <= ST_45;
                    end
                    default: begin end
                endcase
        end
    end
    // synthesis translate_off
    always @(posedge clk)
        if (!reset && !$onehot(state))
            $fatal(1, "illegal one-hot geometry state");
    // synthesis translate_on
endmodule
