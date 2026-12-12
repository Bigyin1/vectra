module top(input logic d, output logic q);
    logic [`WIDTH-1:0] delayed;
    buffer_cell u_buffer (.d, .q(delayed[0]));
    delay_model u_model (.d(delayed[0]), .q);
endmodule
