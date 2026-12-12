module typed_top (
    input logic clk,
    input logic reset_n,
    input word_pkg::word_t data_i,
    output word_pkg::word_t data_o
);
    pipeline_top pipeline (.*);
endmodule
