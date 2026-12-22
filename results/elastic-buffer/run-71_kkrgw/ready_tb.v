`timescale 1ns/1ps
module dut_tb;
    reg clk, rst, valid_i, ready_i;
    reg [7:0] d;
    wire ready_o, valid_o;
    wire [7:0] q;

    dut u_dut (
        .clk(clk), .rst(rst), .valid_i(valid_i), .ready_i(ready_i),
        .d(d), .ready_o(ready_o), .valid_o(valid_o), .q(q)
    );

    reg [7:0] expected;
    reg blocked;
    reg [31:0] rng;
    integer cycles, accepted, retired, flushed, stalls, replacements;
    integer occupancy, before_random, i;

    task step;
        input reset, offer, consume;
        input [7:0] payload;
        reg pop, push;
        begin
            rst = reset;
            valid_i = offer;
            ready_i = consume;
            d = payload;
            #4;
            cycles = cycles + 1;
            blocked = 0;
            if (rst) begin
                flushed = flushed + occupancy;
                occupancy = 0;
            end else begin
                // Check the old head before accounting for either transfer.
                if (valid_o !== occupancy[0] || (occupancy && q !== expected))
                    $fatal(1, "cycle %0d: invalid head valid=%b q=%h expected=%0d/%h",
                           cycles, valid_o, q, occupancy, expected);
                pop = valid_o && ready_i;
                if (ready_o !== (occupancy == 0 || pop))
                    $fatal(1, "cycle %0d: ready_o=%b with occupancy=%0d and ready_i=%b",
                           cycles, ready_o, occupancy, ready_i);
                push = valid_i && ready_o;
                blocked = valid_i && !ready_o;
                if (valid_o && !ready_i) stalls = stalls + 1;
                if (pop && push) replacements = replacements + 1;
                if (pop) begin
                    retired = retired + 1;
                    occupancy = occupancy - 1;
                end
                if (push) begin
                    expected = d;
                    accepted = accepted + 1;
                    occupancy = occupancy + 1;
                end
            end

            clk = 1;
            #1;
            if (occupancy < 0 || occupancy > 1 || valid_o !== occupancy[0])
                $fatal(1, "cycle %0d: valid_o=%b expected occupancy=%0d", cycles, valid_o, occupancy);
            if (occupancy && q !== expected)
                $fatal(1, "cycle %0d: q=%h expected payload=%h", cycles, q, expected);
            if (accepted - retired - flushed !== valid_o)
                $fatal(1, "cycle %0d: transaction conservation failed", cycles);
            #4 clk = 0;
            #1;
        end
    endtask

    initial begin
        clk = 0;
        cycles = 0;
        occupancy = 0;
        accepted = 0;
        retired = 0;
        flushed = 0;
        stalls = 0;
        replacements = 0;

        // Fill, keep the next offer stable through a stall, replace twice, drain.
        step(1, 0, 0, 8'h00);
        step(0, 1, 0, 8'ha5);
        step(0, 1, 0, 8'h3c);
        step(0, 1, 0, 8'h3c);
        step(0, 1, 1, 8'h3c);
        step(0, 1, 1, 8'hff);
        step(0, 0, 1, 8'h00);

        // Flush one stalled word. It must never appear after reset.
        step(0, 1, 0, 8'h5a);
        step(0, 0, 0, 8'h11);
        step(0, 1, 0, 8'hee);
        step(1, 1, 0, 8'hee);
        step(0, 0, 1, 8'h00);

        // Fixed xorshift32 stream. A blocked producer holds valid and data.
        before_random = accepted;
        rng = 32'h91c4e753;
        for (i = 0; i < 2048; i = i + 1) begin
            rng = rng ^ (rng << 13);
            rng = rng ^ (rng >> 17);
            rng = rng ^ (rng << 5);
            step(0, blocked || rng[0], rng[1], blocked ? d : rng[15:8]);
        end
        if (blocked) step(0, 1, 1, d);
        step(0, 0, 1, 8'h00);
        step(0, 0, 1, 8'h00);
        if (cycles < 2062 || accepted - before_random < 500 || stalls < 100 ||
            replacements < 100 || flushed != 1 || occupancy != 0 || accepted != retired + flushed)
            $fatal(1, "insufficient handshakes or incomplete drain");
        $display("PASS: %0d cycles, %0d accepted, %0d retired, %0d flushed, %0d stalls, %0d replacements",
                 cycles, accepted, retired, flushed, stalls, replacements);
        $finish;
    end
endmodule
