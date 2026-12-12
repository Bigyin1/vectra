module top;
`ifdef ENABLE
    types_pkg::word_t unused;
`endif
    class types_pkg;
        typedef int id_t;
    endclass
    types_pkg::id_t id;
endmodule
