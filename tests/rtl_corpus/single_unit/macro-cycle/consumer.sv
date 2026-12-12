`include "calls.svh"
module top;
`ifdef MISSING
    logic [`WRAP_WIDTH-1:0] payload;
`else
    `FIELD(
        data_pkg
    ) payload;
`endif
endmodule
