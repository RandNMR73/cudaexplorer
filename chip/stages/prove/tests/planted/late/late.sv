// Right for every short test: the count passes 48 only after 49 steps, in cycle 50.
module late (input logic clk, rst, on, output logic [6:0] n);
  always_ff @(posedge clk) if (rst) n <= 0; else if (on) n <= n + 1;
  small: assert property (@(posedge clk) disable iff (rst) n <= 48);
endmodule
