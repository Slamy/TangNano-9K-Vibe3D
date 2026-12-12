`timescale 1ns / 1ps
// Frame setup: Q12 model coordinates, Q4 screen positions, Q18 inverse z.
// Plane gradients retain twelve extra fractional bits (Q30 per pixel).
module geometry (
    input wire clk,
    reset,
    start,
    output reg ready,
    busy,
    input wire [3:0] triangle,
    output wire valid,
    input wire [8:0] descriptor_address,
    output reg [31:0] descriptor_data
);
    (* ram_style="block" *) reg signed [15:0] sine[0:511]  /* synthesis syn_romstyle="block_rom" */;
    initial $readmemh("/home/andre/Programmieren/Vibe3D/assets/sine.hex", sine);
    // 512 angular samples give half-speed rotation with a new pose each frame.
    reg [8:0] phase_x, phase_y;
    wire [8:0] angle_x = phase_x;
    wire [8:0] angle_y = phase_y;
    wire [8:0] sine_address = state[3] ? angle_x+9'd128 :
        state[5] ? angle_y : state[7] ? angle_y+9'd128 : angle_x;
    reg signed [15:0] sine_value;
    always @(posedge clk) sine_value <= sine[sine_address];
    reg signed [15:0] sx, cx, sy, cy;
    reg signed [15:0] vx[0:7], vy[0:7];
    reg [17:0] vq[0:7];
    reg tv[0:11];
    // One synchronous, word-addressed table replaces replicated asynchronous
    // multiport arrays. Each triangle has 17 words in a 32-word address slot.
    // 0: ymax/ymin; 1: y0/x0; 2..4: q0/uq0/vq0;
    // 5..10: three (B/A, C) edge pairs; 11..16: qx/qy/ux/uy/vx/vy.
    (* ram_style="block" *) reg [31:0] descriptors[0:511]  /* synthesis syn_ramstyle="block_ram" */;
    reg descriptor_write;
    reg [8:0] write_address;
    reg [31:0] write_data;
    always @(posedge clk) begin
        if (descriptor_write) descriptors[write_address] <= write_data;
        descriptor_data <= descriptors[descriptor_address];
    end
    assign valid = tv[triangle] && ready;

    function automatic [2:0] corner(input [2:0] face, input [1:0] n);
        begin
            case (face)
                0:
                case (n)
                    0: corner = 0;
                    1: corner = 2;
                    2: corner = 3;
                    3: corner = 1;
                endcase
                1:
                case (n)
                    0: corner = 4;
                    1: corner = 5;
                    2: corner = 7;
                    3: corner = 6;
                endcase
                2:
                case (n)
                    0: corner = 0;
                    1: corner = 4;
                    2: corner = 6;
                    3: corner = 2;
                endcase
                3:
                case (n)
                    0: corner = 1;
                    1: corner = 3;
                    2: corner = 7;
                    3: corner = 5;
                endcase
                4:
                case (n)
                    0: corner = 0;
                    1: corner = 1;
                    2: corner = 5;
                    3: corner = 4;
                endcase
                default:
                case (n)
                    0: corner = 2;
                    1: corner = 6;
                    2: corner = 7;
                    3: corner = 3;
                endcase
            endcase
        end
    endfunction
    function automatic signed [15:0] min3(input signed [15:0] a, b, c);
        min3 = a < b ? (a < c ? a : c) : (b < c ? b : c);
    endfunction
    function automatic signed [15:0] max3(input signed [15:0] a, b, c);
        max3 = a > b ? (a > c ? a : c) : (b > c ? b : c);
    endfunction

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
    reg [2:0] vertex;
    reg [3:0] setup_triangle;
    reg [1:0] edge_no;
    reg [2:0] component;
    reg signed [15:0] model_x, model_y, model_z, tx, ty, tz, camera_z;
    reg signed [35:0] tmp;
    reg signed [52:0] numerator_work;
    reg signed [31:0] area;
    reg signed [15:0] px[0:2], py[0:2];
    reg signed [31:0] aq[0:2], au[0:2], av[0:2];
    reg signed [31:0] a0, a1, a2;
    reg signed [15:0] dx10, dx20, dy10, dy20;
    reg signed [17:0] da10, da20;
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
    reg signed [15:0] min_pair, max_pair, min_y, max_y;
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
    wire [2:0] i0 = corner(setup_triangle[3:1], 0);
    wire [2:0] i1 = corner(setup_triangle[3:1], setup_triangle[0] ? 2 : 1);
    wire [2:0] i2 = corner(setup_triangle[3:1], setup_triangle[0] ? 3 : 2);

    // All model, subpixel and inverse-depth differences fit signed 18 bits
    // for the bounded cube. Use one DSP rather than a 32x32 multiplier.
    reg signed [17:0] select_a, select_b;
    reg signed [35:0] product;
    reg signed [17:0] mul_a;
    reg signed [17:0] mul_b;
    always @(posedge clk) begin
        mul_a   <= select_a;
        mul_b   <= select_b;
        product <= mul_a * mul_b;
    end
    reg [1:0] multiply_wait;
    wire multiply_state=state[9] || state[10] || state[11] || state[12] || state[13] ||
        state[14] || state[15] || state[16] || state[17] || state[19] || state[25] || state[26] ||
        state[28] || state[29] || state[33] || state[34] || state[35] || state[36];
    always_comb begin
        select_a = 0;
        select_b = 0;
        case (1'b1)  // synthesis parallel_case
            state[9]: begin
                select_a = model_x;
                select_b = cy;
            end
            state[10]: begin
                select_a = model_z;
                select_b = sy;
            end
            state[11]: begin
                select_a = model_z;
                select_b = cy;
            end
            state[12]: begin
                select_a = model_x;
                select_b = sy;
            end
            state[13]: begin
                select_a = model_y;
                select_b = cx;
            end
            state[14]: begin
                select_a = tz;
                select_b = sx;
            end
            state[15]: begin
                select_a = model_y;
                select_b = sx;
            end
            state[16]: begin
                select_a = tz;
                select_b = cx;
            end
            state[17]: begin
                select_a = tx;
                select_b = 5400;
            end
            state[19]: begin
                select_a = -ty;
                select_b = 6400;
            end
            state[25]: begin
                select_a = dx10;
                select_b = dy20;
            end
            state[26]: begin
                select_a = dx20;
                select_b = dy10;
            end
            state[28]: begin
                select_a = px[edge_no];
                select_b = py[next_edge];
            end
            state[29]: begin
                select_a = px[next_edge];
                select_b = py[edge_no];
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
                select_a = dx10;
                select_b = da20;
            end
            state[36]: begin
                select_a = dx20;
                select_b = da10;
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
        .DIVISOR_WIDTH  (32),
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
            write_address <= {setup_triangle, word_no};
            write_data <= data;
        end
    endtask
    integer k;
    always @(posedge clk) begin
        if (reset) begin
            state <= ST_0;
            ready <= 0;
            busy <= 0;
            phase_x <= 0;
            phase_y <= 0;
            div_start <= 0;
            multiply_wait <= 0;
            setup_triangle <= 0;
            vertex <= 0;
            edge_no <= 0;
            component <= 0;
            descriptor_write <= 0;
            for (k = 0; k < 12; k = k + 1) tv[k] <= 0;
        end else begin
            div_start <= 0;
            descriptor_write <= 0;
            if (multiply_state && multiply_wait < 2) multiply_wait <= multiply_wait + 1'b1;
            else begin
                multiply_wait <= 0;
                case (1'b1)  // synthesis parallel_case
                    state[0]:
                    if (start) begin
                        ready <= 0;
                        busy  <= 1;
                        state <= ST_1;
                    end
                    state[1]:  state <= ST_3;
                    state[3]: begin
                        sx <= sine_value;
                        state <= ST_4;
                    end
                    state[4]: begin
                        cx <= sine_value;
                        state <= ST_5;
                    end
                    state[5]:  state <= ST_6;
                    state[6]: begin
                        sy <= sine_value;
                        state <= ST_7;
                    end
                    state[7]:  state <= ST_8;
                    state[8]: begin
                        cy <= sine_value;
                        vertex <= 0;
                        state <= ST_2;
                    end
                    state[2]: begin
                        model_x <= vertex[0] ? 4096 : -4096;
                        model_y <= vertex[1] ? 4096 : -4096;
                        model_z <= vertex[2] ? 4096 : -4096;
                        state   <= ST_10;
                    end
                    state[9]: begin
                        tmp   <= product;
                        state <= ST_11;
                    end
                    state[11]: begin
                        tmp   <= product;
                        state <= ST_13;
                    end
                    state[13]: begin
                        tmp   <= product;
                        state <= ST_15;
                    end
                    state[15]: begin
                        tmp   <= product;
                        state <= ST_17;
                    end
                    state[10]: begin
                        tx <= (tmp + product) >>> 14;
                        state <= ST_12;
                    end
                    state[12]: begin
                        tz <= (tmp - product) >>> 14;
                        state <= ST_14;
                    end
                    state[14]: begin
                        ty <= (tmp - product) >>> 14;
                        state <= ST_16;
                    end
                    state[16]: begin
                        camera_z <= ((tmp + product) >>> 14) + 20480;
                        state <= ST_18;
                    end
                    state[17]: divide(product, {{48{camera_z[15]}}, camera_z}, ST_80);
                    state[18]: begin
                        vx[vertex] <= 5760 + quotient;
                        state <= ST_20;
                    end
                    state[19]: divide(product, {{48{camera_z[15]}}, camera_z}, ST_81);
                    state[20]: begin
                        vy[vertex] <= 3840 + quotient;
                        state <= ST_22;
                    end
                    state[21]: divide(64'd1073741824, {{48{camera_z[15]}}, camera_z}, ST_82);
                    state[22]: begin
                        vq[vertex] <= quotient[17:0];
                        if (vertex == 7) begin
                            setup_triangle <= 0;
                            state <= ST_30;
                        end else begin
                            vertex <= vertex + 1'b1;
                            state  <= ST_2;
                        end
                    end
                    state[24]: begin
                        px[0] <= vx[i0];
                        px[1] <= vx[i1];
                        px[2] <= vx[i2];
                        py[0] <= vy[i0];
                        py[1] <= vy[i1];
                        py[2] <= vy[i2];
                        aq[0] <= $signed({1'b0, vq[i0]});
                        aq[1] <= $signed({1'b0, vq[i1]});
                        aq[2] <= $signed({1'b0, vq[i2]});
                        au[0] <= 0;
                        au[1] <= vq[i1];
                        au[2] <= setup_triangle[0] ? 0 : vq[i2];
                        av[0] <= 0;
                        av[1] <= setup_triangle[0] ? vq[i1] : 0;
                        av[2] <= vq[i2];
                        tv[setup_triangle] <= 0;
                        state <= ST_29;
                    end
                    state[23]: state <= ST_31;  // registered coordinate differences
                    state[25]: begin
                        tmp   <= product;
                        state <= ST_32;
                    end
                    state[26]: begin
                        area  <= tmp - product;
                        state <= ST_33;
                    end
                    state[27]: begin
                        if (area < 16) state <= ST_48;
                        else begin
                            tv[setup_triangle] <= 1;
                            state <= ST_50;
                        end
                    end
                    state[28]: begin
                        store_word(5 + {edge_no, 1'b0}, {current_b, current_a});
                        tmp   <= product;
                        state <= ST_35;
                    end
                    state[29]: begin
                        edge_constant <= tmp - product;
                        state <= ST_36;
                    end
                    state[30]: begin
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
                    state[31]: begin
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
                    state[32]: state <= component[0] ? ST_42 : ST_40;
                    state[33]: begin
                        tmp   <= product;
                        state <= ST_41;
                    end
                    state[35]: begin
                        tmp   <= product;
                        state <= ST_43;
                    end
                    state[34], state[36]: begin
                        numerator_work <= (tmp - product) <<< 16;
                        state <= ST_44;
                    end
                    state[37]: divide(numerator_work, {{32{area[31]}}, area}, ST_83);
                    state[38]: begin
                        store_word(11 + component, quotient[31:0]);
                        if (quotient > 64'sh7fffffff || quotient < -64'sh80000000)
                            tv[setup_triangle] <= 0;
                        if (component == 5) state <= ST_48;
                        else begin
                            component <= component + 1'b1;
                            state <= ST_38;
                        end
                    end
                    state[39]:
                    if (setup_triangle == 11) begin
                        ready <= 1;
                        busy <= 0;
                        phase_x <= phase_x + 9'd1;
                        phase_y <= phase_y + 9'd3;
                        state <= ST_0;
                    end else begin
                        setup_triangle <= setup_triangle + 1'b1;
                        state <= ST_30;
                    end
                    state[40]: begin
                        store_word(0, {max_y, min_y});
                        state <= ST_51;
                    end
                    state[41]: begin
                        store_word(1, {py[0], px[0]});
                        state <= ST_52;
                    end
                    state[42]: begin
                        store_word(2, aq[0]);
                        state <= ST_53;
                    end
                    state[43]: begin
                        store_word(3, au[0]);
                        state <= ST_54;
                    end
                    state[44]: begin
                        store_word(4, av[0]);
                        edge_no <= 0;
                        state   <= ST_34;
                    end
                    state[45]: if (div_done) state <= ST_19;
                    state[46]: if (div_done) state <= ST_21;
                    state[47]: if (div_done) state <= ST_23;
                    state[48]: if (div_done) state <= ST_45;
                    default:   state <= ST_0;
                endcase
            end
        end
    end
    // synthesis translate_off
    always @(posedge clk)
        if (!reset && !$onehot(state))
            $fatal(1, "illegal one-hot geometry state");
    // synthesis translate_on
endmodule
