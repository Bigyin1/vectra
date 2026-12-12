`ifdef SKIP
`include "width.svh"
`endif
`include "width.svh"
module leaf(input logic [`WIDTH-1:0] data_i, output logic [`WIDTH-1:0] data_o);
    assign data_o = data_i;
endmodule
