module demo_inverter (
    input  logic a,
    output logic y
);
  assign y = ~a;
endmodule
