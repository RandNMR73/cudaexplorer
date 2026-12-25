// Two sides ask for one bus, and must take turns when both ask. Planted fault: `last` is never updated for side 1, so side 1 is served twice in a row.
module arbiter (
  input  logic       clk, rst_n,
  input  logic [1:0] ask,
  output logic [1:0] grant);
  logic last;                                      // who was served last
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      grant <= 0;
      last  <= 0;
    end else begin
      grant <= ask == 2'b11 ? (last ? 2'b01 : 2'b10) : ask;
      if (grant == 2'b01) last <= 0;
    end
endmodule
