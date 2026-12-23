`timescale 1ns / 1ps
module fragments (
    input wire clk,
    reset,
    input wire clear,
    input wire [9:0] clear_x,
    input wire valid,
    input wire [9:0] x,
    input wire [2:0] face,
    input wire solid,
    input wire [15:0] base_color,
    input wire [7:0] light_gain,
    input wire texture_write,
    input wire [13:0] texture_address,
    input wire [15:0] texture_data,
    input wire signed [31:0] q,
    uq,
    vq,
    output wire write_valid,
    output wire [9:0] write_x,
    output reg [15:0] write_color
);
    localparam RENDER_WIDTH=640;
    // Even/odd banks allow both pixels of a pair to clear on one clock.
    reg [17:0] depth_even[0:RENDER_WIDTH/2-1], depth_odd[0:RENDER_WIDTH/2-1];
    reg [17:0] depth_even0, depth_odd0;
    reg odd0;
    wire [17:0] z0 = odd0 ? depth_odd0 : depth_even0;
    reg [17:0] reciprocal[0:1023];
    reg [15:0] texture0[0:4095], texture1[0:4095], texture2[0:4095];
    initial begin
        $readmemh("assets/reciprocal.hex", reciprocal);
        $readmemh("assets/texture_0.hex", texture0);
        $readmemh("assets/texture_1.hex", texture1);
        $readmemh("assets/texture_2.hex", texture2);

    end
    wire [17:0] sample_q = q[29:12];
    wire [17:0] sample_u = uq < 0 ? 18'd0 : (uq > q ? sample_q : uq[29:12]);
    wire [17:0] sample_v = vq < 0 ? 18'd0 : (vq > q ? sample_q : vq[29:12]);
    // Normalization, ROM access, multiplication and address generation have
    // separate registers. Every stage accepts a new fragment every clock.
    reg [17:0] norm0, norm1;
    reg [3:0] high_shift0, high_shift1, low_shift1;
    reg [3:0] low_shift;
    always_comb begin
        casez (norm0[17:9])
            9'b1????????: low_shift = 0;
            9'b01???????: low_shift = 1;
            9'b001??????: low_shift = 2;
            9'b0001?????: low_shift = 3;
            9'b00001????: low_shift = 4;
            9'b000001???: low_shift = 5;
            9'b0000001??: low_shift = 6;
            9'b00000001?: low_shift = 7;
            default: low_shift = 8;
        endcase
    end
    wire [17:0] normalized1 = norm1 << low_shift1;
    reg [11:0] enables;
    reg [9:0] xx[0:11];
    reg [17:0] qq[0:11];
    reg [2:0] ff[0:11];
    reg [4:0] right_shift2, right_shift3, right_shift4, right_shift5;
    reg [1:0] fine_shift6;
    reg [9:0] index2;
    reg [17:0] u0, v0, u1, v1, u2, v2, u3, v3, r3, z1, z2, z3;
    reg [35:0] pu4, pv4, pu5, pv5, pu6, pv6, pu7, pv7;
    reg [13:0] address8,address9;
    reg pass4, pass5, pass6, pass7, pass8, pass9,pass10,pass11,opaque11;
    reg [15:0] color10;
    reg [12:0] red11,blue11;
    reg [13:0] green11;
    integer j;
    assign write_valid = enables[11] && pass11 && opaque11;
    assign write_x = xx[11];
    always_comb write_color={red11[11:7],green11[12:7],blue11[11:7]};
    always @(posedge clk) begin
        if (clear) begin
            depth_even[clear_x[9:1]] <= 0;
            depth_odd[clear_x[9:1]]  <= 0;
        end else if (write_valid) begin
            if (xx[11][0]) depth_odd[xx[11][9:1]] <= qq[11];
            else depth_even[xx[11][9:1]] <= qq[11];
        end
        if (valid) begin
            depth_even0 <= depth_even[x[9:1]];
            depth_odd0 <= depth_odd[x[9:1]];
            odd0 <= x[0];
        end
        r3 <= reciprocal[index2];
        if(texture_write) case(texture_address[13:12])
            0: texture0[texture_address[11:0]]<=texture_data;
            1: texture1[texture_address[11:0]]<=texture_data;
            2: texture2[texture_address[11:0]]<=texture_data;
            default: begin end
        endcase
        address9<=address8;
        red11<=color10[15:11]*light_gain;
        green11<=color10[10:5]*light_gain;
        blue11<=color10[4:0]*light_gain;
        // A discarded texel must suppress BOTH color and depth writes.
        opaque11<=!ff[10][2] || color10!=16'd0;
        if(solid) color10<=base_color;
        else case(address9[13:12])
            0: color10<=texture0[address9[11:0]];
            1: color10<=texture1[address9[11:0]];
            default: color10<=texture2[address9[11:0]];
        endcase
        if (reset) enables <= 0;
        else begin
            enables <= {enables[10:0], valid && q > 0};
            xx[0] <= x;
            qq[0] <= sample_q;
            ff[0] <= face;
            // Material is owned by the span engine and held through its
            // twelve-clock drain. It is stable until all these pixels retire.
            // First normalize by either zero or nine bits, then determine the
            // remaining shift in a separate cycle (a nine-bit priority encoder).
            norm0 <= |sample_q[17:9] ? sample_q : sample_q << 9;
            high_shift0 <= |sample_q[17:9] ? 4'd0 : 4'd9;
            u0 <= sample_u;
            v0 <= sample_v;
            norm1 <= norm0;
            low_shift1 <= low_shift;
            high_shift1 <= high_shift0;
            u1 <= u0;
            v1 <= v0;
            z1 <= z0;
            index2 <= normalized1[16:7];
            right_shift2 <= 5'd28 - ({1'b0, high_shift1} + {1'b0, low_shift1});
            u2 <= u1;
            v2 <= v1;
            z2 <= z1;
            u3 <= u2;
            v3 <= v2;
            z3 <= z2;
            right_shift3 <= right_shift2;
            pu4 <= u3 * r3;
            pv4 <= v3 * r3;
            right_shift4 <= right_shift3;
            pass4 <= qq[3] > z3;
            // Explicit fabric registers isolate DSP output delay from shifts.
            pu5 <= pu4;
            pv5 <= pv4;
            right_shift5 <= right_shift4;
            pass5 <= pass4;
            pu6 <= pu5 >> {right_shift5[4:2], 2'b00};
            pv6 <= pv5 >> {right_shift5[4:2], 2'b00};
            fine_shift6 <= right_shift5[1:0];
            pass6 <= pass5;
            pu7 <= pu6 >> fine_shift6;
            pv7 <= pv6 >> fine_shift6;
            pass7 <= pass6;
            address8 <= {ff[7][1:0], (|pv7[35:6] ? 6'd63 : pv7[5:0]), (|pu7[35:6] ? 6'd63 : pu7[5:0])};
            pass8 <= pass7;
            pass9 <= pass8;
            pass10<=pass9;
            pass11<=pass10;
            for (j = 1; j < 12; j = j + 1) begin
                xx[j] <= xx[j-1];
                qq[j] <= qq[j-1];
                ff[j] <= ff[j-1];
            end
        end
    end
    // synthesis translate_off
    reg [24:0] previous_material;
    always @(posedge clk) begin
        previous_material<={solid,light_gain,base_color};
        if(!reset && (|enables) && previous_material!={solid,light_gain,base_color})
            $fatal(1,"span material changed before shader drain");
    end
    always @(posedge clk)
        if (!reset && clear && (clear_x[0] || clear_x >= RENDER_WIDTH))
            $fatal(1, "depth clear must address an even pixel pair");
    // synthesis translate_on
endmodule
