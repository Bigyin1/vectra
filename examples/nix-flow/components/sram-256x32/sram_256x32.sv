module sram_256x32 (
    input  logic                    clk,
    input  logic                    write_enable,
    input  logic [7:0]              address,
    input  logic [31:0]             write_data,
    output logic [31:0]             read_data
);
  logic [31:0] data [0:255];

  always_ff @(posedge clk) begin
    if (write_enable)
      data[address] <= write_data;
    else
      read_data <= data[address];
  end
endmodule
