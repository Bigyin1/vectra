`define SIZE 4
module child #(parameter int SIZE = 1);
`ifdef CALL
    int value = word_size();
`elsif CONSTANT
    int value = WIDTH;
`elsif LOCAL
    import data_pkg::*;
    word_t value;
`elsif QUALIFIED
    data_pkg::word_t value;
`elsif SHADOW
    typedef int word_t;
    word_t value;
`else
    word_t value;
`endif
endmodule
