module soc(input logic clk);
  util helper();
  sram_256x32 small(.clk(clk), .write_enable(1'b0), .address('0), .write_data('0), .read_data());
  sram_512x64 large(.clk(clk), .write_enable(1'b0), .address('0), .write_data('0), .read_data());
endmodule
