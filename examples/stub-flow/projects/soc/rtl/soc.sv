module soc;
  logic interrupt_pending;

  cpu u_cpu();
  util u_util();
  irq_router u_irq_router (
    .requests(2'b01),
    .enable(2'b11),
    .pending(interrupt_pending)
  );
endmodule
