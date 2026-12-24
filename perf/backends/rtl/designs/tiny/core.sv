// One core of the tiny accelerator: an in-order sequencer that starts at most one instruction a cycle, and behind it an adder pipe,
// a multiplier pipe, one divider that is not pipelined, a load/store unit, and a DMA engine that copies while the rest runs.
// Every reason an instruction can wait is a named wire (w_*), so a trace of this design has a known truth.
module core #(parameter int LANES = 8, DIV_CYCLES = 16, SPM_ROWS = 1024, PC_W = 10, ADDR_W = 13) (
  input  logic clk, rst, start,
  input  logic id,
  output logic running,
  output logic [PC_W-1:0] f_pc,
  input  logic [31:0] f_word,
  output logic at_barrier,
  input  logic barrier_go,
  // the port to main memory: one row a request. Answers come back in order and are always taken
  output logic m_valid, m_write, m_dma,
  output logic [ADDR_W-1:0] m_addr,
  output logic [LANES-1:0][31:0] m_data,
  output logic [LANES-1:0] m_mask,
  input  logic m_ready,
  input  logic r_valid, r_dma,
  input  logic [LANES-1:0][31:0] r_data
);
  `include "isa.svh"
  typedef logic [LANES-1:0][31:0] vec;
  typedef enum logic [2:0] {ALU, MUL, DIV, SPM, MEM} unit_t;      // who will write a register that is being waited for
  localparam int BANK_W = $clog2(SPM_ROWS) - 2;                   // 4 banks, one after the other
  localparam int LQ = 4, MQ = 4;                                  // loads and stores queued, and loads out in main memory

  vec          v[16];
  logic [31:0] x[16];
  logic [LANES-1:0] mask;

  // --- fetch: two stages, and hardware loops that cost nothing to go round ---
  logic [PC_W-1:0] pc, f1_pc, id_pc;
  logic [31:0] f1_word, id_word;
  logic        f1_valid, id_valid;
  logic [31:0] tag, f1_tag, id_tag;                               // a number for each instruction fetched
  logic [1:0]  depth;                                             // hardware loops now open, at most 2
  logic [PC_W-1:0] l_from[2], l_to[2];
  logic [31:0] l_left[2];
  logic        issue, redirect, after_jump, id_free, fetch;
  logic [PC_W-1:0] target;
  assign f_pc    = pc;
  assign id_free = !id_valid || issue;
  assign fetch   = running && !redirect && (!f1_valid || id_free);
  wire   top     = depth[1];                                      // the inner loop's place when two are open
  wire   at_end  = depth != 0 && pc == l_to[top];

  // --- decode ---
  wire [5:0]  op  = id_word[31:26];
  wire [3:0]  d   = id_word[25:22], a = id_word[21:18], b = id_word[17:14];
  wire        m   = id_word[13];
  wire [31:0] imm = 32'(signed'(id_word[12:0]));
  wire is_alu  = op >= VADD && op <= VMASK;
  wire is_mul  = op >= VMUL && op <= VRED;
  wire is_div  = op == VDIV;
  wire is_ls   = op >= VLD && op <= VSTMP;
  wire is_main = op >= VLDM && op <= VSTMP;
  wire is_store = op == VST || op == VSTP || op == VSTM || op == VSTMP;
  wire is_dma  = op == DMAIN || op == DMAOUT;
  wire is_vec  = is_alu || is_mul || is_div || is_ls;
  wire uses_va = is_alu && op != VMOV || is_mul || is_div;
  wire uses_vb = is_alu && !(op inside {VSHR, VMOV, VMASK}) || op == VMUL || op == VMAC || is_div;
  wire uses_vd = op == VMAC || is_store;
  wire writes_v = is_alu && op != VMASK || op == VMUL || op == VMAC || is_div || is_ls && !is_store;
  wire uses_xa = op inside {ADDI, ADD, BNE, LOOP, VMOV} || is_ls || is_dma;
  wire uses_xb = op inside {ADD, BNE} || op == DMAIN || op == DMAOUT;
  wire uses_xd = is_dma;
  wire writes_x = op inside {LI, ADDI, ADD, CORE, VRED};

  // --- registers in use: who will write each. Place 16 is the mask ---
  logic [31:0] vbusy;
  unit_t       vby[32];
  logic [31:0] vtag[32], xtag[16];                                // and which instruction
  logic [15:0] xbusy;                                             // only a reduction writes one late
  wire need_mask = m || op == VSEL || op == VMASK;
  wire bv_a = uses_va && vbusy[5'(a)], bv_b = uses_vb && vbusy[5'(b)], bv_d = (uses_vd || writes_v) && vbusy[5'(d)], bv_m = need_mask && vbusy[16];
  wire bx = uses_xa && xbusy[a] || uses_xb && xbusy[b] || (uses_xd || writes_x) && xbusy[d];
  wire unit_t src_unit = bv_a ? vby[5'(a)] : bv_b ? vby[5'(b)] : bv_d ? vby[5'(d)] : bv_m ? vby[16] : MUL;
  wire [31:0] src_tag = bv_a ? vtag[5'(a)] : bv_b ? vtag[5'(b)] : bv_d ? vtag[5'(d)] : bv_m ? vtag[16] : uses_xa && xbusy[a] ? xtag[a] : uses_xb && xbusy[b] ? xtag[b] : xtag[d];
  wire src_busy = id_valid && (bv_a || bv_b || bv_d || bv_m || bx);

  // --- the units' state that issue looks at ---
  logic div_busy, lq_full, lq_any, dma_busy, quiet;
  logic ls_conflict, ls_mem_wait;

  // --- why the instruction in decode is not starting: at most one of these is up ---
  wire w_empty     = running && !id_valid;                        // nothing decoded
  wire w_dep       = src_busy && src_unit inside {ALU, MUL} || src_busy && src_unit == SPM && !ls_conflict && !ls_mem_wait;
  wire w_dep_div   = src_busy && src_unit == DIV;
  wire w_dep_bank  = src_busy && src_unit == SPM && ls_conflict;
  wire w_dep_mem   = src_busy && (src_unit == MEM || src_unit == SPM && ls_mem_wait);
  wire ok          = id_valid && !src_busy;
  wire w_div       = ok && is_div && div_busy;                    // the one divider is taken
  wire w_lq_bank   = ok && is_ls && lq_full && ls_conflict;       // the queue is full behind a bank conflict
  wire w_lq        = ok && is_ls && lq_full && !ls_conflict;      // the queue is full behind main memory
  wire w_dma       = ok && is_dma && dma_busy;                    // one copy at a time
  wire w_dma_order = ok && is_dma && !dma_busy && lq_any;         // a copy starts after the earlier loads and stores
  wire w_dma_wait  = ok && op == DMAWAIT && dma_busy;
  wire w_drain     = ok && (op == BARRIER || op == HALT) && !quiet;
  wire w_barrier   = ok && op == BARRIER && quiet && !barrier_go;
  assign at_barrier = ok && op == BARRIER && quiet;
  assign issue = ok && !(w_div || w_lq_bank || w_lq || w_dma || w_dma_order || w_dma_wait || w_drain || w_barrier);

  // what a started instruction is worth to a reader of the trace
  wire i_vector  = issue && (is_vec || is_dma);
  wire i_control = issue && !(is_vec || is_dma);
  wire [LANES-1:0] lanes = m ? mask : '1;
  wire [3:0] i_lanes = issue ? 4'($countones(lanes)) : '0;

  wire taken = op == BNE && x[a] != x[b];
  assign redirect = issue && (taken || op == LOOP);
  assign target   = op == LOOP ? (x[a] == 0 ? PC_W'(imm + 1) : id_pc + 1'b1) : PC_W'(imm);

  always_ff @(posedge clk) begin
    if (rst) begin
      running <= 0; f1_valid <= 0; id_valid <= 0; depth <= 0; tag <= 1; pc <= 0; after_jump <= 0;
    end else begin
      if (start) begin running <= 1; pc <= 0; end
      if (id_free) begin id_valid <= f1_valid && !redirect; id_pc <= f1_pc; id_word <= f1_word; id_tag <= f1_tag; end
      if (fetch) begin
        f1_valid <= 1; f1_pc <= pc; f1_word <= f_word; f1_tag <= tag; tag <= tag + 1;
        pc <= pc + 1'b1;
        if (at_end) begin
          if (l_left[top] != 1) pc <= l_from[top]; else depth <= depth - 1'b1;
          l_left[top] <= l_left[top] - 1;
        end
      end else if (id_free) f1_valid <= 0;
      if (redirect) begin f1_valid <= 0; pc <= target; after_jump <= 1; end
      else if (id_valid) after_jump <= 0;
      if (issue && op == LOOP && x[a] != 0) begin
        l_from[depth[0]] <= id_pc + 1'b1; l_to[depth[0]] <= PC_W'(imm); l_left[depth[0]] <= x[a]; depth <= depth + 1'b1;
      end
      if (issue && op == HALT) begin running <= 0; f1_valid <= 0; id_valid <= 0; end
    end
  end

  // --- adder pipe (a result can be used 2 cycles later) and multiplier pipe (4 cycles) ---
  typedef struct packed { logic valid, to_x, to_mask; logic [3:0] d; logic [LANES-1:0] we; logic [31:0] tag; vec y; } res_t;
  vec va, vb, vd, alu_y, mul_y, div_y;
  assign va = v[a]; assign vb = v[b]; assign vd = v[d];
  logic [31:0] sum;
  // on its own, because one unsigned arm of a ?: would make the whole division unsigned
  function automatic logic signed [31:0] divide(input logic signed [31:0] p, q);
    return q == 0 ? -32'sd1 : q == -32'sd1 ? -p : p / q;
  endfunction
  always_comb begin
    sum = 0;
    for (int i = 0; i < LANES; i++) begin
      sum += lanes[i] ? va[i] : 0;
      unique case (op)
        VSUB: alu_y[i] = va[i] - vb[i];
        VAND: alu_y[i] = va[i] & vb[i];
        VXOR: alu_y[i] = va[i] ^ vb[i];
        VMAX: alu_y[i] = $signed(va[i]) > $signed(vb[i]) ? va[i] : vb[i];
        VMIN: alu_y[i] = $signed(va[i]) < $signed(vb[i]) ? va[i] : vb[i];
        VSHR: alu_y[i] = $signed(va[i]) >>> imm[4:0];
        VLT:  alu_y[i] = {31'b0, $signed(va[i]) < $signed(vb[i])};
        VSEL: alu_y[i] = mask[i] ? va[i] : vb[i];
        VMOV: alu_y[i] = x[a] + imm;
        VMASK: alu_y[i] = {31'b0, va[i] != 0};
        default: alu_y[i] = va[i] + vb[i];
      endcase
      mul_y[i] = va[i] * vb[i] + (op == VMAC ? vd[i] : 0);
      div_y[i] = divide(va[i], vb[i]);
    end
    if (op == VRED) mul_y[0] = sum;
  end
  res_t alu_p, mul_p[3], div_p;
  logic [$clog2(DIV_CYCLES)-1:0] div_left;
  assign div_busy = div_p.valid;
  wire div_done = div_p.valid && div_left == 0;
  wire res_t now = '{valid: 1'b1, to_x: op == VRED, to_mask: op == VMASK, d: d, we: lanes, tag: id_tag, y: is_alu ? alu_y : is_mul ? mul_y : div_y};
  always_ff @(posedge clk) begin
    alu_p <= now; alu_p.valid <= issue && is_alu && !rst;
    mul_p[0] <= now; mul_p[0].valid <= issue && is_mul && !rst;
    mul_p[1] <= mul_p[0]; mul_p[2] <= mul_p[1];
    if (issue && is_div) begin div_p <= now; div_left <= '1; end
    else if (div_done) div_p.valid <= 0;
    else div_left <= div_left - 1'b1;
    if (rst) begin div_p.valid <= 0; mul_p[1].valid <= 0; mul_p[2].valid <= 0; end
  end

  // --- loads and stores: a queue, served in order ---
  typedef struct packed { logic store, main; logic [3:0] d; logic [LANES-1:0] we; logic [ADDR_W-1:0] addr; logic [31:0] tag; vec data; } ls_t;
  ls_t lq[LQ], h;
  logic [1:0] lq_r, lq_w;
  logic [2:0] lq_n;
  assign h = lq[lq_r];
  assign lq_full = lq_n == 3'(LQ);
  assign lq_any = lq_n != 0;
  // loads out in main memory, oldest first
  typedef struct packed { logic [3:0] d; logic [LANES-1:0] we; logic [31:0] tag; } mq_t;
  mq_t mq[MQ];
  logic [1:0] mq_r, mq_w;
  logic [2:0] mq_n;
  wire ls_answer = r_valid && !r_dma;

  // --- the DMA engine: one copy of `left` rows at a time ---
  logic dma_out, dma_have;
  logic [ADDR_W-1:0] dma_m;                                       // next row of main memory
  logic [$clog2(SPM_ROWS)-1:0] dma_s;                             // next row of the scratchpad
  logic [ADDR_W-1:0] dma_ask, dma_left;                           // requests and rows still to go
  vec  dma_row;
  logic [31:0] dma_tag;
  assign dma_busy = dma_left != 0;
  wire dma_answer = r_valid && r_dma;
  wire dma_req    = dma_busy && (dma_out ? dma_have : dma_ask != 0);
  wire dma_sent   = dma_req && m_ready && m_dma;
  wire dma_reads  = dma_busy && dma_out && dma_ask != 0 && (!dma_have || dma_sent);

  // --- the scratchpad: 4 banks, each with one port. The DMA engine goes first ---
  vec spm[SPM_ROWS];
  wire dma_port = dma_answer || dma_reads;
  wire [1:0] dma_bank = dma_s[BANK_W +: 2], ls_bank = h.addr[BANK_W +: 2];
  assign ls_conflict = lq_any && !h.main && dma_port && dma_bank == ls_bank;
  wire ls_spm  = lq_any && !h.main && !ls_conflict;
  wire ls_ask  = lq_any && h.main && (h.store || mq_n != 3'(MQ));
  assign ls_mem_wait = lq_any && h.main;
  wire ls_sent = ls_ask && m_ready && !m_dma;
  wire ls_pop  = ls_spm || ls_sent;
  res_t spm_p;                                                    // a scratchpad read, one cycle behind

  assign m_dma   = !ls_ask;                                       // loads and stores go before the DMA engine
  assign m_valid = ls_ask || dma_req;
  assign m_write = m_dma ? dma_out : h.store;
  assign m_addr  = m_dma ? dma_m : h.addr;
  assign m_data  = m_dma ? dma_row : h.data;
  assign m_mask  = m_dma ? '1 : h.we;
  assign quiet = !lq_any && mq_n == 0 && !dma_busy && !alu_p.valid && !mul_p[0].valid && !mul_p[1].valid && !mul_p[2].valid && !div_busy && !spm_p.valid;
  wire push = issue && is_ls;

  always_ff @(posedge clk) begin
    if (push) begin
      lq[lq_w] <= '{store: is_store, main: is_main, d: d, we: lanes, addr: ADDR_W'(x[a] + (op[0] ? 0 : imm)), tag: id_tag, data: vd};
      lq_w <= lq_w + 1'b1;
    end
    if (ls_pop) lq_r <= lq_r + 1'b1;
    lq_n <= lq_n + 3'(push) - 3'(ls_pop);
    if (ls_sent && !h.store) begin mq[mq_w] <= '{d: h.d, we: h.we, tag: h.tag}; mq_w <= mq_w + 1'b1; end
    if (ls_answer) mq_r <= mq_r + 1'b1;
    mq_n <= mq_n + 3'(ls_sent && !h.store) - 3'(ls_answer);
    spm_p.valid <= ls_spm && !h.store;
    spm_p.d <= h.d; spm_p.we <= h.we; spm_p.tag <= h.tag; spm_p.y <= spm[h.addr[$clog2(SPM_ROWS)-1:0]];
    if (ls_spm && h.store) for (int i = 0; i < LANES; i++) if (h.we[i]) spm[h.addr[$clog2(SPM_ROWS)-1:0]][i] <= h.data[i];

    if (issue && is_dma && x[b] != 0) begin
      dma_out <= op == DMAOUT; dma_s <= $clog2(SPM_ROWS)'(op == DMAIN ? x[d] : x[a]); dma_m <= ADDR_W'(op == DMAIN ? x[a] : x[d]);
      dma_ask <= ADDR_W'(x[b]); dma_left <= ADDR_W'(x[b]); dma_have <= 0; dma_tag <= id_tag;
    end else begin
      if (dma_sent) begin dma_m <= dma_m + 1'b1; dma_have <= 0; end
      if (dma_sent && !dma_out || dma_reads) dma_ask <= dma_ask - 1'b1;
      if (dma_answer) spm[dma_s] <= r_data;
      if (dma_reads) begin dma_row <= spm[dma_s]; dma_have <= 1; end
      if (dma_port) dma_s <= dma_s + 1'b1;
      if (dma_answer || dma_sent && dma_out) dma_left <= dma_left - 1'b1;
    end
    if (rst) begin lq_r <= 0; lq_w <= 0; lq_n <= 0; mq_r <= 0; mq_w <= 0; mq_n <= 0; spm_p.valid <= 0; dma_left <= 0; dma_ask <= 0; dma_have <= 0; end
  end

  // --- plain names for what a trace wants to follow: who is where, by tag ---
  wire t_alu = alu_p.valid, t_mul = mul_p[2].valid, t_spm = spm_p.valid, t_store = ls_pop && h.store;
  wire [31:0] t_alu_tag = alu_p.tag, t_mul_tag = mul_p[2].tag, t_div_tag = div_p.tag, t_spm_tag = spm_p.tag, t_head_tag = h.tag, t_mem_tag = mq[mq_r].tag;
  wire t_dma_end = dma_left == 1 && (dma_answer || dma_sent && dma_out);
  wire t_mul_any = mul_p[0].valid || mul_p[1].valid || mul_p[2].valid;

  // --- writing registers: every unit has its own port ---
  always_ff @(posedge clk) begin
    for (int i = 0; i < LANES; i++) begin
      if (alu_p.valid && !alu_p.to_mask && alu_p.we[i]) v[alu_p.d][i] <= alu_p.y[i];
      if (mul_p[2].valid && !mul_p[2].to_x && mul_p[2].we[i]) v[mul_p[2].d][i] <= mul_p[2].y[i];
      if (div_done && div_p.we[i]) v[div_p.d][i] <= div_p.y[i];
      if (spm_p.valid && spm_p.we[i]) v[spm_p.d][i] <= spm_p.y[i];
      if (ls_answer && mq[mq_r].we[i]) v[mq[mq_r].d][i] <= r_data[i];
      if (alu_p.valid && alu_p.to_mask && alu_p.we[i]) mask[i] <= alu_p.y[i][0];
    end
    if (alu_p.valid) vbusy[alu_p.to_mask ? 5'd16 : 5'(alu_p.d)] <= 0;
    if (mul_p[2].valid) begin
      if (mul_p[2].to_x) begin x[mul_p[2].d] <= mul_p[2].y[0]; xbusy[mul_p[2].d] <= 0; end
      else vbusy[5'(mul_p[2].d)] <= 0;
    end
    if (div_done) vbusy[5'(div_p.d)] <= 0;
    if (spm_p.valid) vbusy[5'(spm_p.d)] <= 0;
    if (ls_answer) vbusy[5'(mq[mq_r].d)] <= 0;
    if (issue) begin
      if (writes_v) begin vbusy[5'(d)] <= 1; vby[5'(d)] <= is_alu ? ALU : is_mul ? MUL : is_div ? DIV : is_main ? MEM : SPM; vtag[5'(d)] <= id_tag; end
      if (op == VMASK) begin vbusy[16] <= 1; vby[16] <= ALU; vtag[16] <= id_tag; end
      if (op == VRED) begin xbusy[d] <= 1; xtag[d] <= id_tag; end
      if (op == LI) x[d] <= imm;
      if (op == ADDI) x[d] <= x[a] + imm;
      if (op == ADD) x[d] <= x[a] + x[b];
      if (op == CORE) x[d] <= 32'(id);
      if (op inside {VLDP, VSTP, VLDMP, VSTMP}) x[a] <= x[a] + imm;
    end
    x[0] <= 0;
    if (rst) begin
      vbusy <= 0; xbusy <= 0; mask <= '1;
      for (int i = 0; i < 16; i++) begin x[i] <= 0; v[i] <= '0; end
    end
  end
endmodule
