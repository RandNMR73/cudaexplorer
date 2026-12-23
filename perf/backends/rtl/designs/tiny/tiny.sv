// The tiny accelerator: two cores that share one main memory, for testing perf/backends/rtl. Its memory is part of the design here, so
// the simulation needs nothing but a clock.
module tiny #(parameter int LANES = 8, MEM_ROWS = 8192, MEM_LATENCY = 40, CORES = 2) (input logic clk, rst, output logic done);
  localparam int ADDR_W = $clog2(MEM_ROWS);
  typedef logic [LANES-1:0][31:0] vec;
  logic [31:0] imem[1024];
  logic [31:0] mem[MEM_ROWS*LANES];                               // lane by lane, so a program's data is a plain list of words
  logic [31:0] use_cores[1];

  logic [CORES-1:0] running, at_barrier, m_valid, m_write, m_dma, m_ready, r_valid;
  logic [CORES-1:0][ADDR_W-1:0] m_addr;
  vec   m_data[CORES], r_data;
  logic [CORES-1:0][LANES-1:0] m_mask;
  logic started, r_dma, turn;
  logic [31:0] cycle;
  wire  start = !rst && !started;
  wire  barrier_go = (running & ~at_barrier) == 0;

  for (genvar c = 0; c < CORES; c++) begin : g_core
    logic [9:0] f_pc;
    core #(.LANES(LANES), .ADDR_W(ADDR_W)) core (
      .clk, .rst, .start(start && c < int'(use_cores[0])), .id(1'(c)), .running(running[c]), .f_pc, .f_word(imem[f_pc]),
      .at_barrier(at_barrier[c]), .barrier_go, .m_valid(m_valid[c]), .m_write(m_write[c]), .m_dma(m_dma[c]), .m_addr(m_addr[c]),
      .m_data(m_data[c]), .m_mask(m_mask[c]), .m_ready(m_ready[c]), .r_valid(r_valid[c]), .r_dma, .r_data);
  end

  // main memory takes one row a cycle, from the cores in turn, and answers MEM_LATENCY cycles later
  wire who = m_valid[turn] ? turn : !turn;
  wire take = |m_valid;
  assign m_ready = take ? CORES'(1) << who : '0;
  typedef struct packed { logic valid, who, dma; logic [ADDR_W-1:0] addr; } pipe_t;
  pipe_t line[MEM_LATENCY];
  wire pipe_t out = line[MEM_LATENCY-1];
  always_ff @(posedge clk) begin
    line[0] <= '{valid: take && !m_write[who] && !rst, who: who, dma: m_dma[who], addr: m_addr[who]};
    for (int i = 1; i < MEM_LATENCY; i++) line[i] <= line[i-1];
    r_valid <= out.valid && !rst ? CORES'(1) << out.who : '0;
    r_dma <= out.dma;
    for (int i = 0; i < LANES; i++) begin
      r_data[i] <= mem[{out.addr, 3'(i)}];
      if (take && m_write[who] && m_mask[who][i]) mem[{m_addr[who], 3'(i)}] <= m_data[who][i];
    end
    if (take) turn <= !who;
    started <= !rst;
    cycle <= rst ? 0 : cycle + 1;
    if (rst) begin turn <= 0; for (int i = 0; i < MEM_LATENCY; i++) line[i].valid <= 0; end
  end
  assign done = started && running == 0 && cycle > 2;
endmodule
