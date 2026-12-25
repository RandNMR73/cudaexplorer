`timescale 1ns/1ps
// 500 words in at random moments and out at others, compared with a queue that can't be wrong.
module fifo_tb #(parameter int DEPTH = 8);
  logic clk = 0, rst = 1, in_valid = 0, in_ready, out_valid, out_ready = 0;
  logic [7:0] in_data = 0, out_data;
  logic [$clog2(DEPTH):0] count;
  fifo #(.DEPTH(DEPTH)) dut (.*);
  always #5 clk = ~clk;

  logic [7:0] want[$];
  int sent = 0, got = 0;

  always @(posedge clk) if (!rst) begin
    assert (int'(count) == want.size()) else $error("count is %0d with %0d words inside", count, want.size());
    if (out_valid && out_ready) begin
      assert (out_data == want[0]) else $error("word %0d came out as %0h, not %0h", got, out_data, want[0]);
      void'(want.pop_front());
      got++;
    end
    if (in_valid && in_ready) begin
      want.push_back(in_data);
      sent++;
    end
  end

  initial begin
    repeat (3) @(negedge clk);
    rst = 0;
    while (got < 500) begin                        // first mostly in, so that it fills, then mostly out
      in_valid  = sent < 500 && $urandom_range(3) < (sent < 250 ? 3 : 1);
      out_ready = $urandom_range(3) < (sent < 250 ? 1 : 3);
      in_data   = 8'($urandom);
      @(negedge clk);
    end
    $display("%0d words went through", got);
    $finish;
  end
endmodule
