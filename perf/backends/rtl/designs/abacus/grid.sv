// The grid: GRID x GRID multiply-accumulate units (a systolic array). Each unit keeps one sum of the result, passes A's numbers on to the right
// and B's down, and works in every cycle in which it gets both.
//
//            b[0]  b[1]  b[2]          one step enters in a cycle: a column of A at the left and a row of B at the top.
//             |     .     .            Row r and column c get theirs r and c cycles late (the delay lines), so that
//    a[0] -- unit--unit--unit          the two numbers that belong together meet in unit (r, c), r + c cycles after
//             |     |     |            the step entered. The last unit works 2 x (GRID - 1) cycles after the first.
//    a[1] .- unit--unit--unit
module unit import types::*; (
  input  logic clk, rst,
  input  number_t a_in, b_in,
  output number_t a_out, b_out,
  output logic signed [31:0] sum,
  output logic work);
  logic signed [15:0] product;
  assign product = a_in.x * b_in.x;
  assign work    = a_in.on && b_in.on;
  always_ff @(posedge clk) begin
    a_out <= a_in;
    b_out <= b_in;
    if (work) sum <= (a_in.first ? 32'sd0 : sum) + 32'(product);
    if (rst) {a_out.on, b_out.on} <= '0;
  end
endmodule

module grid import types::*; #(parameter int GRID = 8) (
  input  logic clk, rst,
  input  logic step, first,                       // a step enters now; it is the first of its tile
  input  logic [5:0] rows, cols,                  // how many rows and columns have numbers: fewer at the edges of a matrix
  input  logic [GRID-1:0][7:0] a, b,              // one number for each row, and one for each column
  output logic [GRID-1:0][GRID-1:0][31:0] sum,
  output logic [GRID-1:0][GRID-1:0] work,         // which units multiply in this cycle
  output logic moving,                            // a step is still on its way, so the sums aren't finished
  output logic [31:0] ends);                      // only for the profiler: cycles until the last one has crossed
  number_t to_right[GRID][GRID+1], down[GRID+1][GRID];
  for (genvar i = 0; i < GRID; i++) begin : line  // the delay lines. Their first register is the one behind the scratchpad's read port
    number_t a_late[i+1], b_late[i+1];
    always_ff @(posedge clk) begin
      a_late[0] <= '{on: !rst && step && i < int'(rows), first: first, x: a[i]};
      b_late[0] <= '{on: !rst && step && i < int'(cols), first: first, x: b[i]};
      for (int d = 1; d <= i; d++) begin
        a_late[d] <= rst ? '0 : a_late[d-1];
        b_late[d] <= rst ? '0 : b_late[d-1];
      end
    end
    assign to_right[i][0] = a_late[i];
    assign down[0][i]     = b_late[i];
  end
  for (genvar r = 0; r < GRID; r++) begin : row
    for (genvar c = 0; c < GRID; c++) begin : col
      unit unit (.clk, .rst, .a_in(to_right[r][c]), .a_out(to_right[r][c+1]), .b_in(down[r][c]), .b_out(down[r+1][c]), .sum(sum[r][c]), .work(work[r][c]));
    end
  end
  logic [2*GRID-2:0] wave;                        // the steps that entered in the last 2 x GRID - 1 cycles: the time one needs to cross
  always_ff @(posedge clk) wave <= rst ? '0 : {wave[2*GRID-3:0], step};
  assign moving = |wave;
  always_comb begin
    ends = 0;
    for (int i = 2 * GRID - 2; i >= 0; i--) if (wave[i]) ends = 32'(2 * GRID - 1 - i);
  end
endmodule
