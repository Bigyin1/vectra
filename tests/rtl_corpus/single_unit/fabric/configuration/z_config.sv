package fabric_config;
    localparam int DATA_WIDTH = `FABRIC_WIDTH;
`ifdef FAST_MODEL
    localparam bit FAST_ENABLED = 1;
`else
    localparam bit FAST_ENABLED = 0;
`endif
endpackage
