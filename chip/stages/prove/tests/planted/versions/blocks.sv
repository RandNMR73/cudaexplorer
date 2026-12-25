// The plain way to write each block.
module sum (input logic [15:0] a, b, output logic [15:0] y, output logic zero);
  assign y = (a & b) + (a | b);
  assign zero = y == 0;
endmodule

module average (input logic clk, rst, valid, input logic [7:0] x, output logic [7:0] y);
  logic [7:0] last[4];
  logic [9:0] total;
  always_comb total = 10'(last[0]) + 10'(last[1]) + 10'(last[2]) + 10'(last[3]);
  always_ff @(posedge clk)
    if (rst) for (int i = 0; i < 4; i++) last[i] <= 0;
    else if (valid) begin
      last[0] <= x;
      for (int i = 1; i < 4; i++) last[i] <= last[i-1];
    end
  assign y = total[9:2];
endmodule
