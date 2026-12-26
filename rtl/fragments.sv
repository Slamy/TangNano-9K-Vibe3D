`include "rtl/render_config.svh"
`timescale 1ns / 1ps
module fragments #(parameter DITHER=1) (
    input wire clk,
    reset,
    input wire clear,
    input wire [9:0] clear_x,
    input wire valid,
    input wire [9:0] x,
    input wire [1:0] y_low,
    input wire [2:0] face,
    input wire solid,
    input wire [15:0] base_color,
    input wire [15:0] background,
    input wire [7:0] light_gain,
    input wire gouraud,vertex_color,
    input wire [7:0] pixel_light,pixel_blue,
    input wire wrap_uv,
    input wire [20:0] wrap_region,
    input wire fog_enabled,fog_write,fog_bank,
    input wire [3:0] fog_shift,
    input wire [5:0] fog_address,
    input wire [7:0] fog_data,
    input wire texture_write,
    input wire [15:0] texture_address,
    input wire [15:0] texture_data,
    input wire signed [31:0] q,
    uq,
    vq,
    output wire write_valid,
    output wire [9:0] write_x,
    output reg [15:0] write_color
);
    localparam RENDER_WIDTH=640;
    // One true dual-port block; both full-word ports clear a pixel each.
    wire [17:0] z0;

    reg [17:0] reciprocal[0:1023];
`ifdef VIBE3D_GPU_106
    reg [7:0] atlas0[0:4095],atlas1[0:4095],atlas2[0:4095],atlas3[0:4095];
`else
    reg [7:0] atlas0[0:4095],atlas1[0:4095],atlas2[0:4095],atlas3[0:4095],atlas4[0:4095];
