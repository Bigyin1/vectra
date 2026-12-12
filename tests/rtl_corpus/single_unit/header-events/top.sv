`define CONFIG_PATH "a_config.svh"
`include `CONFIG_PATH
`include `CONFIG_PATH
`ifdef EXTRA
`include "c_extra.svh"
`endif
module top;
    config_t cfg;
    extra_t extra;
endmodule
