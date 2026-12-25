// The last two assumptions leave no run at all once n would be 3. The first assert is false, and nothing is left that could break it.
module clash (input logic clk, rst, step, output logic [3:0] n);
  logic begun = 0;
  always_ff @(posedge clk) begun <= 1;
  always_ff @(posedge clk) if (rst) n <= 0; else if (step) n <= n + 1;
  assert property (@(posedge clk) n < 8);
  assume property (@(posedge clk) begun |-> !rst);
  assume property (@(posedge clk) step);
  assume property (@(posedge clk) disable iff (rst) n < 3);
endmodule
