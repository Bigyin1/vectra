module irq_router (
  input  logic [1:0] requests,
  input  logic [1:0] enable,
  output logic       pending
);
  assign pending = |(requests & enable);
endmodule
