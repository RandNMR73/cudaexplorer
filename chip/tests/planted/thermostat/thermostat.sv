// Planted fault: line 13 writes to `heta`, which doesn't exist.
module thermostat (
  input  logic       clk, rst,
  input  logic [7:0] degrees, wanted,
  output logic       heat);

  wire cold = degrees + 8'd2 < wanted;
  wire warm = degrees > wanted;

  always_ff @(posedge clk)
    if (rst)       heat <= 0;
    else if (cold) heat <= 1;
    else if (warm) heta <= 0;
endmodule
