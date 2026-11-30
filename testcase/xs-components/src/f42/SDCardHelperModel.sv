module SDCardHelperModel (
    input wire clock,
    input wire io_setAddr,
    input wire [31:0] io_addr,
    input wire io_ren,
    output logic [31:0] io_data
);
    import "DPI-C" function void f42_sd_card_step(
        input bit read_enabled,
        input bit set_addr,
        input int unsigned addr,
        input int unsigned previous,
        output int unsigned data
    );

    always @(posedge clock) begin
        if (io_ren || io_setAddr)
            f42_sd_card_step(io_ren, io_setAddr, io_addr, io_data, io_data);
    end
endmodule
