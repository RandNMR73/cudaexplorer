// What is around the chip: the model of main memory, the list of commands, and counters that only watch. None of it is part of the chip.

// Main memory: the first bytes come MEM_LATENCY cycles after they are asked for, then at most MEM_BW bytes in a cycle. One request at a time.
// Nothing waits for a store to be written, only for it to be taken, at the same MEM_BW.
module memory #(parameter int GRID = 8, MEM_BW = 16, MEM_LATENCY = 40, BYTES = 1 << 19) (
  input  logic clk, rst,
  input  logic ask, ask_store,
  input  logic [31:0] ask_at,
  input  logic [15:0] ask_rows,
  output logic row,
  output logic [GRID-1:0][7:0]  row_in,
  input  logic [GRID-1:0][31:0] row_out,
  output logic late,                              // nothing has come yet
  output logic [31:0] ends);                      // only for the profiler: cycles until the last row has moved
  localparam int LOAD_CYCLES  = GRID > MEM_BW ? GRID / MEM_BW : 1;            // for one row: a wider memory doesn't help, the mover takes one a cycle
  localparam int STORE_CYCLES = 4 * GRID > MEM_BW ? 4 * GRID / MEM_BW : 1;
  logic [7:0]  bytes[BYTES];
  logic [31:0] from, late_n, part;
  logic [15:0] left;
  logic        store;
  assign late = left != 0 && late_n != 0;
  assign row  = left != 0 && late_n == 0 && part == 32'(store ? STORE_CYCLES : LOAD_CYCLES) - 1;
  assign ends = late_n + 32'(left) * 32'(store ? STORE_CYCLES : LOAD_CYCLES) - part;
  always_comb for (int i = 0; i < GRID; i++) row_in[i] = bytes[from + 32'(i)];
  always_ff @(posedge clk) begin
    if (rst) left <= 0;
    else if (ask) {store, from, left, part, late_n} <= {ask_store, ask_at, ask_rows, 32'd0, ask_store ? 32'd0 : 32'(MEM_LATENCY - 1)};
    else if (left != 0) begin
      if (late_n != 0) late_n <= late_n - 1;
      else part <= row ? 0 : part + 1;
      if (row) begin
        left <= left - 1;
        from <= from + 32'(store ? 4 * GRID : GRID);
        if (store) for (int i = 0; i < GRID; i++) for (int j = 0; j < 4; j++) bytes[from + 32'(4 * i + j)] <= row_out[i][8*j +: 8];
      end
    end
  end
endmodule

module abacus import types::*; #(parameter int GRID = 8, PAD_KB = 16, BANKS = 4, MEM_BW = 16, MEM_LATENCY = 40, OVERLAP = 1) (
  input logic clk, rst, output logic done);
  localparam int COMMANDS = 1 << 14;
  logic [95:0] commands[COMMANDS];
  logic [15:0] at, ask_rows;
  logic [31:0] ask_at, ends;
  logic ask, ask_store, row, late;
  logic [GRID-1:0][7:0]  row_in;
  logic [GRID-1:0][31:0] row_out;
  command_t c;
  assign c = commands[at[13:0]];
  chip #(GRID, PAD_KB, BANKS, MEM_BW, OVERLAP) chip (.*);
  memory #(GRID, MEM_BW, MEM_LATENCY) memory (.*);

  // ---- why the grid takes no step in a cycle. The first that holds is the reason (design.py has the order and the words)
  logic [1:0] ahead[COMMANDS];                    // from the list, for each place in it: [0] a store and [1] a load that the next multiply needs come before it
  logic free, sums_last, need_sums, need_load, w_mover_bank, w_same_bank, w_command, w_late, w_bytes, w_storing, w_order, w_sums, w_row, w_out;
  logic [15:0] who, active;
  wire op_t op = c.op;
  assign {need_load, need_sums} = ahead[at[13:0]];
  assign free         = chip.running && !chip.g_busy;                                    // no multiply under way
  assign w_mover_bank = chip.g_busy && !chip.step && chip.room && (!chip.a_ok || !chip.b_ok);         // the mover writes to a bank the grid reads
  assign w_same_bank  = chip.g_busy && !chip.step && chip.room && chip.a_ok && chip.b_ok;             // A and B are in one bank
  // with OVERLAP, a tile's last step waits until the sums of the tile before have a sure way out
  assign w_row        = chip.g_busy && !chip.room && (chip.m_hold || !chip.m_busy);      // they are still crossing the grid: not even their first row is whole
  assign w_out        = chip.g_busy && !chip.room && !w_row;                             // they are going out, but wouldn't be gone in time
  assign w_command    = free && chip.start;                                              // one command starts in a cycle
  // sums that are to be stored need the grid's last steps and the mover: when it waits for both, the one that ends later is the reason
  assign sums_last    = OVERLAP == 0 && need_sums && chip.moving && chip.sums_in >= ends;
  assign w_late       = free && !chip.start && !sums_last && chip.m_busy && !chip.m_store && need_load && late;
  assign w_bytes      = free && !chip.start && !sums_last && chip.m_busy && !chip.m_store && need_load && !late;
  assign w_storing    = free && !chip.start && !sums_last && chip.m_busy && chip.m_store && !chip.m_hold;              // earlier sums are still going out
  assign w_order      = free && !chip.start && !sums_last && chip.m_busy && !chip.m_store && !need_load;
  assign w_sums       = free && !chip.start && (sums_last || chip.m_hold || !chip.m_busy && chip.moving);             // the last steps are still crossing the grid
  assign who          = chip.g_busy ? chip.g_at : at;                                    // the command that this cycle belongs to
  assign active       = 16'(chip.g_rows) * 16'(chip.g_cols);

  // ---- counters, read at the end: multiplies in each unit, and rows in or out of each bank
  logic [31:0] unit_n[GRID*GRID], bank_n[BANKS];
  always_ff @(posedge clk) begin
    if (!rst) begin
      for (int r = 0; r < GRID; r++) for (int k = 0; k < GRID; k++) if (chip.work[r][k]) unit_n[r*GRID+k] <= unit_n[r*GRID+k] + 1;
      for (int b = 0; b < BANKS; b++)                                                    // a bank has one port, so at most one of these is so
        if (chip.m_write && chip.m_bank == 32'(b) || (chip.read_a || chip.step && !chip.have_a) && chip.a_bank == 32'(b) || chip.step && chip.b_bank == 32'(b))
          bank_n[b] <= bank_n[b] + 1;
    end
  end
endmodule
