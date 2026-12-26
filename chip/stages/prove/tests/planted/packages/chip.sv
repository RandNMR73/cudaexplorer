`define HOLDS(NAME, X) NAME: assert property (@(posedge clk) disable iff (rst) X)
`define NOW(X) assert (X)
// A row of N units: each passes its number on to the next one a cycle later, as in Abacus.
module row import types::*; #(parameter int N = 3) (
  input  logic clk, rst,
  input  number_t in,
  output number_t out[N],
  output logic moving);
  logic [N-1:0] wave;
  always_ff @(posedge clk) begin
    for (int i = 0; i < N; i++) out[i] <= rst ? '0 : i == 0 ? in : out[i-1];
    wave <= rst ? '0 : {wave[N-2:0], in.on};
  end
  assign moving = |wave;
  // each unit has a number exactly when a bit of the wave says so
  always_ff @(posedge clk) if (!rst) for (int i = 0; i < N; i++) in_step: assert (out[i].on == wave[i]);
  passed: assert property (@(posedge clk) disable iff (rst) out[0].on |=> out[1] == $past(out[0]));
  generate if (N > 100) begin : big never_built: assert property (@(posedge clk) 0); end endgenerate
  always_ff @(posedge clk) if (N == 1) not_taken: assert (0);
endmodule

module chip import types::*; (
  input  logic clk, rst, go,
  input  logic [3:0] x,
  output state_t state,
  output logic [2:0] count,
  output logic busy);
  number_t in, few[3], many[4];
  logic few_moving, many_moving;
  assign in = '{on: state == MUL, last: count == 4, x: x};
  row #(.N(3)) u_few  (.clk, .rst, .in, .out(few),  .moving(few_moving));
  row #(.N(4)) u_many (.clk, .rst, .in, .out(many), .moving(many_moving));
  always_ff @(posedge clk)
    if (rst) begin state <= IDLE; count <= 0; end
    else unique case (state)
      IDLE:  if (go) begin state <= MUL; count <= 0; end
      MUL:   if (count == 4) state <= DRAIN; else count <= count + 1;
      DRAIN: if (!many_moving) state <= IDLE;
      default: state <= IDLE;
    endcase
  assign busy = state != IDLE;
  function automatic logic small_enough(input logic [2:0] n);
    in_function: assert (n < 7);
    return n < 5;
  endfunction
  `HOLDS(in_range, count <= 4);
  `HOLDS(idle_is_empty, state == types::IDLE |-> !many_moving && !few_moving);
  always_ff @(posedge clk) if (!rst) `NOW(small_enough(count));
  finishes: cover property (@(posedge clk) disable iff (rst) state == DRAIN ##1 state == IDLE);
  `include "checks.svh"
endmodule
