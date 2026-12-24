"""Small designs with a known answer, for the tests of Layout and Layout checks. Their folders are made in a temporary place."""
import json
from pathlib import Path

# With these cells the router has to add a patch to a piece of metal that would be too small, which Layout checks looks for
COUNTER = """module counter(input clk, rst, en, output reg [7:0] n);
  always @(posedge clk) if (rst) n <= 0; else if (en) n <= (n == 199) ? 0 : n + 1;
endmodule
"""

# Five blocks in three levels: the drawing's colours, the names with slashes, and lines in more than one file
CORE = """module core (
  input  logic        clk, rst, go,
  input  logic [7:0]  a, b,
  output logic [19:0] sum,
  output logic [7:0]  turns
);
  logic [15:0] left, right;
  mul u_left  (.clk, .a, .b, .y(left));
  mul u_right (.clk, .a(b), .b(a ^ 8'h5a), .y(right));
  add u_add (.clk, .rst, .go, .x(left), .z(right), .sum);
  always_ff @(posedge clk)
    if (rst) turns <= '0;
    else if (go) turns <= turns + 1'b1;
endmodule
"""
PARTS = """module mul (
  input  logic        clk,
  input  logic [7:0]  a, b,
  output logic [15:0] y
);
  always_ff @(posedge clk) y <= a * b;
endmodule

module add (
  input  logic        clk, rst, go,
  input  logic [15:0] x, z,
  output logic [19:0] sum
);
  always_ff @(posedge clk)
    if (rst) sum <= '0;
    else if (go) sum <= sum + 20'(x) + 20'(z);
endmodule
"""

# No clock, blocks made by a loop, ports that differ only in upper and lower case, a port that is another port, and an output that is always 0
RIPPLE = """module bitadd(input a, b, c, output s, o);
  assign {o, s} = a + b + c;
endmodule
module ripple #(parameter N = 6) (input [N-1:0] A, a, output [N-1:0] Sum, output Co, thru, zero, input Thru);
  wire [N:0] c; assign c[0] = 0; assign Co = c[N]; assign thru = Thru; assign zero = 0;
  genvar i;
  generate for (i = 0; i < N; i = i + 1) begin : g
    bitadd u(.a(A[i]), .b(a[i]), .c(c[i]), .s(Sum[i]), .o(c[i+1]));
  end endgenerate
endmodule
"""


def make(at, files, **facts) -> Path:
    at = Path(at)
    at.mkdir(parents=True)
    for name, text in files.items():
        (at / name).write_text(text)
    (at / "chip.json").write_text(json.dumps({"files": list(files), **facts}))
    return at


def counter(at, period=2.0):
    return make(at / "counter", {"counter.sv": COUNTER}, title="Counter", top="counter", clock="clk", reset="rst", period_ns=period)


def core(at, period=6.0):
    return make(at / "core", {"core.sv": CORE, "parts.sv": PARTS}, title="Two multipliers", top="core", clock="clk", reset="rst", period_ns=period)


def ripple(at):
    return make(at / "ripple", {"ripple.sv": RIPPLE}, title="Ripple", top="ripple")


def seven(at):
    """The counter at a clock for asap7."""
    return make(at / "seven", {"counter.sv": COUNTER}, title="Counter in asap7", top="counter", clock="clk", reset="rst", period_ns=0.3)


def grid(at, size=2):
    """The multiplier grid of Abacus, the repository's own small AI accelerator, smaller than there."""
    abacus = Path(__file__).resolve().parents[4] / "perf/backends/rtl/designs/abacus"
    return make(at / f"grid{size}", {f: (abacus / f).read_text() for f in ("types.sv", "grid.sv")}, title=f"Grid of {size} x {size}", top="grid", clock="clk", reset="rst", period_ns=8,
                parameters={"GRID": size})
