`include "rtl/render_config.svh"
`timescale 1ns / 1ps
module renderer #(parameter BUDGET_ONLY=0) (
    input wire clk,
    reset,
    input wire line_start,
    input wire [8:0] line_y,
    input wire texture_write,
    input wire [15:0] texture_address,
    input wire [15:0] texture_data,
    input wire [15:0] background,
    input wire fog_enabled,fog_write,fog_bank,homogeneous_enabled,
    input wire [3:0] fog_shift,
    input wire [5:0] fog_address,
    input wire [7:0] fog_data,
`ifdef VIBE3D_GPU_106
    output wire [11:0] descriptor_address,
`else
    output wire [10:0] descriptor_address,
`endif
    output wire descriptor_read,bin_read,
    input wire [31:0] descriptor,
    output wire [8:0] bin_address,
    input wire large_scene,
    input wire [15:0] bin_data,
    output reg busy,
    done,
    output wire write_valid,
    output wire [9:0] write_x,
    output wire [15:0] write_color,
    output wire write_pair,
    output reg [15:0] cycles,
    output reg [15:0] max_cycles,
    output reg clipped
);
    localparam RENDER_WIDTH=640;
    reg [1:0] texture_id;
    reg color_key, rectangle, solid, gouraud, wrap_uv, vertex_color;

    reg [20:0] wrap_region;
    wire [20:0] pref_wrap={prefetched[9][31],prefetched[7][31],prefetched[5][31],
        prefetched[9][15:14],prefetched[7][15:14],prefetched[5][15:14],
        prefetched[10][31:29],prefetched[8][31:29],prefetched[6][31:29],prefetched[0][31:29]};
    reg signed [20:0] light_gx,light_gy;
    reg signed [31:0] light_origin;
    wire [73:0] pref_light={prefetched[1][30:29],prefetched[1][15:14],prefetched[17][31:4],prefetched[4][31:18],prefetched[3][31:18],prefetched[2][31:18]};
    reg [15:0] solid_color;
    reg [7:0] light_gain;
    // Flat registers avoid Gowin's incorrect merging of coefficient arrays.
    reg [95:0] edge_slope, edge_origin;
    reg [26:0] edge_first_line;
    wire signed [47:0] estimate_sum;
    reg signed [20:0] edge_floor;
    reg signed [29:0] exact_edge;
    reg [47:0] ax, by;
    reg signed [15:0] ox, oy;
    reg [95:0] ec, gx, gy;
    reg [53:0] base;

    reg [767:0] prefetch_bits;
    wire [31:0] prefetched[0:23];
    generate for(genvar w=0;w<24;w=w+1) begin: buffer_words
        assign prefetched[w]=prefetch_bits[w*32+:32];
    end endgenerate
    reg [15:0] fetch_mask;
    reg [2:0] fetch_group;
    reg [8:0] band_base;
`ifdef VIBE3D_GPU_106
    reg [11:0] fetch_base;
