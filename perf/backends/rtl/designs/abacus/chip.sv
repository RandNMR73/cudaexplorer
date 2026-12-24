// The chip: a list of commands, worked through in order, a scratchpad in banks, a data mover and the grid.
//
//     main memory <--> data mover --> scratchpad (BANKS, one port each) --> grid --> finished sums --> data mover
//
// One command starts in a cycle, in order. LOAD and STORE need the one data mover, MUL needs the grid; each goes on by itself once it has
// started, so a load can run beside a multiply. The next command starts only when its own needs are met, and holds up all behind it.
module chip import types::*; #(parameter int GRID = 8, PAD_KB = 16, BANKS = 4) (
  input  logic clk, rst,
  output logic done,
  output logic [15:0] at,                         // the next command: its place in the list, and what it is
  input  command_t    c,
  output logic        ask, ask_store,             // main memory: this many rows from this byte on. A row is GRID bytes in, or GRID sums out
  output logic [31:0] ask_at,
  output logic [15:0] ask_rows,
  input  logic        row,                        // a row moves in this cycle: it is in `row_in`, or `row_out` was taken
  input  logic [GRID-1:0][7:0]  row_in,
  output logic [GRID-1:0][31:0] row_out);

  localparam int ROWS = PAD_KB * 1024 / GRID, BANK_ROWS = ROWS / BANKS;     // a row of the scratchpad is one number for each row of the grid

  // ---- commands
  logic running, start, start_mul;
  logic [31:0] sums_in;                           // only for the profiler: cycles until the last step has crossed the grid
  logic g_busy, g_last, step, moving;
  logic m_busy, m_store;
  assign running = !rst && !done;
  always_comb begin
    case (c.op)
      LOAD:    start = !m_busy;
      MUL:     start = !g_busy || g_last;                       // the grid can take the next one with its last step
      STORE:   start = !m_busy && !g_busy && !moving;           // the sums must be finished
      WAIT:    start = !m_busy || m_store;
      default: start = !m_busy && !g_busy && !moving;
    endcase
    start &= running;
  end
  assign start_mul = start && c.op == MUL;
  always_ff @(posedge clk) begin
    if (rst) {at, done} <= '0;
    else if (start) begin
      at <= at + 1;
      if (c.op == END) done <= 1;
    end
  end

  // ---- the data mover: one load or store at a time
  logic [15:0] m_at, m_left, m_row;
  logic [31:0] m_pad;
  assign ask       = start && (c.op == LOAD || c.op == STORE);
  assign ask_store = c.op == STORE;
  assign ask_at    = c.y;
  assign ask_rows  = c.count;
  always_ff @(posedge clk) begin
    if (rst) m_busy <= 0;
    else if (ask) begin
      {m_busy, m_store, m_at, m_left, m_row, m_pad} <= {1'b1, ask_store, at, c.count, 16'd0, c.x};
    end else if (row) begin
      m_row  <= m_row + 1;
      m_pad  <= m_pad + 1;
      m_left <= m_left - 1;
      if (m_left == 1) m_busy <= 0;
    end
  end

  // ---- the scratchpad: each bank gives or takes one row in a cycle. The mover's rows can't be held back, so they go first
  logic [GRID-1:0][7:0] pad[ROWS], a_now, a_kept, b_now;
  logic [31:0] a_row, b_row, a_bank, b_bank, m_bank;
  logic m_write, have_a, a_ok, b_ok, read_a;
  assign m_write = m_busy && !m_store && row;
  assign m_bank  = m_pad / BANK_ROWS;
  assign a_bank  = a_row / BANK_ROWS;
  assign b_bank  = b_row / BANK_ROWS;
  assign a_ok    = have_a || !(m_write && m_bank == a_bank);
  assign b_ok    = !(m_write && m_bank == b_bank);
  assign step    = g_busy && a_ok && b_ok && (have_a || a_bank != b_bank);
  assign read_a  = g_busy && a_ok && !have_a && !step;          // A's row alone, kept until B's can be read as well
  assign a_now   = have_a ? a_kept : pad[a_row];
  assign b_now   = pad[b_row];
  always_ff @(posedge clk) begin
    if (m_write) pad[m_pad] <= row_in;
    if (read_a) a_kept <= pad[a_row];
    have_a <= !rst && (read_a || have_a && !step);
  end

  // ---- the multiply under way: `k` counts its steps
  logic [15:0] g_at, k, g_count;
  logic        g_first;
  logic [5:0]  g_rows, g_cols;
  assign g_last = step && k == g_count - 1;
  always_ff @(posedge clk) begin
    if (rst) g_busy <= 0;
    else if (start_mul) begin
      {g_busy, g_at, g_count, g_first, g_rows, g_cols} <= {1'b1, at, c.count, c.first, c.rows, c.cols};
      {a_row, b_row, k} <= {c.x, c.y, 16'd0};
    end else if (step) begin
      {a_row, b_row, k} <= {a_row + 1, b_row + 1, k + 16'd1};
      if (g_last) g_busy <= 0;
    end
  end
  logic signed [31:0] sum[GRID][GRID], out[GRID][GRID];
  logic work[GRID][GRID];
  grid #(GRID) grid (.clk, .rst, .step, .first(g_first && k == 0), .rows(g_rows), .cols(g_cols), .a(a_now), .b(b_now), .sum, .work, .moving, .ends(sums_in));

  // ---- finished sums: a store takes them all at once, so that the grid is free while they go out row by row
  always_ff @(posedge clk) if (ask && ask_store) out <= sum;
  always_comb for (int i = 0; i < GRID; i++) row_out[i] = out[m_row[$clog2(GRID)-1:0]][i];
endmodule
