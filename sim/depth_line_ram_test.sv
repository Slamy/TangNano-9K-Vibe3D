`timescale 1ns/1ps
module depth_line_ram_test;
    reg clk=0;
    always #5 clk=~clk;
    reg clear=0,write_enable=0,read_enable=0;
    reg [8:0] clear_pair=0;
    reg [9:0] write_address=0,read_address=0;
    reg [17:0] write_data=0;
    wire [17:0] native_data,behavioral_data;
    depth_line_ram #(.HARDWARE(1)) native_ram(
        .clk,.clear,.clear_pair,.write_enable,.read_enable,
        .write_address,.read_address,.write_data,.read_data(native_data));
    depth_line_ram #(.HARDWARE(0)) behavioral_ram(
        .clk,.clear,.clear_pair,.write_enable,.read_enable,
        .write_address,.read_address,.write_data,.read_data(behavioral_data));
    function automatic [17:0] pattern(input integer address);
        pattern=18'((address*7919)^18'h2a955);
    endfunction
    task automatic tick;
        @(posedge clk); #1;
    endtask
    task automatic check(input [17:0] expected);
        assert(native_data===expected && behavioral_data===expected)
            else $fatal(1,"depth at %d: native=%h behavioral=%h expected=%h",
                read_address,native_data,behavioral_data,expected);
    endtask
    integer i;
    initial begin
        // Fill every physical word, with all eighteen data bits exercised.
        for(i=0;i<1024;i=i+1) begin
            @(negedge clk); write_enable=1; write_address=10'(i); write_data=pattern(i);
            tick();
        end
        for(i=0;i<1024;i=i+1) begin
            @(negedge clk); write_enable=0; read_enable=1; read_address=10'(i);
            tick(); check(pattern(i));
        end
        // Two full-word clears per cycle, without a byte-enable dependency.
        for(i=0;i<512;i=i+1) begin
            @(negedge clk); clear=1; clear_pair=9'(i); read_enable=0;
            tick();
        end
        for(i=0;i<1024;i=i+1) begin
            @(negedge clk); clear=0; read_enable=1; read_address=10'(i);
            tick(); check(0);
        end
        // Concurrent write/read of adjacent pixels must preserve independence.
        for(i=0;i<1024;i=i+1) begin
            @(negedge clk); write_enable=1; write_address=10'(i);
            write_data=pattern(i); read_address=10'(i^1);
            tick(); check(i[0] ? pattern(i^1) : 18'd0);
        end
        for(i=0;i<1024;i=i+1) begin
            @(negedge clk); write_enable=0; read_address=10'(i);
            tick(); check(pattern(i));
        end
        @(negedge clk); read_enable=0; read_address=0;
        repeat(3) begin tick(); check(pattern(1023)); end
        $display("PASS depth RAM: 4096 one-clock reads, paired clears, concurrent ports and disabled-read hold");
        $finish;
    end
endmodule
