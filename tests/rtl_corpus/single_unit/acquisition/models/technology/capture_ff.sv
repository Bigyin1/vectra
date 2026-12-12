module capture_ff #(parameter int Width = 1) (
    input logic clk,
    input logic reset_n,
    input logic [Width-1:0] d,
    output logic [Width-1:0] q
);
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) q <= '0;
        else q <= d;
    end
endmodule
