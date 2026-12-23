module cpu (input cpu_scan_pkg::scan_t scan_in, output logic scan_out);
  assign scan_out = scan_in[0];
endmodule
