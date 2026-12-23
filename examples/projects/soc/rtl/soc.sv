module soc;
  logic interrupt_pending;

  cpu u_cpu();
  util u_util();
  irq_router u_irq_router (
    .requests(2'b01),
    .enable(2'b11),
    .pending(interrupt_pending)
  );
  sram_256x32 u_sram_a (
    .clk(1'b0),
    .write_enable(1'b0),
    .address('0),
    .write_data('0),
    .read_data()
  );
  sram_512x64 u_sram_b (
    .clk(1'b0),
    .write_enable(1'b0),
    .address('0),
    .write_data('0),
    .read_data()
  );
endmodule