`endif
    reg [15:0] palette[0:255];
    initial begin
        $readmemh("assets/reciprocal.hex", reciprocal);
        $readmemh("assets/atlas_0.hex", atlas0);
        $readmemh("assets/atlas_1.hex", atlas1);
        $readmemh("assets/atlas_2.hex", atlas2);
        $readmemh("assets/atlas_3.hex", atlas3);
`ifdef VIBE3D_GPU_106
`else
        $readmemh("assets/atlas_4.hex", atlas4);
`endif
        $readmemh("assets/palette.hex", palette);


    end
    wire [17:0] sample_q = q[29:12];
    wire [17:0] sample_u = uq < 0 ? 18'd0 : (!wrap_uv && uq > q ? sample_q : uq[29:12]);
    wire [17:0] sample_v = vq < 0 ? 18'd0 : (!wrap_uv && vq > q ? sample_q : vq[29:12]);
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
    reg [35:0] pu4, pv4, pu5, pv5;
    reg [10:0] pu6,pv6;
    wire [35:0] coarse_u=pu5 >> {right_shift5[4:2],2'b00};
    wire [35:0] coarse_v=pv5 >> {right_shift5[4:2],2'b00};
    reg [7:0] pu7,pv7;
    wire [35:0] shifted_u=pu6 >> fine_shift6;
    wire [35:0] shifted_v=pv6 >> fine_shift6;
    reg [14:0] address8;
    reg [7:0] index9;
    wire [7:0] tex_u = pu7;
    wire [7:0] tex_v = pv7;
    wire [10:0] scaled_v = {tex_v,2'b00} + {3'd0,tex_v};
    reg pass4, pass5, pass6, pass7, pass8, pass9,pass10,pass11,opaque11;
    reg [15:0] color10;
    reg [15:0] red11,green11,blue11;
    reg [3:0] dither11;
    // LUT RAM delays the pipelined fogged lighting and frees one BSRAM
    // without changing colour precision or throughput.
    (* ram_style="distributed" *) reg [39:0] light_delay[0:15] /* synthesis syn_ramstyle="distributed_ram" */;
    // Two 64-entry scene-owned visibility tables in distributed RAM.
    (* ram_style="distributed" *) reg [7:0] fog_lut[0:127] /* synthesis syn_ramstyle="distributed_ram" */;
    // Four fractional depth bits and an independent 4x4 Bayer pattern
    // spatially distribute rounding between adjacent fog-table entries.
    // Split the variable shift across two cycles and retain one sample/cycle.
    reg [21:0] fog_partial;
    reg [1:0] fog_high_shift;
    reg [3:0] fog_rank_reg;
    wire [21:0] fog_scaled=fog_partial >> {fog_high_shift,2'b00};
    wire [4:0] fog_fraction={1'b0,fog_scaled[3:0]}+{1'b0,fog_rank_reg};
    wire [6:0] fog_rounded={1'b0,fog_scaled[9:4]}+fog_fraction[4];
    wire [5:0] fog_index=(|fog_scaled[21:10] || fog_rounded[6]) ? 6'd63 : fog_rounded[5:0];
    reg [5:0] fog_index_reg;
    reg [7:0] fog_lookup,fog_gain_pre,fog_gain0,fog_gain,fog_inverse;
    reg [23:0] fog_color_pre,fog_color0,fog_in_color,fog_color;
    reg [15:0] fog_product;
    always @(posedge clk) begin
        if(fog_write) fog_lut[{fog_bank,fog_address}]<=fog_data;
        fog_partial<={sample_q,4'b0} >> fog_shift[1:0];
        fog_high_shift<=fog_shift[3:2];
        fog_rank_reg<={x[0]^y_low[0],x[0],x[1]^y_low[1],x[1]};
        fog_index_reg<=fog_index;
        fog_lookup<=fog_enabled ? fog_lut[{!fog_bank,fog_index_reg}] : 8'd128;
        fog_gain_pre<=vertex_color ? 8'd128 : (gouraud ? pixel_light : light_gain);
        fog_gain0<=fog_gain_pre;
        fog_gain<=fog_gain0;
        fog_color_pre<={vertex_r,vertex_g,pixel_blue};
        fog_color0<=fog_color_pre;
        fog_in_color<=fog_color0;
        fog_product<=fog_gain*fog_lookup;
        fog_inverse<=8'd128-fog_lookup;
        fog_color<=fog_in_color;
    end
    reg [3:0] light_pointer;
    reg [39:0] delayed;
    wire [7:0] gain10=delayed[7:0];
    wire [7:0] fog_inverse10=delayed[15:8];
    // Keep eight bits/channel through the delay and shading stages: 3/2/3
    // fractional bits beyond RGB565, retained in the 16x32 delay RAM.
    wire [7:0] vertex_r=uq[31] ? 8'd0 : (uq[30] || uq[29:22]>=248 ? 8'd248 : uq[29:22]);
    wire [7:0] vertex_g=vq[31] ? 8'd0 : (vq[30] || vq[29:22]>=252 ? 8'd252 : vq[29:22]);
    wire [23:0] shaded_color=vertex_color ? delayed[39:16] :
        {color10[15:11],3'b0,color10[10:5],2'b0,color10[4:0],3'b0};
    // Keying uses undithered RGB565, preserving both old colour and depth
    // semantics even when a tiny positive fraction rounds up after dithering.
    wire keyed_zero=vertex_color ? {delayed[39:35],delayed[31:26],delayed[23:19]}==0 : color10==0;
    wire [3:0] light_read=light_pointer-4'd6;
    always @(posedge clk) begin
        if(reset) light_pointer<=0;
        else light_pointer<=light_pointer+1'b1;
        light_delay[light_pointer]<={fog_color,fog_inverse,fog_product[14:7]};
        delayed<=light_delay[light_read];
    end
    integer j;
    assign write_valid = enables[11] && pass11 && opaque11;
    assign write_x = xx[11];
    // 4x4 Bayer ranks are two XORs and wiring. Complemented midpoint
    // thresholds give unbiased ordered rounding, with exact integer endpoints.
    wire [16:0] dither_r={1'b0,red11}+(DITHER ? {7'd0,dither11,6'b100000} : 17'd0);
    wire [16:0] dither_g={1'b0,green11}+(DITHER ? {8'd0,dither11,5'b10000} : 17'd0);
    wire [16:0] dither_b={1'b0,blue11}+(DITHER ? {7'd0,dither11,6'b100000} : 17'd0);
    always_comb write_color={
        dither_r>=31744 ? 5'd31 : dither_r[14:10],
        dither_g>=32256 ? 6'd63 : dither_g[14:9],
        dither_b>=31744 ? 5'd31 : dither_b[14:10]};
    depth_line_ram depth_store(.clk(clk),.clear(clear),.clear_pair(clear_x[9:1]),
        .write_enable(write_valid),.write_address(xx[11]),.write_data(qq[11]),
        .read_enable(valid),.read_address(x),.read_data(z0));
    always @(posedge clk) begin
        r3 <= reciprocal[index2];
        if(texture_write) begin
            if(texture_address[15]) palette[texture_address[7:0]]<=texture_data;
            else case(texture_address[14:12])
                0: atlas0[texture_address[11:0]]<=texture_data[7:0];
                1: atlas1[texture_address[11:0]]<=texture_data[7:0];
                2: atlas2[texture_address[11:0]]<=texture_data[7:0];
                3: atlas3[texture_address[11:0]]<=texture_data[7:0];
`ifdef VIBE3D_GPU_106
`else
                4: atlas4[texture_address[11:0]]<=texture_data[7:0];
`endif
                default: begin end
            endcase
        end
        case(address8[14:12])
            0: index9<=atlas0[address8[11:0]];
            1: index9<=atlas1[address8[11:0]];
            2: index9<=atlas2[address8[11:0]];
            3: index9<=atlas3[address8[11:0]];
`ifdef VIBE3D_GPU_106
            default: index9<=0;
`else
            default: index9<=atlas4[address8[11:0]];
`endif
        endcase
        red11<=shaded_color[23:16]*gain10+{background[15:11],3'b0}*fog_inverse10;
        green11<=shaded_color[15:8]*gain10+{background[10:5],2'b0}*fog_inverse10;
        blue11<=shaded_color[7:0]*gain10+{background[4:0],3'b0}*fog_inverse10;
        dither11<=~{xx[10][0]^y_low[0],y_low[0],xx[10][1]^y_low[1],y_low[1]};
        // A discarded texel must suppress BOTH color and depth writes.
        opaque11<=!ff[10][2] || !keyed_zero;
        if(solid) color10<=base_color;
        else color10<=palette[index9];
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
            right_shift2 <= 5'd26 - ({1'b0, high_shift1} + {1'b0, low_shift1});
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
            // Fine shift is at most three. A coarse quotient >=2048
            // will clamp to 255 afterwards, so saturating here is exact.
            pu6 <= !wrap_uv && |coarse_u[35:11] ? 11'd2047 : coarse_u[10:0];
            pv6 <= !wrap_uv && |coarse_v[35:11] ? 11'd2047 : coarse_v[10:0];
            fine_shift6 <= right_shift5[1:0];
            pass6 <= pass5;
            // Clamp before storing the quotient. Only eight coordinate bits
            // survive address generation; retain no discarded high bits.
            pu7 <= !wrap_uv && |shifted_u[35:8] ? 8'd255 : shifted_u[7:0];
            pv7 <= !wrap_uv && |shifted_v[35:8] ? 8'd255 : shifted_v[7:0];
            pass7 <= pass6;
            // Quotients have eight fractional bits; V scales to the selected atlas height.
            if(wrap_uv)
                address8 <= {wrap_region[14:7] | {1'b0,(tex_v[7:1] >> wrap_region[20:18])},
                             wrap_region[6:0] | (tex_u[7:1] >> wrap_region[17:15])};
`ifdef VIBE3D_GPU_106
            else address8 <= {1'b0,tex_v[7:1],tex_u[7:1]};
`else
            else address8 <= {scaled_v[10:3],tex_u[7:1]};
`endif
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
    reg [47:0] previous_material;
    always @(posedge clk) begin
        previous_material<={wrap_uv,wrap_region,gouraud,solid,light_gain,base_color};
        if(!reset && (|enables) && previous_material!={wrap_uv,wrap_region,gouraud,solid,light_gain,base_color})
            $fatal(1,"span material changed before shader drain");
    end
    always @(posedge clk)
        if (!reset && clear && (clear_x[0] || clear_x >= RENDER_WIDTH))
            $fatal(1, "depth clear must address an even pixel pair");
    // synthesis translate_on
endmodule
