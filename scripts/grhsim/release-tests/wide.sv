`ifndef TEST_WIDTH
`define TEST_WIDTH 19200
`endif

module WideTop (
    input logic clock,
    input logic load,
    input logic [`TEST_WIDTH-1:0] din,
    output logic [`TEST_WIDTH-1:0] dout,
    output logic high,
    output logic [7:0] low
);
    logic [`TEST_WIDTH-1:0] stored;
    always_ff @(posedge clock)
        stored <= load ? din : stored ^ din;
    assign dout = stored;
    assign high = stored[`TEST_WIDTH-1];
    assign low = stored[7:0];
endmodule
