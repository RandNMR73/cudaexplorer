// An N x N grid of multiply-accumulate units with a scratchpad, a data mover and four commands. No program counter, no instructions fetched:
// a list of commands is worked through, and the grid and the mover each do one at a time. Only for the tests.
//   load  at, from   N rows of memory into the scratchpad, by the mover
//   mul   a, b       clear the sums, then sums += A x B: one column of A and one row of B each cycle, N cycles
//   store at         the sums to memory, by the mover
//   end
module grid #(parameter int N = 4, LATENCY = 20) (input logic clk, rst, output logic done);
  localparam logic [1:0] LOAD = 0, MUL = 1, STORE = 2, END = 3;
  logic [31:0] commands[1024];                                 // {op, a[14:0], b[14:0]}
  logic [31:0] mem[4096], pad[1024], sum[N*N];
  logic [9:0]  at, mover_at, grid_at;                          // which command is next, and which each unit has
  logic        mover_busy, grid_busy, mover_end, grid_end, mover_store;
  logic [15:0] wait_n, row, step;
  logic [14:0] mover_a, mover_b, grid_a, grid_b;
  wire [31:0]  c = commands[at];
  wire [1:0]   op = c[31:30];
  wire         running = !rst && !done;
  // a command waits for its unit, for the mover to have brought its numbers, and for the grid to have finished the sums it stores
  wire         w_mover = running && (op == LOAD || op == STORE) && mover_busy;
  wire         w_grid  = running && (op == MUL || op == STORE) && grid_busy;
  wire         w_data  = running && op == MUL && mover_busy;
  wire         w_end   = running && op == END && (mover_busy || grid_busy);
  wire         start   = running && !w_mover && !w_grid && !w_data && !w_end;
  assign mover_end = mover_busy && wait_n == 0 && row == 16'(N - 1);
  assign grid_end  = grid_busy && step == 16'(N - 1);
  always_ff @(posedge clk) if (rst) begin
    {at, mover_busy, grid_busy, done} <= '0;
  end else begin
    if (start) begin
      at <= at + 1;
      case (op)
        LOAD, STORE: begin mover_busy <= 1; mover_store <= op == STORE; mover_at <= at; {mover_a, mover_b} <= c[29:0]; wait_n <= 16'(LATENCY); row <= 0; end
        MUL: begin grid_busy <= 1; grid_at <= at; {grid_a, grid_b} <= c[29:0]; step <= 0; for (int i = 0; i < N * N; i++) sum[i] <= 0; end
        END: done <= 1;
      endcase
    end
    if (mover_busy) begin
      if (wait_n != 0) wait_n <= wait_n - 1;
      else begin
        for (int i = 0; i < N; i++) if (mover_store) mem[int'(mover_a) + int'(row) * N + i] <= sum[int'(row) * N + i];
                                    else pad[int'(mover_a) + int'(row) * N + i] <= mem[int'(mover_b) + int'(row) * N + i];
        row <= row + 1;
        if (mover_end) mover_busy <= 0;
      end
    end
    if (grid_busy) begin
      for (int i = 0; i < N; i++) for (int j = 0; j < N; j++)
        sum[i * N + j] <= sum[i * N + j] + pad[int'(grid_a) + i * N + int'(step)] * pad[int'(grid_b) + int'(step) * N + j];
      step <= step + 1;
      if (grid_end) grid_busy <= 0;
    end
  end
endmodule
