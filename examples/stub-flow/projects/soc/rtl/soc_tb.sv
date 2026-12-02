module soc_tb;
  soc dut();

  initial begin
    #1;
    if (dut.interrupt_pending !== 1'b1)
      $fatal(1, "Expected an enabled interrupt to be pending");
    $finish;
  end
endmodule
