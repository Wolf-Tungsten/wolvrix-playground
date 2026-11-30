module SimJtagModel #(
    parameter int TICK_DELAY = 50
) (
    input wire clock,
    input wire reset,
    input wire enable,
    input wire init_done,
    output logic jtag_TCK,
    output logic jtag_TMS,
    output logic jtag_TDI,
    output logic jtag_TRSTn,
    input wire jtag_TDO_data,
    input wire jtag_TDO_driven,
    output logic [31:0] exit
);
    import "DPI-C" function void f42_sim_jtag(
        input int tick_delay,
        input bit reset,
        output bit trst_n,
        output bit tms,
        output bit tdi,
        input bit tdo_data,
        input bit tdo_driven,
        input bit enable,
        input bit init_done,
        output int unsigned exit_code
    );

    assign jtag_TCK = 1'b0;
    always @(posedge clock)
        f42_sim_jtag(TICK_DELAY, reset, jtag_TRSTn, jtag_TMS, jtag_TDI,
                     jtag_TDO_data, jtag_TDO_driven, enable, init_done, exit);
endmodule
