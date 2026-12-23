`timescale 1ns/1ps
module startup;
    reg reference_clk=0,render_tick=0,pixel_tick=0;
    always #18.5 reference_clk=~reference_clk;
    always #8 render_tick=~render_tick;
    always #20 pixel_tick=~pixel_tick;
    reg render_enable=1,pixel_enable=1;
    wire render_clk=render_tick && render_enable;
    wire pixel_clk=pixel_tick && pixel_enable;
    // Cold start deliberately has no button reset or PLL-unlocked edge.
    reg reset_n=1,video_locked=1,render_locked=1,uart_rx=1;
    wire reset_render,reset_pixel,reset_serializer,uart_tx;
    reset_control startup_reset(.*);
    video_core core(.render_clk(render_clk),.pixel_clk(pixel_clk),
        .reset_render(reset_render),.reset_pixel(reset_pixel),
        .uart_rx(uart_rx),.uart_tx(uart_tx),
        .red(),.green(),.blue(),.de(),.hsync(),.vsync(),.x(),.y(),
        .video_x(),.video_y(),.geometry_ready(),.deadline_error(),.max_cycles());
    reg [7:0] requests[0:32],responses[0:77];
    integer received=0;
    reg [7:0] byte_received;
    initial begin
        forever begin
            @(negedge uart_tx);
            if(!reset_render) begin
                repeat(10) @(posedge render_clk);
                if(uart_tx!==0) $fatal(1,"UART response start bit");
                for(integer i=0;i<8;i=i+1) begin
                    repeat(21) @(posedge render_clk);
                    byte_received[i]=uart_tx;
                end
                repeat(21) @(posedge render_clk);
                if(uart_tx!==1) $fatal(1,"UART response stop bit");
                if(received>=78 || byte_received!==responses[received])
                    $fatal(1,"HELLO response byte %0d: got %02x expected %02x",received,byte_received,responses[received]);
                received=received+1;
            end
        end
    end
    task automatic send_byte(input reg [7:0] data);
        @(negedge render_clk);uart_rx=0;
        repeat(21) @(negedge render_clk);
        for(integer i=0;i<8;i=i+1) begin
            uart_rx=data[i];repeat(21) @(negedge render_clk);
        end
        uart_rx=1;repeat(21) @(negedge render_clk);
    endtask
    task automatic hello(input integer sequence_number);
        for(integer i=0;i<11;i=i+1) send_byte(requests[sequence_number*11+i]);
        wait(received==(sequence_number+1)*26);
    endtask
    always @(negedge reset_render)
        if(render_clk!==1) $fatal(1,"render reset released away from its clock edge");
    always @(negedge reset_pixel)
        if(pixel_clk!==1) $fatal(1,"pixel reset released away from its clock edge");
    always @(negedge reset_serializer)
        if(pixel_clk!==1) $fatal(1,"serializer reset released away from its pixel clock edge");
    initial begin
        $readmemh("build/startup-requests.hex",requests);
        $readmemh("build/startup-responses.hex",responses);
        #1;
        if(!reset_render || !reset_pixel || !reset_serializer) $fatal(1,"missing power-on reset");
        // A request crossing reset release is discarded; the identical retry
        // with its leading delimiter must work without reopening or a button.
        for(integer i=0;i<11;i=i+1) send_byte(requests[i]);
        if(received!=0) $fatal(1,"partial startup request was accepted");
        wait(!reset_render && !reset_pixel);
        // The real client waits for its reply timeout before retrying. Leave
        // at least one idle UART frame for a mid-byte receiver to resynchronize.
        repeat(231) @(negedge render_clk);
        hello(0);
        $display("PASS cold start with PLLs already locked; HELLO retry after reset overlap");
        // Lock loss must assert reset even when a target clock has stopped.
        pixel_enable=0;video_locked=0;
        #1;
        if(!reset_render || !reset_pixel || !reset_serializer) $fatal(1,"lock loss failed to assert reset");
        repeat(5) @(negedge reference_clk);
        video_locked=1;
        repeat(300) @(negedge reference_clk);
        if(reset_render || !reset_pixel || !reset_serializer) $fatal(1,"per-domain reset release with stopped pixel clock");
        hello(1);
        pixel_enable=1;wait(!reset_pixel);
        $display("PASS PLL relock and UART HELLO while pixel clock is stopped");
        @(negedge pixel_clk);
        render_enable=0;pixel_enable=0;reset_n=0;
        #1;
        if(!reset_render || !reset_pixel) $fatal(1,"button reset needs running clocks");
        repeat(5) @(negedge reference_clk);
        reset_n=1;
        repeat(300) @(negedge reference_clk);
        if(!reset_render || !reset_pixel) $fatal(1,"reset released without target clocks");
        render_enable=1;pixel_enable=1;
        wait(!reset_render && !reset_pixel && !reset_serializer);
        hello(2);
        $display("PASS reset with stopped clocks and first HELLO after release");
        $finish;
    end
    initial begin #2000000;$fatal(1,"startup test timed out: received=%0d reset=%b state=%h errors=%0d req=%b rx_count=%0d",received,reset_render,core.commands.state,core.commands.link.protocol_errors,core.commands.link.request_valid,core.commands.link.decoded_count);end
endmodule
