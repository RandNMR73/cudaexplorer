// The chip: a list of commands, worked through in order, a scratchpad in banks, a data mover and the grid.
//
//     main memory <--> data mover --> scratchpad (BANKS, one port each) --> grid --> finished sums --> data mover
//
// One command starts in a cycle, in order. LOAD and STORE need the one data mover, MUL needs the grid; each goes on by itself once it has
// started, so a load can run beside a multiply. The next command starts only when its own needs are met, and holds up all behind it.
//
// With OVERLAP, a tile's first step enters right behind the last tile's last step. The timing, for a last step that enters in cycle t:
//   - Unit (r, c) puts its finished sum aside in t + 1 + r + c (grid.sv). So row r of the sums is whole from t + GRID + 1 + r on. A store takes at
//     most one row a cycle, so it can go as soon as row 0 is whole, and never catches up with the grid. The mover takes the command before that and
//     holds it (`m_hold`), so that the next multiply isn't stuck behind it in the list.
//   - The next tile writes over row r from t' + 1 + r on, if its own last step enters in t'. The rows leave no faster than that, so it is enough that
//     the last row has left by then. Main memory takes a store at a fixed rate, so the chip can count that out (`out_n`). When it isn't so yet, the
//     tile's last step waits (`room`). That is how a tile with few steps comes to wait for the store of the one before.
//   - A second set of finished sums would not help for long: every tile needs its GRID rows, and more cycles than that, in the one mover.
module chip import types::*; #(parameter int GRID = 8, PAD_KB = 16, BANKS = 4, MEM_BW = 16, OVERLAP = 1) (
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
  logic running, start, start_mul, start_store;
  logic [31:0] sums_in;                           // only for the profiler: cycles until the last step has crossed the grid
  logic g_busy, g_last, step, moving;
  logic m_busy, m_store, m_hold;                  // m_hold: a store that the mover has taken, but whose sums aren't there yet
  assign running = !rst && !done;
  always_comb begin
    case (c.op)
      LOAD:    start = !m_busy;
      MUL:     start = !g_busy || g_last;                       // the grid can take the next one with its last step
      STORE:   start = start_store;
      WAIT:    start = !m_busy || m_store;
      default: start = !m_busy && !g_busy && !moving;
    endcase
    start &= running;
  end
  assign start_mul   = start && c.op == MUL;
  assign start_store = running && c.op == STORE && !m_busy && (OVERLAP != 0 || !g_busy && !moving);      // without OVERLAP the sums must be finished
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
  logic [31:0] m_to;                              // where a store that is held will go
  logic        sums_ok;                           // the first row of finished sums is whole, or will be before it is read
  assign ask_store = m_hold ? sums_ok : start_store && sums_ok;
  assign ask       = ask_store || start && c.op == LOAD;
  assign ask_at    = m_hold ? m_to : c.y;
  assign ask_rows  = m_hold ? m_left : 16'(c.count);
  always_ff @(posedge clk) begin
    if (rst) {m_busy, m_hold} <= '0;
    else if (start && (c.op == LOAD || c.op == STORE)) begin
      {m_busy, m_store, m_at, m_left, m_row, m_pad, m_to} <= {1'b1, start_store, at, 16'(c.count), 16'd0, c.x, c.y};
      m_hold <= start_store && !sums_ok;
    end else if (m_hold) begin
      if (sums_ok) m_hold <= 0;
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
  assign step    = g_busy && room && a_ok && b_ok && (have_a || a_bank != b_bank);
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
  logic        g_first, g_ends;                   // g_ends: this multiply finishes its tile
  logic        out_free, room;                    // room: this step isn't a tile's last, or its sums have a place to go
  logic [5:0]  g_rows, g_cols;
  assign g_last = step && k == g_count - 1;
  assign room   = !(g_ends && k == g_count - 1) || out_free;
  always_ff @(posedge clk) begin
    if (rst) g_busy <= 0;
    else if (start_mul) begin
      {g_busy, g_at, g_count, g_first, g_ends, g_rows, g_cols} <= {1'b1, at, 16'(c.count), c.first, c.last, c.rows, c.cols};
      {a_row, b_row, k} <= {c.x, c.y, 16'd0};
    end else if (step) begin
      {a_row, b_row, k} <= {a_row + 1, b_row + 1, k + 16'd1};
      if (g_last) g_busy <= 0;
    end
  end
  logic signed [31:0] out[GRID][GRID];
  logic work[GRID][GRID];
  grid #(GRID, OVERLAP) grid (.clk, .rst, .step, .first(g_first && k == 0), .last(g_ends && g_last), .take(ask_store), .rows(g_rows), .cols(g_cols),
                              .a(a_now), .b(b_now), .out, .work, .moving, .ends(sums_in));

  // ---- finished sums: when they may go out, and when the next tile may put its own in their place
  localparam int STORE_CYCLES = 4 * GRID > MEM_BW ? 4 * GRID / MEM_BW : 1;               // main memory's, for one row of sums
  generate if (OVERLAP != 0) begin : overlap
    logic [GRID-1:0] ended;                       // which of the last GRID cycles a tile's last step entered in
    logic            full;                        // sums are finished or about to be, and no store has gone for them
    logic            whole;                       // their first row is whole
    logic [15:0]     out_n, m_rows;               // of the newest store: cycles until its last row has been taken, that one counted, and its rows
    assign sums_ok  = whole || ended[GRID-1];
    assign out_free = !full && out_n <= 16'(m_rows) + 1;
    always_ff @(posedge clk) begin
      ended <= rst ? '0 : GRID'({ended, g_ends && g_last});
      full  <= !rst && (g_ends && g_last || full && !ask_store);
      whole <= !rst && sums_ok && !ask_store;
      if (ask_store) m_rows <= ask_rows;
      out_n <= rst ? '0 : ask_store ? ask_rows * 16'(STORE_CYCLES) : out_n - 16'(out_n != 0);
    end
  end else begin : one_by_one
    assign sums_ok  = 1;                          // a store starts only once they are
    assign out_free = 1;
  end endgenerate
  always_comb for (int i = 0; i < GRID; i++) row_out[i] = out[m_row[$clog2(GRID)-1:0]][i];
endmodule
