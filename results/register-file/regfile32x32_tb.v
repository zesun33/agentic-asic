`timescale 1ns/1ps

module regfile32x32_tb;
    reg         clk;
    reg         rst_n;
    reg         we;
    reg  [4:0]  waddr;
    reg  [31:0] wdata;
    reg  [4:0]  raddr_a;
    reg  [4:0]  raddr_b;
    wire [31:0] rdata_a;
    wire [31:0] rdata_b;

    integer i, pass;
    reg [31:0] expected [0:31];

    regfile32x32 dut (
        .clk(clk),
        .rst_n(rst_n),
        .we(we),
        .waddr(waddr),
        .wdata(wdata),
        .raddr_a(raddr_a),
        .raddr_b(raddr_b),
        .rdata_a(rdata_a),
        .rdata_b(rdata_b)
    );

    always #5 clk = ~clk;

    initial begin
        clk = 0;
        rst_n = 0;
        we = 0;
        waddr = 5'd0;
        wdata = 32'd0;
        raddr_a = 5'd0;
        raddr_b = 5'd0;

        repeat (2) @(negedge clk);
        rst_n = 1;
        // Read reset state, then a unique word and its complement at every address.
        for (pass = 0; pass < 3; pass = pass + 1) begin
            for (i = 0; i < 32; i = i + 1) begin
                @(negedge clk);
                expected[i] = pass == 0 ? 0 :
                    ((32'hA5A50000 + i) ^ {32{pass == 2}});
                we = pass != 0;
                waddr = i[4:0];
                wdata = expected[i];
            end
            @(negedge clk);
            we = 0;
            wdata = 32'hdeadbeef;
            for (i = 0; i < 32; i = i + 1) begin
                raddr_a = i[4:0];
                raddr_b = 5'd31 - i[4:0];
                #1;
                if (rdata_a !== expected[i] || rdata_b !== expected[31-i])
                    $fatal(1, "pass %0d addr A=%0d B=%0d got %h %h", pass, i, 31-i, rdata_a, rdata_b);
            end
        end

        $display("PASS: regfile32x32 dual-port readback of 32 locations");
        $finish(0);
    end
endmodule
