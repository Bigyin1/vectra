module tb;
    Driver driver;
    initial begin
        driver = new();
        wait_cycle();
        $display("%d", Helpers::value());
    end
endmodule
