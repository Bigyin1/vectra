module sample_valid(input clk, reset_n, valid_i, output reg valid_o);
    always @(posedge clk or negedge reset_n) begin
        if (!reset_n) valid_o <= 1'b0;
        else valid_o <= valid_i;
    end
endmodule
