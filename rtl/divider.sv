`timescale 1ns / 1ps
// Signed restoring divider. Requests must have a nonzero denominator.
module divider #(
    parameter integer DIVISOR_WIDTH = 64,
    NUMERATOR_WIDTH = 64
) (
    input wire clk,
    reset,
    start,
    input wire signed [63:0] numerator,
    denominator,
    output reg busy,
    done,
    output reg signed [63:0] quotient,
    remainder
);
    reg [NUMERATOR_WIDTH-1:0] dividend, quot_work;
    reg [DIVISOR_WIDTH-1:0] divisor, rem_work;
    localparam COUNT_WIDTH=$clog2(NUMERATOR_WIDTH);
    reg [COUNT_WIDTH-1:0] count;
    reg negative_q, negative_r,negative_d,quot_nonzero,rem_nonzero;
    reg [1:0] phase;
    localparam NORMALIZE = 0, ITERATE = 1, FINISH = 2, SIGN_FINAL=3;
    wire [DIVISOR_WIDTH:0] trial = {rem_work, dividend[NUMERATOR_WIDTH-1]};
    // Since rem_work < divisor, the extra bit gives the subtraction borrow;
    // no separate comparator/carry chain is needed before the subtraction.
    wire [DIVISOR_WIDTH:0] difference = trial - {1'b0, divisor};
    wire subtract_ok = !difference[DIVISOR_WIDTH];
    wire [DIVISOR_WIDTH:0] reduced = subtract_ok ? difference : trial;
    wire [DIVISOR_WIDTH-1:0] next_rem = reduced[DIVISOR_WIDTH-1:0];
    wire [NUMERATOR_WIDTH-1:0] next_quot = {quot_work[NUMERATOR_WIDTH-2:0], subtract_ok};
    wire [NUMERATOR_WIDTH-1:0] signed_quot = quot_work + {{(NUMERATOR_WIDTH-1){1'b0}},negative_q};
    wire [DIVISOR_WIDTH-1:0] signed_rem = rem_work + {{(DIVISOR_WIDTH-1){1'b0}},negative_r};
    always @(posedge clk) begin
        if (reset) begin
            busy <= 0;
            done <= 0;
            quotient <= 0;
            remainder <= 0;
            dividend <= 0;
            divisor <= 0;
            rem_work <= 0;
            quot_work <= 0;
            count <= 0;
            negative_q <= 0;
            negative_r <= 0; negative_d<=0; quot_nonzero<=0; rem_nonzero<=0;
            phase <= NORMALIZE;
        end else begin
            done <= 0;
            if (start && !busy) begin
                dividend <= numerator[NUMERATOR_WIDTH-1:0] ^ {NUMERATOR_WIDTH{numerator[63]}};
                divisor <= denominator[DIVISOR_WIDTH-1:0] ^ {DIVISOR_WIDTH{denominator[63]}};
                negative_q <= numerator[63] ^ denominator[63];
                negative_r <= numerator[63]; negative_d<=denominator[63];
                rem_work <= 0;
                quot_work <= 0;
                count <= 0;
                busy <= 1;
                phase <= NORMALIZE;
            end else if (busy) begin
                case (phase)
                    NORMALIZE: begin
                        dividend<=dividend+{{(NUMERATOR_WIDTH-1){1'b0}},negative_r};
                        divisor<=divisor+{{(DIVISOR_WIDTH-1){1'b0}},negative_d};
                        phase <= ITERATE;
                    end
                    ITERATE: begin
                        dividend  <= {dividend[NUMERATOR_WIDTH-2:0], 1'b0};
                        rem_work  <= next_rem;
                        quot_work <= next_quot;
                        if (count == NUMERATOR_WIDTH - 1) phase <= FINISH;
                        else count <= count + 1'b1;
                    end
                    FINISH: begin
                        // Separate complementing from the final carry chain.
                        quot_nonzero<=|quot_work; rem_nonzero<=|rem_work;
                        if(negative_q) quot_work<=~quot_work;
                        if(negative_r) rem_work<=~rem_work;
                        phase<=SIGN_FINAL;
                    end
                    SIGN_FINAL: begin
                        quotient <= {
                            {(64 - NUMERATOR_WIDTH) {negative_q && quot_nonzero}}, signed_quot
                        };
                        remainder <= {{(64 - DIVISOR_WIDTH) {negative_r && rem_nonzero}}, signed_rem};
                        busy <= 0;
                        done <= 1;
                    end
                    default: phase <= NORMALIZE;
                endcase
            end
        end
    end
endmodule
