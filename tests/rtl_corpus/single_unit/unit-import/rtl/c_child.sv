`define SIZE 4
module child #(parameter int SIZE = 1);
    int value = word_size();
endmodule
