`timescale 1ns/1ps
module test_arbiter;
  logic clk = 0, rst_n = 0;
  logic [1:0] ask = 0, grant, was = 0;
  arbiter dut (.*);
  always #5 clk = ~clk;

  initial begin
    repeat (2) @(negedge clk);
    rst_n = 1;
    ask = 2'b01;                                   // alone: served at once
    @(negedge clk);
    assert (grant == 2'b01) else $error("side 0 asked alone and got %b", grant);
    ask = 2'b11;                                   // both: turns
    @(negedge clk);
    repeat (4) begin
      was = grant;
      @(negedge clk);
      assert (grant == ~was) else $error("%b was served again while both asked", grant);
    end
    $display("done");
    $finish;
  end
endmodule
