module blinky(input logic clk, input logic reset, output logic led);
    always_ff @(posedge clk)
        if (reset) led <= 1'b0;
        else led <= ~led;
endmodule
