module soc_tb;
  logic interrupt_disabled;

  soc dut();
  demo_inverter u_inverter (.a(dut.interrupt_pending), .y(interrupt_disabled));

  initial begin
    #1;
    if (dut.interrupt_pending !== 1'b1)
      $fatal(1, "Expected an enabled interrupt to be pending");
    if (interrupt_disabled !== 1'b0)
      $fatal(1, "Expected the technology model to invert the interrupt");
    $finish;
  end
endmodule
