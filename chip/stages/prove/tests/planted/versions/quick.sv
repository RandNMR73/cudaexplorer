// The same blocks, rewritten to be smaller or faster. Both are right.
module sum (input logic [15:0] a, b, output logic [15:0] y, output logic zero);
  assign y = a + b;                                   // (a & b) + (a | b) is a + b
  assign zero = a == ~b + 16'd1;
endmodule

module average (input logic clk, rst, valid, input logic [7:0] x, output logic [7:0] y);
  logic [7:0] last[4];
  logic [9:0] total;                                  // kept up to date: one add and one subtract instead of three adds
  always_ff @(posedge clk)
    if (rst) begin
      total <= 0;
      for (int i = 0; i < 4; i++) last[i] <= 0;
    end else if (valid) begin
      total <= total + 10'(x) - 10'(last[3]);
      last[0] <= x;
      for (int i = 1; i < 4; i++) last[i] <= last[i-1];
    end
  assign y = total[9:2];
endmodule
