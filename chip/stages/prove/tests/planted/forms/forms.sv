// Every way to write a property that is read, and those that aren't. t is 0 in cycle 1, the first after the reset, and counts up to 15.
`define NEVER(NAME, X) NAME: assert property (@(posedge clk) disable iff (rst) !(X))
module forms (input logic clk, rst, input logic [3:0] pick, output logic [3:0] t);
  always_ff @(posedge clk) if (rst) t <= 0; else if (t != 15) t <= t + 1;

  default clocking @(posedge clk); endclocking
  default disable iff (rst);
  property next(x);
    x |=> t != 0;
  endproperty
  property steps;
    t == 3 |=> t == 4;
  endproperty
  sequence two; t == 5 ##1 t == 6; endsequence

  // these hold
  h1: assert property (steps) else $error("t went from 3 to %0d", t);
  h2: assert property (two |-> $past(t) == 5);
  h3: assert property (t == 2 |-> ##2 t == 4 ##1 t == 5);
  h4: assert property (@(posedge clk) not (t == 4 && $past(t) == 9));
  h5: assert property ($rose(t[2]) |-> !t[1] && $fell(t[1]));
  always_ff @(posedge clk) begin
    if (!rst && t > 3) h6: assert (t > 2) else begin $error("small"); end
    h7: assert (t == 15 -> t[0]) $display("fine"); else $fatal(1, "even");
  end
  always_comb h8: assert final (t <= 15);

  // these fail, in the cycle that their names say
  f8: assert property (two |=> t == 8);
  f6: assert property (t == 2 |-> ##2 t == 4 ##1 t == 9);
  f5: assert property (t == 3 |=> t == 5);
  f3: assert property (@(posedge clk) disable iff (rst || t < 2) $stable(t));
  f10: assert property (not (t == 9));
  always_ff @(posedge clk) f1: assert (rst || t != 0);

  // seen in the cycle that their names say, or never
  c7: cover property (t == 5 ##1 t == 6);
  c9: cover property (@(posedge clk) t == 7 |=> 1);
  `NEVER(f12, t == 11);
  `NEVER(h9, t == 11 && $past(t) != 10);

  never: cover property (t == 6 ##1 t == 6);

  // these can't be read: each must be named
  n1: assert property (t == 1 |-> ##[1:3] t == 3);
  n2: assert property (t == 1 |-> s_eventually t == 9);
  n3: assert property (t == 1 ##1 t[*2] |-> t == 3);
  n4: assert property (next(t == 1));
  n5: assert property (t inside {[0:15]});
  n6: assert property (t < 16 until t == 9);
  always_comb n7: assert (!$isunknown(t));
  `ifdef SOMETHING_ELSE
  left_out: assert property (t == 99);
  `endif
endmodule
