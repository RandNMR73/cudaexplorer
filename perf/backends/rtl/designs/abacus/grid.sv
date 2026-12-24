// The grid: GRID x GRID multiply-accumulate units (a systolic array). Each unit keeps one sum of the result, passes A's numbers on to the right
// and B's down, and works in every cycle in which it gets both.
//
//            b[0]  b[1]  b[2]          one step enters in a cycle: a column of A at the left and a row of B at the top.
//             |     .     .            Row r and column c get theirs r and c cycles late (the delay lines), so that
//    a[0] -- unit--unit--unit          the two numbers that belong together meet in unit (r, c), r + c cycles after
//             |     |     |            the step entered. The last unit works 2 x (GRID - 1) cycles after the first.
//    a[1] .- unit--unit--unit
//
// Finished sums are put aside in `out`, so that a store can send them away while the grid works on the next tile.
//   OVERLAP=0: all at once, when `take` says so. By then the tile's last step must have crossed the whole grid.
//   OVERLAP=1: each unit puts its own aside in the cycle of its last multiply. Say a tile's last step enters in cycle t. Unit (r, c) finishes in
//              t + 1 + r + c, and if the next tile's first step enters in t + 1, that reaches the unit one cycle later: the two never meet. So the
//              next tile can follow right behind, with the registers that are there anyway. It costs one more bit with each of A's numbers.
//              What must not happen is that a tile finishes before the last one's sums have left `out`; chip.sv sees to that.
module grid import types::*; #(parameter int GRID = 8, OVERLAP = 1) (
  input  logic clk, rst,
  input  logic step, first, last,                 // a step enters now; it is the first of its tile, or the last
  input  logic take,                              // OVERLAP=0: put every sum aside now
  input  logic [5:0] rows, cols,                  // how many rows and columns have numbers: fewer at the edges of a matrix
  input  logic [GRID-1:0][7:0] a, b,              // one number for each row, and one for each column
  output logic signed [31:0] out[GRID][GRID],     // the finished sums, put aside
  output logic work[GRID][GRID],                  // which units multiply in this cycle
  output logic moving,                            // a step is still on its way, so the sums aren't finished
  output logic [31:0] ends);                      // only for the profiler: cycles until the last one has crossed

  // ---- the delay lines: row r's and column r's use r + 1 registers. The first is the one behind the scratchpad's read port
  number_t a_late[GRID][GRID], b_late[GRID][GRID];
  always_ff @(posedge clk)
    for (int i = 0; i < GRID; i++) begin
      a_late[i][0] <= '{on: !rst && step && i < int'(rows), first: first, last: last && OVERLAP != 0, x: a[i]};
      b_late[i][0] <= '{on: !rst && step && i < int'(cols), first: first, last: 1'b0, x: b[i]};
      for (int d = 1; d < GRID; d++) if (d <= i) begin
        a_late[i][d] <= rst ? '0 : a_late[i][d-1];
        b_late[i][d] <= rst ? '0 : b_late[i][d-1];
      end
    end

  // ---- the units: what comes in from the left and from above, and what is kept
  logic signed [31:0] sum[GRID][GRID], next[GRID][GRID];
  number_t a_in[GRID][GRID], b_in[GRID][GRID], a_out[GRID][GRID], b_out[GRID][GRID];
  always_comb
    for (int r = 0; r < GRID; r++) for (int c = 0; c < GRID; c++) begin
      a_in[r][c] = c == 0 ? a_late[r][r] : a_out[r][c-1];
      b_in[r][c] = r == 0 ? b_late[c][c] : b_out[r-1][c];
      work[r][c] = a_in[r][c].on && b_in[r][c].on;
      next[r][c] = (a_in[r][c].first ? 0 : sum[r][c]) + a_in[r][c].x * b_in[r][c].x;
    end
  always_ff @(posedge clk)
    for (int r = 0; r < GRID; r++) for (int c = 0; c < GRID; c++) begin
      a_out[r][c] <= rst ? '0 : a_in[r][c];
      b_out[r][c] <= rst ? '0 : b_in[r][c];
      if (work[r][c]) sum[r][c] <= next[r][c];
      if (OVERLAP != 0 ? work[r][c] && a_in[r][c].last : take) out[r][c] <= OVERLAP != 0 ? next[r][c] : sum[r][c];
    end

  // ---- which steps entered in the last 2 x GRID - 1 cycles: the time one needs to cross
  logic [2*GRID-2:0] wave;
  always_ff @(posedge clk) wave <= rst ? '0 : {wave[2*GRID-3:0], step};
  assign moving = |wave;
  always_comb begin
    ends = 0;
    for (int i = 2 * GRID - 2; i >= 0; i--) if (wave[i]) ends = 32'(2 * GRID - 1 - i);
  end
endmodule
