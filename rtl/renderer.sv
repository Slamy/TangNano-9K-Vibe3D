`timescale 1ns / 1ps
module renderer (
    input wire clk,
    reset,
    frame_start,
    input wire line_start,
    input wire [8:0] line_y,
    output wire geometry_ready,
    output reg busy,
    done,
    output wire write_valid,
    output wire [9:0] write_x,
    output wire [15:0] write_color,
    output wire write_pair,
    output reg [12:0] cycles,
    output reg [12:0] max_cycles
);
    reg [3:0] triangle;
    wire tri_valid;
    reg signed [15:0] ax[0:2], by[0:2], ox, oy;
    reg signed [31:0] ec[0:2], gx[0:2], gy[0:2];
    reg [17:0] base[0:2];
    reg [4:0] fetch_word;
    wire [31:0] descriptor;
    reg [31:0] fetched_data;
    reg fetch_issuing;
    reg [1:0] fetch_valid;
    reg [4:0] fetch_tag1, fetch_tag2;
    always @(posedge clk) begin
        fetched_data <= descriptor;
        fetch_tag1   <= fetch_word;
        fetch_tag2   <= fetch_tag1;
        if (reset) fetch_valid <= 0;
        else fetch_valid <= {fetch_valid[0], state[3] && fetch_issuing};
    end
    geometry setup (
        .clk(clk),
        .reset(reset),
        .start(frame_start),
        .ready(geometry_ready),
        .busy(),
        .triangle(triangle),
        .valid(tri_valid),
        .descriptor_address({triangle, fetch_word}),
        .descriptor_data(descriptor)
    );
    localparam integer STATE_COUNT = 22;
    localparam [STATE_COUNT-1:0] ST_0 = 22'd1 << 0;
    localparam [STATE_COUNT-1:0] ST_1 = 22'd1 << 1;
    localparam [STATE_COUNT-1:0] ST_2 = 22'd1 << 2;
    localparam [STATE_COUNT-1:0] ST_3 = 22'd1 << 3;
    localparam [STATE_COUNT-1:0] ST_4 = 22'd1 << 4;
    localparam [STATE_COUNT-1:0] ST_5 = 22'd1 << 5;
    localparam [STATE_COUNT-1:0] ST_6 = 22'd1 << 6;
    localparam [STATE_COUNT-1:0] ST_7 = 22'd1 << 7;
    localparam [STATE_COUNT-1:0] ST_10 = 22'd1 << 8;
    localparam [STATE_COUNT-1:0] ST_11 = 22'd1 << 9;
    localparam [STATE_COUNT-1:0] ST_12 = 22'd1 << 10;
    localparam [STATE_COUNT-1:0] ST_13 = 22'd1 << 11;
    localparam [STATE_COUNT-1:0] ST_14 = 22'd1 << 12;
    localparam [STATE_COUNT-1:0] ST_15 = 22'd1 << 13;
    localparam [STATE_COUNT-1:0] ST_16 = 22'd1 << 14;
    localparam [STATE_COUNT-1:0] ST_20 = 22'd1 << 15;
    localparam [STATE_COUNT-1:0] ST_21 = 22'd1 << 16;
    localparam [STATE_COUNT-1:0] ST_22 = 22'd1 << 17;
    localparam [STATE_COUNT-1:0] ST_23 = 22'd1 << 18;
    localparam [STATE_COUNT-1:0] ST_24 = 22'd1 << 19;
    localparam [STATE_COUNT-1:0] ST_25 = 22'd1 << 20;
    localparam [STATE_COUNT-1:0] ST_30 = 22'd1 << 21;
    // Explicit one-hot bits keep decode out of arithmetic and write enables.
    reg [STATE_COUNT-1:0] state;
    reg [8:0] y;
    reg [9:0] clear_x, pixel_x;
    reg [1:0] edge_no, component;
    reg [9:0] xmin, xmax;
    reg signed [31:0] d;
    reg signed [31:0] edge_partial, selected_c;
    reg signed [15:0] selected_a;
    reg edge_positive;
    reg signed [31:0] selected_origin_base;
    always @(posedge clk) begin
        selected_a <= ax[edge_no];
        selected_c <= ec[edge_no];
        edge_positive <= selected_a > 0;
        selected_origin_base <= $signed({2'b0, base[component], 12'b0});
    end
    reg signed [47:0] tmp;
    reg signed [47:0] origin_sum;
    reg signed [31:0] accum[0:2];
    reg [3:0] drain;
    wire signed [31:0] sub_y = $signed({1'b0, y, 4'b1000});
    wire signed [31:0] sub_x = (xmin <<< 4) + 8;
    reg signed [31:0] select_a;
    reg signed [15:0] select_b;
    reg signed [47:0] product;
    reg signed [31:0] mul_a;
    reg signed [15:0] mul_b;
    always @(posedge clk) begin
        mul_a   <= select_a;
        mul_b   <= select_b;
        product <= mul_a * mul_b;
    end
    reg [1:0] multiply_wait;
    wire multiply_state = state[8] || state[16] || state[17];
    always_comb begin
        select_a = 0;
        select_b = 0;
        case (1'b1)  // synthesis parallel_case
            state[8]: begin
                select_a = by[edge_no];
                select_b = sub_y;
            end
            state[16]: begin
                select_a = gx[component];
                select_b = sub_x - $signed(ox);
            end
            state[17]: begin
                select_a = gy[component];
                select_b = sub_y - $signed(oy);
            end
            default: begin
            end
        endcase
    end
    reg div_start;
    reg signed [63:0] div_num, div_den;
    wire div_done;
    wire signed [63:0] quotient, remainder;
    divider #(
        .DIVISOR_WIDTH  (32),
        .NUMERATOR_WIDTH(32)
    ) edge_div (
        .clk(clk),
        .reset(reset),
        .start(div_start),
        .numerator(div_num),
        .denominator(div_den),
        .busy(),
        .done(div_done),
        .quotient(quotient),
        .remainder(remainder)
    );
    reg signed [31:0] bound_quotient, rounded_bound;
    reg round_up, round_down, bound_low, bound_high, bound_updates;
    wire shader_write;
    wire [9:0] shader_x;
    wire [15:0] shader_color;
    wire clearing = state[1];
    fragments shader (
        .clk(clk),
        .reset(reset),
        .clear(clearing),
        .clear_x(clear_x),
        .valid(state[19]),
        .x(pixel_x),
        .face(triangle[3:1]),
        .q(accum[0]),
        .uq(accum[1]),
        .vq(accum[2]),
        .write_valid(shader_write),
        .write_x(shader_x),
        .write_color(shader_color)
    );
    assign write_valid = clearing || shader_write;
    assign write_x = clearing ? clear_x : shader_x;
    assign write_color = clearing ? 16'h0000 : shader_color;
    assign write_pair = clearing;
    always @(posedge clk) begin
        if (reset) begin
            state <= ST_0;
            busy <= 0;
            done <= 0;
            div_start <= 0;
            triangle <= 0;
            clear_x <= 0;
            cycles <= 0;
            max_cycles <= 0;
            edge_no <= 0;
            component <= 0;
            multiply_wait <= 0;
            fetch_issuing <= 0;
            fetch_word <= 0;
        end else begin
            div_start <= 0;
            done <= 0;
            if (busy) cycles <= cycles + 1'b1;
            if (multiply_state && multiply_wait < 2) multiply_wait <= multiply_wait + 1'b1;
            else begin
                multiply_wait <= 0;
                case (1'b1)  // synthesis parallel_case
                    state[0]:
                    if (line_start && geometry_ready) begin
                        busy <= 1;
                        y <= line_y;
                        clear_x <= 0;
                        cycles <= 0;
                        state <= ST_1;
                    end
                    state[1]:
                    if (clear_x == 718) begin
                        triangle <= 0;
                        state <= ST_2;
                    end else clear_x <= clear_x + 2'd2;
                    state[2]:
                    if (!tri_valid) state <= ST_30;
                    else begin
                        fetch_word <= 0;
                        fetch_issuing <= 1;
                        state <= ST_3;
                    end
                    state[3]: begin
                        // Issue one word every clock, carrying its index alongside
                        // the RAM/output-register pipeline. Consume one word/clock.
                        if (fetch_issuing) begin
                            if (fetch_word == 16) fetch_issuing <= 0;
                            else fetch_word <= fetch_word + 1'b1;
                        end
                        if (fetch_valid[1]) begin
                            case (fetch_tag2)
                                1: begin
                                    ox <= fetched_data[15:0];
                                    oy <= fetched_data[31:16];
                                end
                                2:  base[0] <= fetched_data[17:0];
                                3:  base[1] <= fetched_data[17:0];
                                4:  base[2] <= fetched_data[17:0];
                                5: begin
                                    ax[0] <= fetched_data[15:0];
                                    by[0] <= fetched_data[31:16];
                                end
                                6:  ec[0] <= fetched_data;
                                7: begin
                                    ax[1] <= fetched_data[15:0];
                                    by[1] <= fetched_data[31:16];
                                end
                                8:  ec[1] <= fetched_data;
                                9: begin
                                    ax[2] <= fetched_data[15:0];
                                    by[2] <= fetched_data[31:16];
                                end
                                10: ec[2] <= fetched_data;
                                11: gx[0] <= fetched_data;
                                12: gy[0] <= fetched_data;
                                13: gx[1] <= fetched_data;
                                14: gy[1] <= fetched_data;
                                15: gx[2] <= fetched_data;
                                16: gy[2] <= fetched_data;
                                default: begin
                                end
                            endcase
                            if (fetch_tag2 == 0 && ($signed(
                                    sub_y[15:0]
                                ) < $signed(
                                    fetched_data[15:0]
                                ) || $signed(
                                    sub_y[15:0]
                                ) > $signed(
                                    fetched_data[31:16]
                                )))
                                state <= ST_30;
                            else if (fetch_tag2 == 16) begin
                                xmin <= 0;
                                xmax <= 719;
                                edge_no <= 0;
                                state <= ST_10;
                            end
                        end
                    end
                    state[8]: begin
                        edge_partial <= product[31:0] + selected_c;
                        state <= ST_7;
                    end
                    state[7]: begin
                        d <= edge_partial + ($signed(selected_a) * 32'sd8);
                        state <= ST_11;
                    end
                    state[9]: begin
                        if (selected_a == 0) begin
                            if (d < 0) state <= ST_30;
                            else state <= ST_14;
                        end else begin
                            div_num <= edge_positive ? -d : d;
                            div_den <= edge_positive ? ($signed(
                                selected_a
                            ) * 64'sd16) : -($signed(
                                selected_a
                            ) * 64'sd16);
                            div_start <= 1;
                            state <= ST_12;
                        end
                    end
                    state[10]:
                    if (div_done) begin
                        bound_quotient <= quotient[31:0];
                        round_up <= !div_num[63] && remainder != 0;
                        round_down <= div_num[63] && remainder != 0;
                        state <= ST_13;
                    end
                    state[11]: begin
                        rounded_bound<=edge_positive ? bound_quotient+{31'b0,round_up} : bound_quotient-{31'b0,round_down};
                        state <= ST_15;
                    end
                    state[13]: begin
                        bound_low <= rounded_bound < 0;
                        bound_high <= rounded_bound > 719;
                        bound_updates <= edge_positive ? rounded_bound > $signed(
                            {22'b0, xmin}
                        ) : rounded_bound < $signed(
                            {22'b0, xmax}
                        );
                        state <= ST_16;
                    end
                    state[14]: begin
                        if (edge_positive) begin
                            if (bound_high) state <= ST_30;
                            else begin
                                if (bound_updates) xmin <= rounded_bound;
                                state <= ST_14;
                            end
                        end else begin
                            if (bound_low) state <= ST_30;
                            else begin
                                if (bound_updates) xmax <= rounded_bound;
                                state <= ST_14;
                            end
                        end
                    end
                    state[12]:
                    if (edge_no == 2) state <= ST_20;
                    else begin
                        edge_no <= edge_no + 1'b1;
                        state   <= ST_10;
                    end
                    state[15]:
                    if (xmin > xmax) state <= ST_30;
                    else begin
                        component <= 0;
                        state <= ST_21;
                    end
                    state[16]: begin
                        tmp   <= product;
                        state <= ST_22;
                    end
                    state[17]: begin
                        origin_sum <= tmp + product;
                        state <= ST_23;
                    end
                    state[18]: begin
                        accum[component] <= selected_origin_base + $signed(origin_sum[35:4]);
                        if (component == 2) begin
                            pixel_x <= xmin[9:0];
                            state   <= ST_24;
                        end else begin
                            component <= component + 1'b1;
                            state <= ST_21;
                        end
                    end
                    state[19]: begin
                        accum[0] <= accum[0] + gx[0];
                        accum[1] <= accum[1] + gx[1];
                        accum[2] <= accum[2] + gx[2];
                        if (pixel_x == xmax) begin
                            drain <= 0;
                            state <= ST_25;
                        end else pixel_x <= pixel_x + 1'b1;
                    end
                    state[20]: if (drain == 11) state <= ST_30;
 else drain <= drain + 1'b1;
                    state[21]:
                    if (triangle == 11) begin
                        busy  <= 0;
                        done  <= 1;
                        state <= ST_0;
                        if (cycles > max_cycles) max_cycles <= cycles;
                    end else begin
                        triangle <= triangle + 1'b1;
                        state <= ST_2;
                    end
                    default:   state <= ST_0;
                endcase
            end
        end
    end
    // synthesis translate_off
    always @(posedge clk)
        if (!reset && !$onehot(state))
            $fatal(1, "illegal one-hot renderer state");
    // synthesis translate_on
endmodule
