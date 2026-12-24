"""Small designs whose gates can be worked out by hand, each with one thing to find. None is anybody's design."""

REGISTER = """module register #(parameter W = 16)(input logic clk, input logic [W-1:0] d, output logic [W-1:0] q);
  always_ff @(posedge clk) q <= d;
endmodule
"""
INVERTERS = """module inverters(input logic [7:0] a, output logic [7:0] y);
  assign y = ~a;
endmodule
"""
ADDER = """module adder #(parameter W = 4)(input logic [W-1:0] a, b, output logic [W:0] y);
  assign y = a + b;
endmodule
"""
BLOCKS = """module add_one(input logic clk, input logic [3:0] d, output logic [3:0] q);
  always_ff @(posedge clk)
    q <= d + 1;
endmodule
module two(input logic clk, input logic [3:0] d, output logic [3:0] q);
  logic [3:0] between;
  add_one first(.clk, .d, .q(between));
  add_one second(.clk, .d(between), .q);
endmodule
"""
LATCH = """module latch(input logic open, input logic [3:0] d, output logic [3:0] q);
  always_comb
    if (open)
      q = d;
endmodule
"""
FOUGHT = """module fought(input logic clk, a, b, output logic y, output logic r);
  assign y = a & b;
  assign y = a | b;
  always_ff @(posedge clk) r <= y;
endmodule
"""
CIRCLE = """module circle(input logic a, b, output logic y);
  logic back;
  assign back = a & y;
  assign y = back | b;
endmodule
"""
UNUSED = """module unused(input logic clk, input logic [3:0] d, output logic q, z);
  logic [3:0] kept, idle, still;
  logic begun = 1;
  logic loose;
  always_ff @(posedge clk) begin
    kept <= d;
    idle <= d ^ 4'd5;
    still <= 4'd0;
    begun <= d[1];
  end
  assign q = kept[0] ^ still[1] ^ begun, z = loose & d[0];
endmodule
"""
MEMORY = """module memory #(parameter WORDS = 1024)(input logic clk, write, input logic [$clog2(WORDS)-1:0] at, from, input logic [31:0] d, output logic [31:0] q, output logic [31:0] now);
  logic [31:0] words[WORDS];
  always_ff @(posedge clk) begin
    if (write) words[at] <= d;
    q <= words[from];
  end
  assign now = words[at];
endmodule
"""
# On asap7 ABC takes the inverters behind x and y into the multiplier, and with them the only wires that have their names
MULTIPLY = """module multiply(input logic clk, input logic [3:0] a, b, output logic [7:0] slow);
  logic [3:0] x, y;
  always_ff @(posedge clk) begin
    x <= a;
    y <= b;
    slow <= x * y + x;
  end
endmodule
"""
# Three things a proof stumbles over: a pointer wider than the memory it points into, two names for one wire (go is the memory's write enable), and a register whose top bits are always 0
POINTED = """module pointed(input logic clk, rst, start, input logic [4:0] many, input logic [31:0] from, d, output logic [31:0] x, y, output logic busy);
  logic [31:0] words[128];
  logic [31:0] at;
  logic [15:0] count, k;
  logic go;
  assign go = busy && !at[9];
  assign x = words[at];
  assign y = words[k];
  always_ff @(posedge clk) begin
    if (go) words[at] <= d;
    if (rst) busy <= 0;
    else if (start) begin busy <= 1; at <= from; count <= 16'(many); k <= 0; end
    else if (busy) begin at <= at + 1; k <= k + 1; if (k == count - 1) busy <= 0; end
  end
endmodule
"""
# What Yosys's own reader doesn't know, so that Verilator reads it: a package named in the module's head, arrays as ports, patterns, and more
MIXED = """package kinds;
  typedef enum logic [1:0] {IDLE, ADD, SHIFT, COUNT} op_t;
  typedef struct packed {logic valid; op_t op; logic signed [7:0] x;} ask_t;
endpackage
module mixed import kinds::*; #(parameter int N = 4)(
  input  logic clk, rst_n, input logic valid, input logic [1:0] op, input logic signed [7:0] x,
  output logic signed [15:0] total, output logic [3:0] ones, output logic [N-1:0][7:0] last, output logic [2:0] first);
  ask_t ask;
  logic [7:0] kept[N];
  logic [1:0] at;
  assign ask = '{valid: valid, op: op_t'(op), x: x};
  function automatic logic [3:0] count(input logic [7:0] v);
    count = 0;
    for (int i = 0; i < 8; i++) if (v[i]) count = count + 4'd1;
  endfunction
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) total <= 0;
    else if (ask.valid)
      unique case (ask.op)
        ADD:     total <= total + 16'(ask.x);
        SHIFT:   total <= total >>> ask.x[2:0];
        COUNT:   total <= total - 16'(count(ask.x));
        default: total <= total;
      endcase
  always_ff @(posedge clk)
    if (!rst_n) begin
      at <= 0;
      for (int i = 0; i < N; i++) kept[i] <= '0;
    end else if (ask.valid) begin
      kept[at] <= ask.x;
      at <= at + 1;
    end
  always_comb for (int i = 0; i < N; i++) last[i] = kept[i];
  assign ones = 4'($countones(x));
  always_comb begin
    first = 3'd7;
    casez (x)
      8'b???????1: first = 0;
      8'b??????10: first = 1;
      8'b?????100: first = 2;
      default:     first = x < 0 ? 3'd6 : 3'd5;
    endcase
  end
endmodule
"""
MIXED_BENCH = """module tb;
  reg clk = 0, rst_n = 0; reg [31:0] r = 32'd2463534242; reg [31:0] n = 0;
  wire [15:0] total; wire [3:0] ones; wire [31:0] last; wire [2:0] first;
  mixed dut(.clk(clk), .rst_n(rst_n), .valid(r[0]), .op(r[2:1]), .x(r[17:10]), .total(total), .ones(ones), .last(last), .first(first));
  always #5 clk = ~clk;
  always @(negedge clk) begin
    if (n > 3) $display("%0d %h %h %h %h", n, total, ones, last, first);
    n = n + 1; rst_n = n > 2 && n != 500; r = r ^ (r << 13); r = r ^ (r >> 17); r = r ^ (r << 5);
    if (n == 3000) $finish;
  end
endmodule
"""
FIFO_BENCH = """module tb;
  reg clk = 0, rst = 1; reg [31:0] r = 32'd88172645; reg [31:0] n = 0;
  wire in_ready, out_valid; wire [7:0] out_data;
  fifo dut(.clk(clk), .rst(rst), .in_valid(r[0] | r[4]), .in_ready(in_ready), .in_data(r[17:10]), .out_valid(out_valid), .out_ready(r[1]), .out_data(out_data));
  always #5 clk = ~clk;
  always @(negedge clk) begin
    if (n > 3) $display("%0d %b %b %h", n, in_ready, out_valid, out_valid ? out_data : 8'd0);
    n = n + 1; rst = n < 3; r = r ^ (r << 13); r = r ^ (r >> 17); r = r ^ (r << 5);
    if (n == 3000) $finish;
  end
endmodule
"""
GRID_BENCH = """module tb;
  reg clk = 0, rst = 1; reg [31:0] r = 32'd88172645, s = 32'd123456789; reg [31:0] n = 0; reg [7:0] k = 0;
  wire moving; wire [31:0] ends; wire [127:0] out; wire [3:0] work;
  wire step = !rst && r[3:0] != 0;
  grid dut(.clk(clk), .rst(rst), .step(step), .first(k == 0), .last(k == 5), .take(1'b0), .rows(6'd2), .cols(6'd2), .a(r[25:10]), .b(s[25:10]), .out(out), .work(work), .moving(moving), .ends(ends));
  always #5 clk = ~clk;
  always @(negedge clk) begin
    if (n > 40) $display("%0d %b %b %h %h", n, work, moving, ends, out);
    if (step) k = k == 5 ? 0 : k + 1;
    n = n + 1; rst = n < 4; r = r ^ (r << 13); r = r ^ (r >> 17); r = r ^ (r << 5); s = s ^ (s << 13); s = s ^ (s >> 17); s = s ^ (s << 5);
    if (n == 2000) $finish;
  end
endmodule
"""
# The grid's ports are arrays. In the gates they are one row of wires, so the source gets the same ports here
GRID_FLAT = """module flat(input logic clk, rst, step, first, last, take, input logic [5:0] rows, cols, input logic [15:0] a, b,
  output logic [127:0] out, output logic [3:0] work, output logic moving, output logic [31:0] ends);
  logic signed [31:0] sums[2][2]; logic works[2][2];
  grid #(.GRID(2)) grid(.out(sums), .work(works), .*);
  assign out = {sums[1][1], sums[1][0], sums[0][1], sums[0][0]}, work = {works[1][1], works[1][0], works[0][1], works[0][0]};
endmodule
"""
