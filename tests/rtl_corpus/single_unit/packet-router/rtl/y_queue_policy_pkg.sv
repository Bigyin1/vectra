package queue_policy_pkg;
    import packet_pkg::*;
    function automatic packet_t tag_packet(packet_t payload, packet_t mask);
        return payload ^ mask;
    endfunction
endpackage
