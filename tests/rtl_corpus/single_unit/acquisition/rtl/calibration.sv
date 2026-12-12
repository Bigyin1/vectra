module calibration (
    input logic [`ACQ_BITS-1:0] sample_i,
    output logic [`ACQ_BITS-1:0] sample_o
);
    assign sample_o = sample_i ^ acq_configured_bits'('h15);
endmodule
