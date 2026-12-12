`include "width.svh"
module top(input logic [`WIDTH-1:0] data_i, output logic [`WIDTH-1:0] data_o);
    leaf u_leaf (.data_i, .data_o);
endmodule
