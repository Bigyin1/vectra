package data_pkg;
    parameter int WIDTH = 16;
    typedef logic [WIDTH-1:0] word_t;
    function automatic int word_size();
        return WIDTH;
    endfunction
endpackage
