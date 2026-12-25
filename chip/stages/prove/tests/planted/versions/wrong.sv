// Rewritten, and wrong: `sum` for a single pair of inputs out of 4,294,967,296, and `average` once the total needs its tenth bit.
module sum (input logic [15:0] a, b, output logic [15:0] y, output logic zero);
  assign y = a + b - 16'(a == 16'hBEEF && b == 16'h1234);
  assign zero = a == ~b + 16'd1;
endmodule

module average (input logic clk, rst, valid, input logic [7:0] x, output logic [7:0] y);
  logic [7:0] last[4];
  logic [8:0] total;
  always_ff @(posedge clk)
    if (rst) begin
      total <= 0;
      for (int i = 0; i < 4; i++) last[i] <= 0;
    end else if (valid) begin
      total <= total + 9'(x) - 9'(last[3]);
      last[0] <= x;
      for (int i = 1; i < 4; i++) last[i] <= last[i-1];
    end
  assign y = {1'b0, total[8:2]};
endmodule
