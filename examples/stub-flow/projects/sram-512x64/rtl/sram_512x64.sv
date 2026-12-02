module sram_512x64 (
    input  logic                    clk,
    input  logic                    write_enable,
    input  logic [8:0]              address,
    input  logic [63:0]             write_data,
    output logic [63:0]             read_data
);
  logic [63:0] data [0:511];

  always_ff @(posedge clk) begin
    if (write_enable)
      data[address] <= write_data;
    else
      read_data <= data[address];
  end
endmodule
