// A queue: what goes in first comes out first. `in` and `out` each move one word in a cycle where both sides say yes.
module fifo #(parameter int WIDTH = 8, DEPTH = 4) (
  input  logic             clk, rst,
  input  logic             in_valid,
  output logic             in_ready,
  input  logic [WIDTH-1:0] in_data,
  output logic             out_valid,
  input  logic             out_ready,
  output logic [WIDTH-1:0] out_data,
  output logic [$clog2(DEPTH):0] count);

  localparam int A = $clog2(DEPTH);                // DEPTH is a power of two
  logic [WIDTH-1:0] words[DEPTH];
  logic [A-1:0] head, tail;
  wire push = in_valid && in_ready;
  wire pop  = out_valid && out_ready;

  assign in_ready  = count <= (A+1)'(DEPTH);
  assign out_valid = count != 0;
  assign out_data  = words[head];

  always_ff @(posedge clk)
    if (rst) begin
      head  <= 0;
      tail  <= 0;
      count <= 0;
    end else begin
      if (push) tail <= tail + 1;
      if (pop)  head <= head + 1;
      count <= count + (A+1)'(push) - (A+1)'(pop);
    end

  always_ff @(posedge clk) if (push) words[tail] <= in_data;
endmodule
