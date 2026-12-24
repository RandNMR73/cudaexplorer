// Vortex with what it needs around it to run one kernel: a memory, and the register writes that start it.
// Its own signals are read from inside it at the end of this file and given plain names; nothing in it is changed.
`include "VX_define.vh"

module vortex_run import VX_gpu_pkg::*; #(
    parameter MEM_LATENCY = 60,                             // cycles from a read leaving Vortex to its answer
    parameter WORDS = 1 << 19                               // 2 MiB: 1 MiB from address 0, and 1 MiB around the stacks at 0xDFF00000
) (
    input  wire clk,
    input  wire reset,
    output reg  done
);
    localparam P = VX_MEM_PORTS, LW = VX_MEM_DATA_WIDTH / 32;
    localparam LINE = $clog2(VX_MEM_DATA_WIDTH / 8);

    reg [31:0] mem [0:WORDS-1];                             // filled before the reset
    reg [31:0] launch [0:63];                               // [0] is how many register writes follow, as pairs of number and value
    reg        outside;                                     // a request missed both parts of the memory

    // ---- memory: one line a cycle at each port, answers in order after MEM_LATENCY cycles
    wire                           req_valid [P], req_rw [P], rsp_ready [P];
    wire [VX_MEM_BYTEEN_WIDTH-1:0] req_byteen [P];
    wire [VX_MEM_ADDR_WIDTH-1:0]   req_addr [P];
    wire [VX_MEM_DATA_WIDTH-1:0]   req_data [P];
    wire [VX_MEM_TAG_WIDTH-1:0]    req_tag [P];
    wire                           req_ready [P], rsp_valid [P];
    wire [VX_MEM_DATA_WIDTH-1:0]   rsp_data [P];
    wire [VX_MEM_TAG_WIDTH-1:0]    rsp_tag [P];
    wire [P-1:0] reads, writes, answers;                    // for the recording: a line moved at each port
    reg  [31:0]  now;
    wire [P-1:0] bad;

    for (genvar p = 0; p < P; ++p) begin : g_port
        localparam DEPTH = 256;
        reg [VX_MEM_DATA_WIDTH-1:0] q_data [0:DEPTH-1];
        reg [VX_MEM_TAG_WIDTH-1:0]  q_tag [0:DEPTH-1];
        reg [31:0]                  q_when [0:DEPTH-1];
        reg [8:0] head, tail;
        wire [31:0] addr = 32'(req_addr[p]) << LINE;        // the number of a line, whichever port asks
        wire        high = addr[31:20] == 12'hDFF;
        wire [$clog2(WORDS)-1:0] at = {high, addr[19:2]};
        assign bad[p]       = req_valid[p] && !high && addr[31:20] != 0;
        assign req_ready[p] = 9'(tail - head) != 9'(DEPTH);
        assign rsp_valid[p] = head != tail && now >= q_when[head[7:0]];
        assign rsp_data[p]  = q_data[head[7:0]];
        assign rsp_tag[p]   = q_tag[head[7:0]];
        assign reads[p]     = req_valid[p] && req_ready[p] && !req_rw[p];
        assign writes[p]    = req_valid[p] && req_ready[p] && req_rw[p];
        assign answers[p]   = rsp_valid[p] && rsp_ready[p];
        always @(posedge clk) begin
            if (reset) begin
                head <= '0;
                tail <= '0;
            end else begin
                if (reads[p]) begin
                    for (integer i = 0; i < LW; ++i) q_data[tail[7:0]][32*i +: 32] <= mem[at + i];
                    q_tag[tail[7:0]]  <= req_tag[p];
                    q_when[tail[7:0]] <= now + MEM_LATENCY;
                    tail <= tail + 1'b1;
                end
                if (writes[p]) begin
                    for (integer i = 0; i < LW; ++i)
                        for (integer b = 0; b < 4; ++b)
                            if (req_byteen[p][4*i + b]) mem[at + i][8*b +: 8] <= req_data[p][32*i + 8*b +: 8];
                end
                if (answers[p]) head <= head + 1'b1;
            end
        end
    end

    // ---- start: the register writes, one pulse, then wait until Vortex is idle; after that, its cache is written back
    reg [6:0] step;
    reg [1:0] state;                                        // 0 writing registers, 1 started, 2 running, 3 ended
    reg       start, flushed;
    wire      busy;
    wire      settled = now >= 32;                           // Vortex holds its own reset for some cycles more (VX_CFG_RESET_DELAY)
    wire      writing = state == 0 && settled && step < launch[0][6:0];
    wire      flush   = state == 3 && !flushed;
    always @(posedge clk) begin
        if (reset) begin
            {step, state, start, flushed, done, now, outside} <= '0;
        end else begin
            now   <= now + 1;
            start <= 0;
            if (|bad) outside <= 1;
            case (state)
            0: if (writing) step <= step + 1'b1;
               else if (settled) begin start <= 1; state <= 1; end
            1: if (busy && !start) state <= 2;
            2: if (!busy) begin state <= 3; done <= 1; end
            3: flushed <= 1;
            endcase
        end
    end

    wire        unused_rsp_valid, unused_cp_ready, unused_cp_valid;
    wire [VX_DCR_DATA_WIDTH-1:0] unused_rsp_data;
    Vortex gpu (
        .clk (clk), .reset (reset),
        .mem_req_valid (req_valid), .mem_req_rw (req_rw), .mem_req_byteen (req_byteen), .mem_req_addr (req_addr),
        .mem_req_data (req_data), .mem_req_tag (req_tag), .mem_req_ready (req_ready),
        .mem_rsp_valid (rsp_valid), .mem_rsp_data (rsp_data), .mem_rsp_tag (rsp_tag), .mem_rsp_ready (rsp_ready),
        .dcr_req_valid (writing || flush), .dcr_req_rw (1'b1),
        .dcr_req_addr (flush ? `VX_DCR_BASE_CACHE_FLUSH : VX_DCR_ADDR_WIDTH'(launch[{step[4:0], 1'b0} + 6'd1])),
        .dcr_req_data (flush ? 32'(FLUSH_ALL) : launch[{step[4:0], 1'b0} + 6'd2]),
        .dcr_rsp_valid (unused_rsp_valid), .dcr_rsp_data (unused_rsp_data),
        .cp_mem_req_valid (1'b0), .cp_mem_req_rw (1'b0), .cp_mem_req_noalloc (1'b0), .cp_mem_req_addr ('0), .cp_mem_req_data ('0),
        .cp_mem_req_byteen ('0), .cp_mem_req_tag ('0), .cp_mem_req_ready (unused_cp_ready),
        .cp_mem_rsp_valid (unused_cp_valid), .cp_mem_rsp_data (), .cp_mem_rsp_tag (), .cp_mem_rsp_ready (1'b1),
        .start (start), .busy (busy)
    );
    // acquire, release and all the way to memory, by name so that a change of the order of the bits does no harm
    localparam fence_op_t FLUSH_ALL = '{io: 1'b0, sys: 1'b1, rel: 1'b1, acq: 1'b1};

    // ---- what the recording needs, read out of the core
    `define CORE  gpu.g_clusters[0].cluster.g_sockets[0].socket.g_cores[0].core
    `define SLICE `CORE.g_compute_slices.g_slices[0].compute_slice
    `define SCHED `SLICE.frontend_slice.warp_sched
    `define DEC   `SLICE.frontend_slice.decode
    `define ISSUE `SLICE.backend_slice.issue_slice
    `define SB    `ISSUE.scoreboard
    `define TABLE `SB.g_scoreboard[w].inuse_table
    `define BANK(which, b) gpu.g_clusters[0].cluster.g_sockets[0].socket.which.g_cache_wrap[0].cache_wrap.g_cache.cache.g_banks[b].bank
    `define MISSED(which, b) (`BANK(which, b).do_read_stc && !`BANK(which, b).stC.lk.is_hit && !`BANK(which, b).pipe_stall)

    localparam NW = `VX_CFG_NUM_WARPS;
    typedef enum logic [3:0] {NONE, INT, MUL, DIV, LOAD, FLOAT, FDIV, SFU, BRANCH, STORE} kind_t;     // what an instruction is, for the reasons

    function automatic kind_t kind_of(input logic [EX_BITS-1:0] ex, input logic [INST_OP_BITS-1:0] op, input op_args_t args);
        case (ex)
        EX_BITS'(EX_ALU): return args.alu.xtype == ALU_TYPE_BITS'(ALU_TYPE_BRANCH) ? BRANCH : args.alu.xtype != ALU_TYPE_BITS'(ALU_TYPE_MULDIV) ? INT : op[2] ? DIV : MUL;
        EX_BITS'(EX_LSU): return op[3] ? STORE : LOAD;
        EX_BITS'(EX_FPU): return op == INST_OP_BITS'(INST_FPU_DIV) || op == INST_OP_BITS'(INST_FPU_SQRT) ? FDIV : FLOAT;
        default:          return SFU;
        endcase
    endfunction

    // the front end: at most one instruction a cycle
    wire                  f_fire = `SCHED.sched_fire;
    wire [UUID_WIDTH-1:0] f_tag  = `SCHED.sched_uuid;
    wire [31:0]           f_pc   = `SCHED.warp_pcs[`SCHED.cand_lid];
    wire [NW_WIDTH-1:0]   f_warp = NW_WIDTH'(`SCHED.cand_lid);
    wire                  d_fire = `DEC.fetch_fire;
    wire [UUID_WIDTH-1:0] d_tag  = `DEC.fetch_if.data.uuid;
    wire [NW_WIDTH-1:0]   d_warp = `DEC.fetch_if.data.wid;
    wire                  d_stop = `DEC.is_wstall;                              // this warp fetches nothing more until this instruction has run
    wire kind_t           d_kind = kind_of(`DEC.ex_type, `DEC.op_type, `DEC.op_args);
    wire [3:0]            d_op   = 4'(`DEC.op_type);

    // the issue port, and the instruction on its way from there
    wire                  i_fire  = `SB.issue_fire;
    wire                  i_ready = `SB.ready_out_w;
    wire                  o_valid = `SB.scoreboard_if.valid;
    wire [UUID_WIDTH-1:0] o_tag   = `SB.scoreboard_if.data.uuid;
    wire                  x_fire  = `ISSUE.operands_if.valid && `ISSUE.operands_if.ready;
    wire [UUID_WIDTH-1:0] x_tag   = `ISSUE.operands_if.data.uuid;
    wire [1:0]            x_unit  = 2'(`ISSUE.operands_if.data.ex_type);        // 0 ALU, 1 LSU, 2 SFU, 3 FPU
    wire                  c_fire  = `SLICE.backend_slice.commit_slice.commit_arb_if.valid && `SLICE.backend_slice.commit_slice.commit_arb_if.data.eop;
    wire [UUID_WIDTH-1:0] c_tag   = `SLICE.backend_slice.commit_slice.commit_arb_if.data.uuid;
    wire [3:0]            full    = 4'(`SB.fu_goingfull);
    kind_t                last [0:3];                                           // what each unit was given last
    always @(posedge clk) if (reset) last <= '{default: NONE}; else if (i_fire)
        last[2'(`SB.issue_ex)] <= kind_of(`SB.staging_ex_vec[`SB.arb_index], INST_OP_BITS'(issue_op[`SB.arb_index]), issue_args[`SB.arb_index]);
    wire [NW-1:0][INST_OP_BITS-1:0] issue_op;
    wire op_args_t [NW-1:0]         issue_args;

    // loads and fetches that missed their cache
    localparam DB = DCACHE_NUM_BANKS;
    wire [DB-1:0]                 miss;
    wire [DB-1:0][UUID_WIDTH-1:0] miss_tag;
    for (genvar b = 0; b < DB; ++b) begin : g_miss
        assign miss[b]     = `MISSED(dcache, b);
        assign miss_tag[b] = `BANK(dcache, b).req_uuid_stc;
        wire                  fire = miss[b];
        wire [UUID_WIDTH-1:0] tag  = miss_tag[b];
    end
    wire                  m_fetch = `MISSED(icache, 0);
    wire [UUID_WIDTH-1:0] m_fetch_tag = `BANK(icache, 0).req_uuid_stc;
    reg [15:0] out;                                                             // lines asked of the memory and not yet answered
    always @(posedge clk) if (reset) out <= '0; else out <= out + 16'($countones(reads)) - 16'($countones(answers));
    wire kernel_left = gpu.kmu_busy;                                            // blocks not yet handed to a warp
    wire [NW-1:0] running = `SCHED.active_warps;

    for (genvar w = 0; w < NW; ++w) begin : g_warp
        wire alive    = running[w];
        wire stalled  = `SCHED.stalled_warps[w];
        wire kept_out = `SCHED.ibuf_full[w];
        // the oldest instruction that has not started
        wire                  valid = `TABLE.stg_valid;
        wire                  start = `TABLE.staging_fire;
        wire                  ready = `TABLE.operands_ready_r;
        wire                  next  = `TABLE.ibf_valid;                         // one more is decoded behind it
        wire [UUID_WIDTH-1:0] tag   = `TABLE.stg_data.uuid;
        wire [31:0]           pc    = `TABLE.stg_data.PC;
        wire [`VX_CFG_NUM_THREADS-1:0] lanes = `TABLE.stg_data.tmask;
        wire kind_t           kind  = kind_of(`TABLE.stg_data.ex_type, `TABLE.stg_data.op_type, `TABLE.stg_data.op_args);
        assign issue_op[w]   = `TABLE.stg_data.op_type;
        assign issue_args[w] = `TABLE.stg_data.op_args;

        // Vortex keeps one ready bit, worked out a cycle ahead (operands_ready_n in VX_scoreboard_table). This works out, from the same inputs in the
        // same cycle, which of its terms was false: the register's writer, a special register, or a full unit.
        kind_t                 owner [0:NUM_REGS-1];
        reg [UUID_WIDTH-1:0]   owner_tag [0:NUM_REGS-1];
        always @(posedge clk) if (start && `TABLE.stg_data.wb) begin
            owner[`TABLE.stg_data.rd]     <= kind;
            owner_tag[`TABLE.stg_data.rd] <= tag;
        end
        wire       other = start ? `TABLE.fire_ibf : `TABLE.hold_ibf;           // the bit is for the instruction behind
        wire [3:0] busy  = other ? `TABLE.ibf_opd_busy : `TABLE.stg_opd_busy;
        wire       after_it = start && other && `TABLE.stg_rsv_rd && |`TABLE.ibf_reads_rd;
        wire [NUM_REGS_BITS-1:0] reg_at = busy[1] ? (other ? `TABLE.ibf_opds[1] : `TABLE.stg_opds[1]) : busy[2] ? (other ? `TABLE.ibf_opds[2] : `TABLE.stg_opds[2])
                                        : busy[3] ? (other ? `TABLE.ibf_opds[3] : `TABLE.stg_opds[3]) : (other ? `TABLE.ibf_opds[0] : `TABLE.stg_opds[0]);
        wire       all_busy = start ? `TABLE.fire_busy : `TABLE.hold_busy;
        reg                  waits_reg, waits_flag, waits_unit;
        kind_t               by_kind;
        reg [UUID_WIDTH-1:0] by;
        reg [1:0]            unit;
        always @(posedge clk) begin
            waits_reg  <= after_it || |busy;
            waits_flag <= all_busy && !after_it && !(|busy);
            waits_unit <= !all_busy && (other ? `TABLE.ibf_goingfull : `TABLE.stg_goingfull);
            by_kind    <= after_it ? kind : owner[reg_at];
            by         <= after_it ? tag : owner_tag[reg_at];
            unit       <= 2'(other ? `TABLE.ibf_data.ex_type : `TABLE.stg_data.ex_type);
        end
        // a tag is the warp and a count, so its low bits tell a warp's few open loads apart
        reg [31:0] missed;
        always @(posedge clk) begin
            if (reset) missed <= '0;
            else begin
                if (f_fire && f_warp == NW_WIDTH'(w)) missed[f_tag[4:0]] <= 1'b0;
                for (integer b = 0; b < DB; ++b) if (miss[b] && miss_tag[b][32 +: NW_BITS] == NW_BITS'(w)) missed[miss_tag[b][4:0]] <= 1'b1;
            end
        end
        wire by_missed = missed[by[4:0]];

        // why nothing is there to start: the instruction this warp must see run first, or a fetch
        kind_t    stop, refill;                                             // refill: this fetch is the first after such a stop, so the pipeline behind it is empty
        reg [3:0] stop_op;
        reg [UUID_WIDTH-1:0] stop_tag;
        reg       fetching, fetch_missed;
        always @(posedge clk) begin
            if (reset) {stop, refill, stop_op, stop_tag, fetching, fetch_missed} <= '0;
            else begin
                if (f_fire && f_warp == NW_WIDTH'(w)) begin
                    refill <= stop;
                    stop <= NONE;
                    fetching <= 1'b1;
                    fetch_missed <= 1'b0;
                end
                if (m_fetch && m_fetch_tag[32 +: NW_BITS] == NW_BITS'(w)) fetch_missed <= 1'b1;
                if (d_fire && d_warp == NW_WIDTH'(w)) begin
                    fetching <= 1'b0;
                    stop <= d_stop ? d_kind : NONE;
                    stop_op <= d_op;
                    stop_tag <= d_tag;
                end
            end
        end
        wire stopped = stalled && stop != NONE;
    end
endmodule
