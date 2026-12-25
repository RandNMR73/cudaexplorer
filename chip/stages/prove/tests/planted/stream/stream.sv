// Offers the numbers 0, 1, 2 … one at a time, a while after `go`. The wrong one counts on while it waits.
module good (input logic clk, rst, go, ready, output logic valid, output logic [7:0] data);
  always_ff @(posedge clk)
    if (rst) begin
      valid <= 0;
      data <= 0;
    end else if (!valid) valid <= go;
    else if (ready) begin
      valid <= 0;
      data <= data + 1;
    end
endmodule

module changes (input logic clk, rst, go, ready, output logic valid, output logic [7:0] data);
  always_ff @(posedge clk)
    if (rst) begin
      valid <= 0;
      data <= 0;
    end else if (!valid) valid <= go;
    else begin
      if (ready) valid <= 0;
      data <= data + 1;
    end
endmodule

module gives_up (input logic clk, rst, go, ready, output logic valid, output logic [7:0] data);
  always_ff @(posedge clk)
    if (rst) begin
      valid <= 0;
      data <= 0;
    end else begin
      valid <= go;
      if (valid && ready) data <= data + 1;
    end
endmodule