`else
    reg [10:0] fetch_base;
`endif
    reg [4:0] fetch_word;
    reg [31:0] fetched_data;
    reg outside_y;
    always @(posedge clk) outside_y <= $signed(sub_y[15:0])<$signed(fetched_data[15:0]) ||
        $signed(sub_y[15:0])>$signed({3'd0,fetched_data[28:16]});
    reg fetch_issuing, fetch_exhausted;
    reg [2:0] fetch_valid;
    reg [4:0] fetch_tag1,fetch_tag2,fetch_tag3;
    localparam PF_IDLE=0, PF_SCAN=1, PF_READ=2, PF_READY=3,PF_BIN_WAIT=4,PF_BIN_CAPTURE=5,PF_BIN_SETTLE=6;
    reg [2:0] fetch_state;
    // Register the deadline one count ahead. It fans out into the descriptor
    // buffer enables; a combinational counter comparison there limits timing.
    reg deadline_reached;
    always @(posedge clk) begin
        if(reset || !busy) deadline_reached<=0;
        else if(!BUDGET_ONLY && cycles==`VIBE3D_LINE_ISSUE_LIMIT-1) deadline_reached<=1;
    end
    wire cutoff=!BUDGET_ONLY && busy && deadline_reached;
    wire take_descriptor=state[2] && fetch_state==PF_READY;
    assign descriptor_read=fetch_state==PF_READ && fetch_issuing;
    assign bin_read=state[22] || state[23] || state[24] || fetch_state==PF_BIN_WAIT || fetch_state==PF_BIN_SETTLE || fetch_state==PF_BIN_CAPTURE;
    assign descriptor_address=fetch_base+fetch_word;
    // Compute the band stride once when accepting a line, before bin reads.
    always @(posedge clk) if(line_start && !busy)
`ifdef VIBE3D_GPU_106
        band_base<=large_scene ? {1'b0,line_y[8:3],2'b00}+{2'd0,line_y[8:3],1'b0}+{3'd0,line_y[8:3]} :
`else
        band_base<=large_scene ? {1'b0,line_y[8:3],2'b00}+{3'd0,line_y[8:3]} :
`endif
            {1'b0,line_y[8:3],2'b00};
    assign bin_address=band_base+fetch_group;
    // This buffer has no reset value: it is consumed only after a complete
    // descriptor arrives. Keep reset out of its 768-bit write-enable fanout;
    // any final write on reset or cutoff is discarded with the fetch control
    // state. Removing cutoff here also keeps it out of the wide enable fanout.
    always @(posedge clk)
        if(fetch_state==PF_READ && fetch_valid[2])
            prefetch_bits[fetch_tag3*32+:32]<=fetched_data;
    always @(posedge clk) begin
        fetched_data<=descriptor;
        fetch_tag1<=fetch_word; fetch_tag2<=fetch_tag1; fetch_tag3<=fetch_tag2;
        if(reset || cutoff || fetch_state!=PF_READ) fetch_valid<=0;
        else fetch_valid<={fetch_valid[1:0],fetch_issuing};
        if(reset) begin
            fetch_state<=PF_IDLE;fetch_group<=0; fetch_mask<=0; fetch_base<=0;
            fetch_word<=0; fetch_issuing<=0; fetch_exhausted<=0;
        end else if(cutoff) begin
            fetch_state<=PF_IDLE;fetch_issuing<=0;fetch_exhausted<=1;
        end else if(line_start && !busy) begin
            fetch_group<=0;fetch_state<=PF_IDLE;
        end else if(state[24]) begin
            fetch_mask<=bin_data;
        end else if(state[1]) begin
            fetch_base<=0; fetch_word<=0;
            fetch_issuing<=0; fetch_exhausted<=0; fetch_state<=PF_SCAN;
        end else case(fetch_state)
            PF_SCAN: begin
                if(fetch_mask==0) begin
`ifdef VIBE3D_GPU_106
                    if(fetch_group==(large_scene ? 6 : 3)) begin fetch_exhausted<=1;fetch_state<=PF_IDLE;end
`else
                    if(fetch_group==(large_scene ? 4 : 3)) begin fetch_exhausted<=1;fetch_state<=PF_IDLE;end
`endif
                    else begin
                        fetch_group<=fetch_group+1'b1;
`ifdef VIBE3D_GPU_106
                        fetch_base<=fetch_group==0 ? 12'd384 : (fetch_group==1 ? 12'd768 : (fetch_group==2 ? 12'd1152 : (fetch_group==3 ? 12'd1536 : (fetch_group==4 ? 12'd1920 : 12'd2304))));
`else
                        fetch_base<=fetch_group==0 ? 11'd384 : (fetch_group==1 ? 11'd768 : (fetch_group==2 ? 11'd1152 : 11'd1536));
`endif
                        fetch_state<=PF_BIN_WAIT;
                    end
                end
`ifdef VIBE3D_GPU_106
                else if(!fetch_mask[0]) begin fetch_mask<=fetch_mask>>1; fetch_base<=fetch_base+12'd24; end
`else
                else if(!fetch_mask[0]) begin fetch_mask<=fetch_mask>>1; fetch_base<=fetch_base+11'd24; end
`endif
                else begin fetch_word<=0; fetch_issuing<=1; fetch_state<=PF_READ; end
            end
            PF_BIN_WAIT: fetch_state<=PF_BIN_SETTLE;
            PF_BIN_SETTLE: fetch_state<=PF_BIN_CAPTURE;
            PF_BIN_CAPTURE: begin fetch_mask<=bin_data;fetch_state<=PF_SCAN;end
            PF_READ: begin
                if(fetch_issuing) begin
                    if(fetch_word==23) fetch_issuing<=0;
                    else fetch_word<=fetch_word+1'b1;
                end
                if(fetch_valid[2]) begin
                    // Header bounds from word zero are registered before
                    // controlling the wide candidate-mask update at word one.
                    if(fetch_tag3==1 && outside_y) begin
                        fetch_issuing<=0; fetch_mask<=fetch_mask>>1;
`ifdef VIBE3D_GPU_106
                        fetch_base<=fetch_base+12'd24; fetch_state<=PF_SCAN;
`else
                        fetch_base<=fetch_base+11'd24; fetch_state<=PF_SCAN;
`endif
                    end else if(fetch_tag3==23) fetch_state<=PF_READY;
                end
            end
            PF_READY: if(take_descriptor) begin
`ifdef VIBE3D_GPU_106
                fetch_mask<=fetch_mask>>1; fetch_base<=fetch_base+12'd24;
`else
                fetch_mask<=fetch_mask>>1; fetch_base<=fetch_base+11'd24;
`endif
                fetch_state<=PF_SCAN;
            end
            default: begin end
        endcase
    end
    localparam integer STATE_COUNT = 25;
    localparam [STATE_COUNT-1:0] ST_0 = 25'd1 << 0;
    localparam [STATE_COUNT-1:0] ST_1 = 25'd1 << 1;
    localparam [STATE_COUNT-1:0] ST_2 = 25'd1 << 2;
    localparam [STATE_COUNT-1:0] ST_3 = 25'd1 << 3;
    localparam [STATE_COUNT-1:0] ST_4 = 25'd1 << 4;
    localparam [STATE_COUNT-1:0] ST_5 = 25'd1 << 5;
    localparam [STATE_COUNT-1:0] ST_6 = 25'd1 << 6;
    localparam [STATE_COUNT-1:0] ST_7 = 25'd1 << 7;
    localparam [STATE_COUNT-1:0] ST_10 = 25'd1 << 8;
    localparam [STATE_COUNT-1:0] ST_11 = 25'd1 << 9;
    localparam [STATE_COUNT-1:0] ST_12 = 25'd1 << 10;
    localparam [STATE_COUNT-1:0] ST_13 = 25'd1 << 11;
    localparam [STATE_COUNT-1:0] ST_14 = 25'd1 << 12;
    localparam [STATE_COUNT-1:0] ST_15 = 25'd1 << 13;
    localparam [STATE_COUNT-1:0] ST_16 = 25'd1 << 14;
    localparam [STATE_COUNT-1:0] ST_20 = 25'd1 << 15;
    localparam [STATE_COUNT-1:0] ST_21 = 25'd1 << 16;
    localparam [STATE_COUNT-1:0] ST_22 = 25'd1 << 17;
    localparam [STATE_COUNT-1:0] ST_23 = 25'd1 << 18;
    localparam [STATE_COUNT-1:0] ST_24 = 25'd1 << 19;
    localparam [STATE_COUNT-1:0] ST_25 = 25'd1 << 20;
    localparam [STATE_COUNT-1:0] ST_30 = 25'd1 << 21;
    localparam [STATE_COUNT-1:0] ST_BIN1=25'd1<<22, ST_BIN2=25'd1<<23, ST_BIN3=25'd1<<24;
    // Explicit one-hot bits keep decode out of arithmetic and write enables.
    reg [STATE_COUNT-1:0] state;
    reg [8:0] y;
    reg [9:0] clear_x;
    reg [1:0] edge_no;
    reg [3:0] attr_clock;
    reg [9:0] xmin, xmax;
    // A convex triangle crosses a scanline at exactly two edges. Descriptor
    // fetch gives these pipelined comparisons time to settle before clipping.
    // Validated Y origins/edge deltas lie in [-7680,15360].
    reg signed [14:0] pref_vertex_y1,pref_vertex_y2;
    reg [2:0] pref_below_vertex,below_vertex;
    // Experiment only: 480 is outside the normal first-edge line range.
    reg homogeneous_mode;
    wire [2:0] crossing_edge=homogeneous_mode ? {ax[2]!=0, ax[1]!=0, ax[0]!=0} :
                             {below_vertex[2]^below_vertex[0],
                              below_vertex[1]^below_vertex[2],
                              below_vertex[0]^below_vertex[1]};
    // These words arrive well before the last coefficient. Resolve crossing
    // flags in the fetch stage instead of spending preparation clocks on them.
    always @(posedge clk) begin
        pref_vertex_y1<=$signed({3'd0,prefetched[1][28:16]})-$signed({{2{prefetched[5][13]}},prefetched[5][13:0]});
        pref_vertex_y2<=$signed({3'd0,prefetched[1][28:16]})+$signed({{2{prefetched[9][13]}},prefetched[9][13:0]});
        pref_below_vertex[0]<=$signed(sub_y[15:0])>=$signed({3'd0,prefetched[1][28:16]});
        pref_below_vertex[1]<=$signed(sub_y[15:0])>=pref_vertex_y1;
        pref_below_vertex[2]<=$signed(sub_y[15:0])>=pref_vertex_y2;
        if(take_descriptor) below_vertex<=pref_below_vertex;
    end
    reg signed [28:0] edge_partial;
    reg signed [31:0] selected_c;
    reg signed [15:0] selected_a,edge_b_latched;
    reg edge_positive;
    reg signed [31:0] selected_origin_base;
    always @(posedge clk) begin
        selected_a <= ax[(edge_no)*16+:16];
        edge_b_latched<=by[(edge_no)*16+:16];
        // Look ahead at edge changes so the registered DSP input needs no extra clocks.
        if(state[12] && edge_no!=2) edge_b_latched<=by[(edge_no+1'b1)*16+:16];
        if(take_descriptor) edge_b_latched<={prefetched[5][30],prefetched[5][30:16]};
        selected_c <= ec[(edge_no)*32+:32];

        edge_positive <= selected_a > 0;
        selected_origin_base <= $signed({2'b0, base[(attr_clock>=7 ? 2 : (attr_clock>=5 ? 1 : 0))*18+:18], 12'b0});
    end
    reg signed [47:0] tmp;
    reg signed [47:0] origin_sum;
    reg signed [31:0] accum[0:2];
    // Clearing uses independent color/depth ports while bins and the first
    // descriptor are fetched and prepared. Dispatch waits for its completion.
    reg clear_active;
    always @(posedge clk) begin
        if(reset) begin clear_active<=0; clear_x<=0; end
        else if(line_start && !busy) begin clear_active<=1; clear_x<=0; end
        else if(clear_active) begin
            if(clear_x==RENDER_WIDTH-2) clear_active<=0;
            else clear_x<=clear_x+2'd2;
        end
    end
    // One prepared span may wait in the setup registers while the previous
    // span draws. Pixel state is private: descriptor fetch can overwrite gx,
    // attributes and material immediately after dispatch.
    reg span_active;
    reg [3:0] span_cooldown;
    reg [9:0] span_x, span_end;
    reg [2:0] span_face;
    reg span_solid,span_gouraud,span_wrap,span_vertex_color;
    reg [20:0] span_wrap_region;
    // Vertex intensities are in [0,1]. Q16 plane rounding over the
    // viewport adds <.018, so signed 18-bit [-2,2) storage is sufficient.
    reg signed [17:0] span_illumination;
    reg signed [20:0] span_light_step;
    wire [7:0] pixel_light=span_illumination<0 ? 8'd0 : (span_illumination>=65536 ? 8'd128 : {1'b0,span_illumination[15:9]});
    wire [7:0] pixel_blue=span_illumination<0 ? 8'd0 :
        (span_illumination>=63488 ? 8'd248 : span_illumination[15:8]);
    reg [15:0] span_color;
    reg [7:0] span_light;
    wire signed [31:0] span_accum[0:2];
    reg signed [31:0] span_gx[0:2];
    wire span_ready=!clear_active && !span_active && span_cooldown==0;
    wire dispatch=state[19] && span_ready && !cutoff;
    generate for(genvar a=0;a<3;a=a+1) begin: span_attributes
        reg signed [31:0] value;
        always @(posedge clk) begin
            if(dispatch) value<=accum[a];
            else if(span_active) value<=value+span_gx[a];
        end
        assign span_accum[a]=value;
    end endgenerate
    always @(posedge clk) begin
        if(reset) begin
            span_active<=0;
            span_cooldown<=0;
        end else begin
            if(span_cooldown!=0) span_cooldown<=span_cooldown-1'b1;
            if(cutoff && span_active) begin
                span_active<=0;
                span_cooldown<=12;
            end else if(dispatch) begin
                span_active<=1;
                span_x<=xmin;
                span_end<=xmax;
                span_face<={color_key,texture_id};
                span_solid<=solid; span_gouraud<=gouraud;span_vertex_color<=vertex_color;
                span_wrap<=wrap_uv; span_wrap_region<=wrap_region;
                span_illumination<=illumination_at_start; span_light_step<=light_gx;
                span_color<=solid_color; span_light<=light_gain;
                for(integer i=0;i<3;i=i+1) begin
                    span_gx[i]<=gx[i*32+:32];

                end
            end else if(span_active) begin
                span_x<=span_x+1'b1;
                span_illumination<=span_illumination+span_light_step;
                if(span_x==span_end) begin
                    span_active<=0;
                    // The last texel's transparency is known only at the end
                    // of the shader. Wait for its depth write before another
                    // span can read the same pixel; preparation overlaps this.
                    span_cooldown<=12;
                end
            end
        end
    end
    wire signed [31:0] sub_y = $signed({1'b0, y, 4'b1000});
    wire signed [31:0] sub_x = (xmin <<< 4) + 8;
    // A separate lighting plane evaluator runs while coverage/UV setup uses
    // the shared multiplier. Host-packed global coefficients avoid extra
    // descriptor reads and preparation clocks. Validator needs only timing.
    wire signed [31:0] illumination_at_start;
    generate if(!BUDGET_ONLY) begin: light_plane
        reg signed [36:0] light_x_product,light_y_product;
        reg signed [37:0] light_sum;
        reg signed [17:0] evaluated;
        always @(posedge clk) begin
            light_x_product<=light_gx*$signed(sub_x[15:0]);
            light_y_product<=light_gy*$signed(sub_y[15:0]);
            light_sum<=$signed(light_x_product)+$signed(light_y_product);
            evaluated<=light_origin+$signed(light_sum[35:4]);
        end
        assign illumination_at_start=evaluated;
    end else begin: no_light_plane
        assign illumination_at_start=0;
    end endgenerate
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
    edge_estimate estimate_adder(.clk(clk),.reset(reset),
        .enable(state[8] && crossing_edge[edge_no] && multiply_wait>=2),
        .product(product),.origin(edge_origin[edge_no*32+:32]),.value(estimate_sum));
    // Bounds/origins settle before attribute issue, including rectangles.
    // Register the coordinate differences ahead of the DSP input mux.
    reg signed [15:0] attribute_dx,attribute_dy;
    always @(posedge clk) begin attribute_dx<=sub_x-$signed(ox);attribute_dy<=sub_y-$signed(oy);end
    reg [1:0] multiply_wait;
    always_comb begin
        select_a = 0;
        select_b = 0;
        case (1'b1)  // synthesis parallel_case
            state[8]: begin
                select_a = edge_slope[edge_no*32+:32];
                select_b = $signed(edge_line_delta[edge_no]);

            end
            state[7]: begin
                select_a = edge_b_latched;
                select_b = sub_y;
            end
            state[9], state[10]: begin
                // The edge selection has already settled in selected_a.
                select_a = selected_a;

                select_b = {edge_floor[11:0],4'b1000};
            end
            state[16]: if(!BUDGET_ONLY && attr_clock<6) begin
                // Six products enter the shared DSP on consecutive clocks.
                select_a=attr_clock[0] ? gy[(attr_clock[2:1])*32+:32] : gx[(attr_clock[2:1])*32+:32];
                select_b=attr_clock[0] ? attribute_dy : attribute_dx;

            end
            default: begin
            end
        endcase
    end
    reg signed [9:0] edge_line_delta[0:2];
    always @(posedge clk)
        for(integer i=0;i<3;i=i+1) edge_line_delta[i]<=$signed({1'b0,y})-$signed({1'b0,edge_first_line[i*9+:9]});
    reg signed [29:0] exact_next;
    reg signed [20:0] bound_plus_one,bound_plus_two;

    always @(posedge clk) begin
        bound_plus_one<=edge_floor+1;
        bound_plus_two<=edge_floor+2;
    end
`ifdef VERILATOR
    // Check the width proof against full-width arithmetic during pixel and
    // admission simulations, including incoherent but range-valid descriptors.
    wire signed [47:0] wide_estimate=product+$signed(edge_origin[edge_no]);
    wire signed [47:0] wide_partial=$signed(product[31:0])+selected_c;
    wire signed [47:0] wide_exact=edge_partial+$signed(product[31:0]);
    wire signed [47:0] wide_next=exact_edge+($signed(selected_a)<<<4);
    always @(posedge clk) if(!reset) begin
        if(state[8] && crossing_edge[edge_no] && multiply_wait>=2)
            assert(wide_estimate[47:37]=={11{wide_estimate[36]}}) else $fatal(1,"edge estimate width");
        if(state[10]) assert(wide_partial[47:29]=={19{wide_partial[28]}}) else $fatal(1,"edge partial width");
        if(state[11]) assert(wide_exact[47:30]=={18{wide_exact[29]}}) else $fatal(1,"edge equation width");
        if(state[13]) assert(wide_next[47:30]=={18{wide_next[29]}}) else $fatal(1,"edge correction width");
    end
`endif
    reg signed [20:0] rounded_bound;
    reg bound_low, bound_high, bound_updates;
    wire shader_write;
    wire [9:0] shader_x;
    wire [15:0] shader_color;
    wire clearing = clear_active;
    generate if (!BUDGET_ONLY) begin : pixels
    fragments shader (
        .clk(clk),
        .reset(reset),
        .clear(clearing),
        .clear_x(clear_x),
        .valid(span_active && !cutoff),
        .x(span_x),.y_low(y[1:0]),
        .face(span_face),
        .solid(span_solid),.base_color(span_color),.background(background),.light_gain(span_light),
        .gouraud(span_gouraud),.pixel_light(pixel_light),.pixel_blue(pixel_blue),.vertex_color(span_vertex_color),
        .wrap_uv(span_wrap),.wrap_region(span_wrap_region),
        .fog_enabled(fog_enabled),.fog_write(fog_write),.fog_shift(fog_shift),.fog_bank(fog_bank),.fog_address(fog_address),.fog_data(fog_data),
        .texture_write(texture_write), .texture_address(texture_address), .texture_data(texture_data),
        .q(span_accum[0]),
        .uq(span_accum[1]),
        .vq(span_accum[2]),
        .write_valid(shader_write),
        .write_x(shader_x),
        .write_color(shader_color)
    );
    end else begin : budget
        assign shader_write=0; assign shader_x=0; assign shader_color=0;
    end endgenerate
    assign write_valid = clearing || shader_write;
    assign write_x = clearing ? clear_x : shader_x;
    assign write_color = clearing ? background : shader_color;
    assign write_pair = clearing;
    always @(posedge clk) begin
        if (reset) begin
            state <= ST_0;
            busy <= 0;
            done <= 0;
            clipped <= 0;

             texture_id<=0; color_key<=0;
            cycles <= 0;
            max_cycles <= 0;
            edge_no <= 0;
            attr_clock <= 0;
            multiply_wait <= 0;
        end else begin

            done <= 0;
            if (busy) cycles <= cycles + 16'd1;
            multiply_wait<=0;
                state<=0;
                case (1'b1)  // synthesis parallel_case
                    state[0]: begin
                        state<=25'd1<<0;

                    if (line_start) begin
                        busy <= 1;
                        clipped <= 0;
                        y <= line_y;
                                    cycles <= 0;
                         state <= ST_BIN1;
                    end
                    end
                    state[22]: begin
                        state<=25'd1<<22;
 state<=ST_BIN2;
                    end
                    state[23]: begin
                        state<=25'd1<<23;
 state<=ST_BIN3;
                    end
                    state[24]: begin
                        state<=25'd1<<24;
 begin
                        state<=ST_1;
                    end
                    end
                    state[1]: begin
                        state<=ST_2;
                    end
                    state[2]: begin
                        state<=ST_2;
                        if(take_descriptor) begin
                            homogeneous_mode<=homogeneous_enabled && {prefetched[19][31:28],prefetched[18][31:27]}==9'd480;
                            ox<={2'd0,prefetched[1][13:0]}; oy<={3'd0,prefetched[1][28:16]};
                            gouraud<=prefetched[17][0]!=prefetched[17][1];
                            vertex_color<=prefetched[1][31] && prefetched[17][1:0]==2;
                            wrap_uv<=prefetched[1][31] && !prefetched[17][1]; wrap_region<=pref_wrap;
                            light_origin<=pref_light[31:0]; light_gx<=pref_light[52:32]; light_gy<=pref_light[73:53];
                            for(integer i=0;i<3;i=i+1) begin
                                base[i*18+:18]<=prefetched[2+i][17:0];
                                ax[i*16+:16]<={{2{prefetched[5+2*i][13]}},prefetched[5+2*i][13:0]};
                                by[i*16+:16]<={prefetched[5+2*i][30],prefetched[5+2*i][30:16]};
                                ec[i*32+:32]<={{3{prefetched[6+2*i][28]}},prefetched[6+2*i][28:0]};
                                gx[i*32+:32]<=(prefetched[17][1] && !prefetched[1][31] && i!=0) ? 0 : prefetched[11+2*i];
                                gy[i*32+:32]<=(prefetched[17][1] && !prefetched[1][31] && i!=0) ? 0 : prefetched[12+2*i];
                                edge_slope[i*32+:32]<={{5{prefetched[18+2*i][26]}},prefetched[18+2*i][26:0]};
                                edge_origin[i*32+:32]<={{4{prefetched[19+2*i][27]}},prefetched[19+2*i][27:0]};
                                edge_first_line[i*9+:9]<={prefetched[19+2*i][31:28],prefetched[18+2*i][31:27]};

                            end
                            texture_id<=prefetched[17][1:0]; color_key<=prefetched[17][2];
                            rectangle<=prefetched[17][3]; edge_no<=0;
                            solid<=prefetched[17][1]; solid_color<=prefetched[13][15:0];
                            light_gain<=prefetched[17][31:24]!=0 ? prefetched[17][31:24]-8'd1 : 8'd128;
                            if(prefetched[17][3]) begin
                                xmin<=prefetched[17][13:4]; xmax<=prefetched[17][23:14]; state<=ST_20;
                            end else begin xmin<=0; xmax<=RENDER_WIDTH-1; state<=ST_3; end
                        end else if(fetch_exhausted) state<=ST_25;
                    end
                    // Settle local-line indices and registered DSP selectors after
                    // atomically loading the prepared descriptor.
                    state[3]: begin state<=ST_10; end
                    state[8]: begin
                        state<=ST_10;
                        if(!crossing_edge[edge_no]) state<=ST_14;
                        else if(multiply_wait<2) multiply_wait<=multiply_wait+1'b1;
                        else begin

                            state<=ST_7;
                        end
                    end
                    state[7]: begin
                        edge_floor<=estimate_sum >>> 16;
                        state<=ST_11;
                    end
                    state[9]: begin
                        state<=ST_12;
                    end
                    state[10]: begin
                        edge_partial<=$signed(product[31:0])+selected_c;
                        state<=ST_13;
                    end
                    state[11]: begin
                        exact_edge<=edge_partial+$signed(product[31:0]);
                        state<=ST_15;
                    end
                    state[13]: begin
                        exact_next<=exact_edge+($signed(selected_a)<<<4);
                        state<=ST_5;
                    end
                    state[5]: begin
                        // Host floor coefficients underestimate the exact
                        // intersection by less than one pixel. Correct using
                        // the original biased edge equation, including ties.
                        if(edge_positive)
                            rounded_bound<=exact_edge>=0 ? edge_floor :
                                (exact_next>=0 ? bound_plus_one : bound_plus_two);
                        else
                            rounded_bound<=exact_next>=0 ? bound_plus_one : edge_floor;
                        state<=ST_4;
                    end
                    state[4]: begin
                        bound_low <= rounded_bound < 0;
                        bound_high <= rounded_bound > RENDER_WIDTH-1;
                        bound_updates <= edge_positive ? rounded_bound > $signed({22'b0,xmin}) :
                            rounded_bound < $signed({22'b0,xmax});
                        state<=ST_16;
                    end
                    state[14]: begin
                        state<=25'd1<<14;
 begin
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
                    end
                    state[12]: begin
                        state<=25'd1<<12;

                    if (edge_no == 2) state <= ST_20;
                    else begin
                        edge_no <= edge_no + 1'b1;
                        state   <= ST_10;
                    end
                    end
                    state[15]: begin
                        state<=25'd1<<15;

                    if (xmin > xmax) state <= ST_30;
                    else begin
                        attr_clock <= 0;
                        state <= ST_21;
                    end
                    end
                    state[16]: begin
                        state<=ST_21;
                        attr_clock<=attr_clock+1'b1;
                        case(attr_clock)
                            2,4,6: tmp<=product;
                            3,5,7: origin_sum<=tmp+product;
                            default: begin end
                        endcase
                        case(attr_clock)
                            4: begin
                                accum[0]<=selected_origin_base+$signed(origin_sum[35:4]);
                                if(solid && !vertex_color) begin accum[1]<=0; accum[2]<=0; state<=ST_24; end
                            end
                            6: accum[1]<=selected_origin_base+$signed(origin_sum[35:4]);
                            8: begin
                                accum[2]<=selected_origin_base+$signed(origin_sum[35:4]);
                                state<=ST_24;
                            end
                            default: begin end
                        endcase
                    end
                    state[19]: begin
                        state<=ST_24;
                        if(span_ready) state<=ST_30;
                    end
                    state[20]: begin
                        state<=ST_25;
                        // All setup has finished, but the last dispatched
                        // span and its depth writes must finish before done.
                        if(span_ready) begin
                            busy<=0;
                            done<=1;
                            state<=ST_0;
                            if(cycles>max_cycles) max_cycles<=cycles;
                        end
                    end
                    state[21]: begin
                        state<=ST_2;
                    end
                    default: begin end
                endcase
            // Abandon unfinished preparation and stop an active span. The
            // normal final state waits for all previously issued writes.
            if(cutoff) begin
                if(!state[20] || span_active) clipped<=1;
                state<=ST_25;
                // Preserve ST_25's completed transition once the shader drains.
                if(state[20] && span_ready) state<=ST_0;
            end
        end
    end
    // synthesis translate_off
    always @(posedge clk) begin
        if(!reset && !busy && shader_write)
            $fatal(1,"shader write after line completion");
        if (!reset && clearing && (span_active || span_cooldown!=0))
            $fatal(1,"clearing before the previous span drained");
    end
    always @(posedge clk)
        if (!reset && !$onehot(state))
            $fatal(1, "illegal one-hot renderer state");
    // synthesis translate_on
endmodule
