  import "DPI-C" function void xs_ssit_valid_step(
    input longint unsigned model, input longint unsigned reads03,
    input longint unsigned reads47, input int unsigned writes,
    output longint unsigned next_model, output shortint unsigned response);

  longint unsigned model = 0, next_model;
  shortint unsigned response, published = 0;
  bit [1:0] pending_enable;
  wire [63:0] reads03 = {5'b0, io_ren_3, io_raddr_3, 5'b0, io_ren_2, io_raddr_2,
                         5'b0, io_ren_1, io_raddr_1, 5'b0, io_ren_0, io_raddr_0};
  wire [63:0] reads47 = {5'b0, io_ren_7, io_raddr_7, 5'b0, io_ren_6, io_raddr_6,
                         5'b0, io_ren_5, io_raddr_5, 5'b0, io_ren_4, io_raddr_4};
  wire [31:0] writes = {3'b0, pending_enable[1], io_wen_1, io_wdata_1, io_waddr_1,
                        3'b0, pending_enable[0], io_wen_0, io_wdata_0, io_waddr_0};

  always @(posedge clock or posedge reset) begin
    if (reset) pending_enable <= 2'b0;
    else pending_enable <= {io_wen_1, io_wen_0};
  end
  always @(posedge clock) begin
    xs_ssit_valid_step(model, reads03, reads47, writes, next_model, response);
    model <= next_model;
    published <= response;
  end
  // An asynchronous reset can withdraw a bypass between two clock edges.
  assign {io_rdata_7, io_rdata_6, io_rdata_5, io_rdata_4,
          io_rdata_3, io_rdata_2, io_rdata_1, io_rdata_0} =
    (|pending_enable) ? published[15:8] : published[7:0];
endmodule
