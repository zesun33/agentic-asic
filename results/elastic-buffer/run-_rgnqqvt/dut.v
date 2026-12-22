module dut(input clk,rst,valid_i,ready_i,input [7:0] d,output ready_o,output reg valid_o,output reg [7:0] q);
assign ready_o = !valid_o || valid_i;
always @(posedge clk) if(rst) begin valid_o<=0; q<=0; end else if(ready_o) begin valid_o<=valid_i; if(valid_i) q<=d; end
endmodule
