  import "DPI-C" function void xs_diff_rat_step(
    input longint unsigned model,
    input longint unsigned ctrl_and_read,
    input bit [775:0] base_rat,
    input longint unsigned updates01,
    input longint unsigned updates23,
    input longint unsigned updates45,
    input longint unsigned updates67,
    input longint unsigned snaps03,
    input longint unsigned snaps47,
    input longint unsigned commits03,
    input longint unsigned commits47,
    output longint unsigned next_model,
    output bit [775:0] next_rat);

  localparam [775:0] INIT_DIFF_RAT = {
    8'h00,
    8'd31, 8'd30, 8'd29, 8'd28, 8'd27, 8'd26, 8'd25, 8'd24,
    8'd23, 8'd22, 8'd21, 8'd20, 8'd19, 8'd18, 8'd17, 8'd16,
    8'd15, 8'd14, 8'd13, 8'd12, 8'd11, 8'd10, 8'd9,  8'd8,
    8'd7,  8'd6,  8'd5,  8'd4,  8'd3,  8'd2,  8'd1,  8'd0,
    8'd31, 8'd30, 8'd29, 8'd28, 8'd27, 8'd26, 8'd25, 8'd24,
    8'd23, 8'd22, 8'd21, 8'd20, 8'd19, 8'd18, 8'd17, 8'd16,
    8'd15, 8'd14, 8'd13, 8'd12, 8'd11, 8'd10, 8'd9,  8'd8,
    8'd7,  8'd6,  8'd5,  8'd4,  8'd3,  8'd2,  8'd1,  8'd0,
    256'h0
  };

  longint unsigned model = 0, next_model;
  bit [775:0] published = 776'h0, next_rat;
  reg [1:0] out_mode = 2'd0;

  `ifdef ENABLE_INITIAL_REG_
  initial begin
    if (reset)
      out_mode = 2'd1;
  end
  `endif

  wire [775:0] base_rat = {
    io_diffRatBase_vlRat_0,
    io_diffRatBase_vecRat_31, io_diffRatBase_vecRat_30, io_diffRatBase_vecRat_29, io_diffRatBase_vecRat_28,
    io_diffRatBase_vecRat_27, io_diffRatBase_vecRat_26, io_diffRatBase_vecRat_25, io_diffRatBase_vecRat_24,
    io_diffRatBase_vecRat_23, io_diffRatBase_vecRat_22, io_diffRatBase_vecRat_21, io_diffRatBase_vecRat_20,
    io_diffRatBase_vecRat_19, io_diffRatBase_vecRat_18, io_diffRatBase_vecRat_17, io_diffRatBase_vecRat_16,
    io_diffRatBase_vecRat_15, io_diffRatBase_vecRat_14, io_diffRatBase_vecRat_13, io_diffRatBase_vecRat_12,
    io_diffRatBase_vecRat_11, io_diffRatBase_vecRat_10, io_diffRatBase_vecRat_9,  io_diffRatBase_vecRat_8,
    io_diffRatBase_vecRat_7,  io_diffRatBase_vecRat_6,  io_diffRatBase_vecRat_5,  io_diffRatBase_vecRat_4,
    io_diffRatBase_vecRat_3,  io_diffRatBase_vecRat_2,  io_diffRatBase_vecRat_1,  io_diffRatBase_vecRat_0,
    io_diffRatBase_fpRat_31,  io_diffRatBase_fpRat_30,  io_diffRatBase_fpRat_29,  io_diffRatBase_fpRat_28,
    io_diffRatBase_fpRat_27,  io_diffRatBase_fpRat_26,  io_diffRatBase_fpRat_25,  io_diffRatBase_fpRat_24,
    io_diffRatBase_fpRat_23,  io_diffRatBase_fpRat_22,  io_diffRatBase_fpRat_21,  io_diffRatBase_fpRat_20,
    io_diffRatBase_fpRat_19,  io_diffRatBase_fpRat_18,  io_diffRatBase_fpRat_17,  io_diffRatBase_fpRat_16,
    io_diffRatBase_fpRat_15,  io_diffRatBase_fpRat_14,  io_diffRatBase_fpRat_13,  io_diffRatBase_fpRat_12,
    io_diffRatBase_fpRat_11,  io_diffRatBase_fpRat_10,  io_diffRatBase_fpRat_9,   io_diffRatBase_fpRat_8,
    io_diffRatBase_fpRat_7,   io_diffRatBase_fpRat_6,   io_diffRatBase_fpRat_5,   io_diffRatBase_fpRat_4,
    io_diffRatBase_fpRat_3,   io_diffRatBase_fpRat_2,   io_diffRatBase_fpRat_1,   io_diffRatBase_fpRat_0,
    io_diffRatBase_intRat_31, io_diffRatBase_intRat_30, io_diffRatBase_intRat_29, io_diffRatBase_intRat_28,
    io_diffRatBase_intRat_27, io_diffRatBase_intRat_26, io_diffRatBase_intRat_25, io_diffRatBase_intRat_24,
    io_diffRatBase_intRat_23, io_diffRatBase_intRat_22, io_diffRatBase_intRat_21, io_diffRatBase_intRat_20,
    io_diffRatBase_intRat_19, io_diffRatBase_intRat_18, io_diffRatBase_intRat_17, io_diffRatBase_intRat_16,
    io_diffRatBase_intRat_15, io_diffRatBase_intRat_14, io_diffRatBase_intRat_13, io_diffRatBase_intRat_12,
    io_diffRatBase_intRat_11, io_diffRatBase_intRat_10, io_diffRatBase_intRat_9,  io_diffRatBase_intRat_8,
    io_diffRatBase_intRat_7,  io_diffRatBase_intRat_6,  io_diffRatBase_intRat_5,  io_diffRatBase_intRat_4,
    io_diffRatBase_intRat_3,  io_diffRatBase_intRat_2,  io_diffRatBase_intRat_1,  io_diffRatBase_intRat_0
  };

  wire [31:0] upd_0 = {8'b0, io_renameUpdates_0_bits_pdestVl, io_renameUpdates_0_bits_pdest, io_renameUpdates_0_bits_ldest,
                       io_renameUpdates_0_bits_vlWen, io_renameUpdates_0_bits_vecWen, io_renameUpdates_0_bits_fpWen, io_renameUpdates_0_bits_rfWen, io_renameUpdates_0_valid};
  wire [31:0] upd_1 = {8'b0, io_renameUpdates_1_bits_pdestVl, io_renameUpdates_1_bits_pdest, io_renameUpdates_1_bits_ldest,
                       io_renameUpdates_1_bits_vlWen, io_renameUpdates_1_bits_vecWen, io_renameUpdates_1_bits_fpWen, io_renameUpdates_1_bits_rfWen, io_renameUpdates_1_valid};
  wire [31:0] upd_2 = {8'b0, io_renameUpdates_2_bits_pdestVl, io_renameUpdates_2_bits_pdest, io_renameUpdates_2_bits_ldest,
                       io_renameUpdates_2_bits_vlWen, io_renameUpdates_2_bits_vecWen, io_renameUpdates_2_bits_fpWen, io_renameUpdates_2_bits_rfWen, io_renameUpdates_2_valid};
  wire [31:0] upd_3 = {8'b0, io_renameUpdates_3_bits_pdestVl, io_renameUpdates_3_bits_pdest, io_renameUpdates_3_bits_ldest,
                       io_renameUpdates_3_bits_vlWen, io_renameUpdates_3_bits_vecWen, io_renameUpdates_3_bits_fpWen, io_renameUpdates_3_bits_rfWen, io_renameUpdates_3_valid};
  wire [31:0] upd_4 = {8'b0, io_renameUpdates_4_bits_pdestVl, io_renameUpdates_4_bits_pdest, io_renameUpdates_4_bits_ldest,
                       io_renameUpdates_4_bits_vlWen, io_renameUpdates_4_bits_vecWen, io_renameUpdates_4_bits_fpWen, io_renameUpdates_4_bits_rfWen, io_renameUpdates_4_valid};
  wire [31:0] upd_5 = {8'b0, io_renameUpdates_5_bits_pdestVl, io_renameUpdates_5_bits_pdest, io_renameUpdates_5_bits_ldest,
                       io_renameUpdates_5_bits_vlWen, io_renameUpdates_5_bits_vecWen, io_renameUpdates_5_bits_fpWen, io_renameUpdates_5_bits_rfWen, io_renameUpdates_5_valid};
  wire [31:0] upd_6 = {8'b0, io_renameUpdates_6_bits_pdestVl, io_renameUpdates_6_bits_pdest, io_renameUpdates_6_bits_ldest,
                       io_renameUpdates_6_bits_vlWen, io_renameUpdates_6_bits_vecWen, io_renameUpdates_6_bits_fpWen, io_renameUpdates_6_bits_rfWen, io_renameUpdates_6_valid};
  wire [31:0] upd_7 = {8'b0, io_renameUpdates_7_bits_pdestVl, io_renameUpdates_7_bits_pdest, io_renameUpdates_7_bits_ldest,
                       io_renameUpdates_7_bits_vlWen, io_renameUpdates_7_bits_vecWen, io_renameUpdates_7_bits_fpWen, io_renameUpdates_7_bits_rfWen, io_renameUpdates_7_valid};

  wire [63:0] updates01 = {upd_1, upd_0};
  wire [63:0] updates23 = {upd_3, upd_2};
  wire [63:0] updates45 = {upd_5, upd_4};
  wire [63:0] updates67 = {upd_7, upd_6};

  wire [15:0] snap_0 = {5'b0, io_snapshotEnds_0_bits_value, io_snapshotEnds_0_bits_isFormer, io_snapshotEnds_0_bits_flag, io_snapshotEnds_0_valid};
  wire [15:0] snap_1 = {5'b0, io_snapshotEnds_1_bits_value, io_snapshotEnds_1_bits_isFormer, io_snapshotEnds_1_bits_flag, io_snapshotEnds_1_valid};
  wire [15:0] snap_2 = {5'b0, io_snapshotEnds_2_bits_value, io_snapshotEnds_2_bits_isFormer, io_snapshotEnds_2_bits_flag, io_snapshotEnds_2_valid};
  wire [15:0] snap_3 = {5'b0, io_snapshotEnds_3_bits_value, io_snapshotEnds_3_bits_isFormer, io_snapshotEnds_3_bits_flag, io_snapshotEnds_3_valid};
  wire [15:0] snap_4 = {5'b0, io_snapshotEnds_4_bits_value, io_snapshotEnds_4_bits_isFormer, io_snapshotEnds_4_bits_flag, io_snapshotEnds_4_valid};
  wire [15:0] snap_5 = {5'b0, io_snapshotEnds_5_bits_value, io_snapshotEnds_5_bits_isFormer, io_snapshotEnds_5_bits_flag, io_snapshotEnds_5_valid};
  wire [15:0] snap_6 = {5'b0, io_snapshotEnds_6_bits_value, io_snapshotEnds_6_bits_isFormer, io_snapshotEnds_6_bits_flag, io_snapshotEnds_6_valid};
  wire [15:0] snap_7 = {5'b0, io_snapshotEnds_7_bits_value, io_snapshotEnds_7_bits_isFormer, io_snapshotEnds_7_bits_flag, io_snapshotEnds_7_valid};

  wire [63:0] snaps03 = {snap_3, snap_2, snap_1, snap_0};
  wire [63:0] snaps47 = {snap_7, snap_6, snap_5, snap_4};

  wire [15:0] commit_0 = {5'b0, io_commitRobIdxVec_0_bits_value, io_commitRobIdxVec_0_bits_isFormer, io_commitRobIdxVec_0_bits_flag, io_commitRobIdxVec_0_valid};
  wire [15:0] commit_1 = {5'b0, io_commitRobIdxVec_1_bits_value, io_commitRobIdxVec_1_bits_isFormer, io_commitRobIdxVec_1_bits_flag, io_commitRobIdxVec_1_valid};
  wire [15:0] commit_2 = {5'b0, io_commitRobIdxVec_2_bits_value, io_commitRobIdxVec_2_bits_isFormer, io_commitRobIdxVec_2_bits_flag, io_commitRobIdxVec_2_valid};
  wire [15:0] commit_3 = {5'b0, io_commitRobIdxVec_3_bits_value, io_commitRobIdxVec_3_bits_isFormer, io_commitRobIdxVec_3_bits_flag, io_commitRobIdxVec_3_valid};
  wire [15:0] commit_4 = {5'b0, io_commitRobIdxVec_4_bits_value, io_commitRobIdxVec_4_bits_isFormer, io_commitRobIdxVec_4_bits_flag, io_commitRobIdxVec_4_valid};
  wire [15:0] commit_5 = {5'b0, io_commitRobIdxVec_5_bits_value, io_commitRobIdxVec_5_bits_isFormer, io_commitRobIdxVec_5_bits_flag, io_commitRobIdxVec_5_valid};
  wire [15:0] commit_6 = {5'b0, io_commitRobIdxVec_6_bits_value, io_commitRobIdxVec_6_bits_isFormer, io_commitRobIdxVec_6_bits_flag, io_commitRobIdxVec_6_valid};
  wire [15:0] commit_7 = {5'b0, io_commitRobIdxVec_7_bits_value, io_commitRobIdxVec_7_bits_isFormer, io_commitRobIdxVec_7_bits_flag, io_commitRobIdxVec_7_valid};

  wire [63:0] commits03 = {commit_3, commit_2, commit_1, commit_0};
  wire [63:0] commits47 = {commit_7, commit_6, commit_5, commit_4};

  wire [15:0] read_req = {5'b0, io_commitRobIdx_bits_value, io_commitRobIdx_bits_isFormer, io_commitRobIdx_bits_flag, io_commitRobIdx_valid};
  wire [63:0] ctrl_and_read = {45'b0, read_req, out_mode, reset};

  always @(posedge clock or posedge reset) begin
    if (reset)
      out_mode <= 2'd1;
    else
      out_mode <= 2'd2;
  end

  always @(posedge clock) begin
    xs_diff_rat_step(model, ctrl_and_read, base_rat, updates01, updates23, updates45, updates67,
                     snaps03, snaps47, commits03, commits47, next_model, next_rat);
    model <= next_model;
    published <= next_rat;
  end

  wire [775:0] out_packed = (out_mode == 2'd2) ? published : ((out_mode == 2'd1) ? INIT_DIFF_RAT : 776'h0);

  assign {
    io_diffRat_vlRat_0,
    io_diffRat_vecRat_31, io_diffRat_vecRat_30, io_diffRat_vecRat_29, io_diffRat_vecRat_28,
    io_diffRat_vecRat_27, io_diffRat_vecRat_26, io_diffRat_vecRat_25, io_diffRat_vecRat_24,
    io_diffRat_vecRat_23, io_diffRat_vecRat_22, io_diffRat_vecRat_21, io_diffRat_vecRat_20,
    io_diffRat_vecRat_19, io_diffRat_vecRat_18, io_diffRat_vecRat_17, io_diffRat_vecRat_16,
    io_diffRat_vecRat_15, io_diffRat_vecRat_14, io_diffRat_vecRat_13, io_diffRat_vecRat_12,
    io_diffRat_vecRat_11, io_diffRat_vecRat_10, io_diffRat_vecRat_9,  io_diffRat_vecRat_8,
    io_diffRat_vecRat_7,  io_diffRat_vecRat_6,  io_diffRat_vecRat_5,  io_diffRat_vecRat_4,
    io_diffRat_vecRat_3,  io_diffRat_vecRat_2,  io_diffRat_vecRat_1,  io_diffRat_vecRat_0,
    io_diffRat_fpRat_31,  io_diffRat_fpRat_30,  io_diffRat_fpRat_29,  io_diffRat_fpRat_28,
    io_diffRat_fpRat_27,  io_diffRat_fpRat_26,  io_diffRat_fpRat_25,  io_diffRat_fpRat_24,
    io_diffRat_fpRat_23,  io_diffRat_fpRat_22,  io_diffRat_fpRat_21,  io_diffRat_fpRat_20,
    io_diffRat_fpRat_19,  io_diffRat_fpRat_18,  io_diffRat_fpRat_17,  io_diffRat_fpRat_16,
    io_diffRat_fpRat_15,  io_diffRat_fpRat_14,  io_diffRat_fpRat_13,  io_diffRat_fpRat_12,
    io_diffRat_fpRat_11,  io_diffRat_fpRat_10,  io_diffRat_fpRat_9,   io_diffRat_fpRat_8,
    io_diffRat_fpRat_7,   io_diffRat_fpRat_6,   io_diffRat_fpRat_5,   io_diffRat_fpRat_4,
    io_diffRat_fpRat_3,   io_diffRat_fpRat_2,   io_diffRat_fpRat_1,   io_diffRat_fpRat_0,
    io_diffRat_intRat_31, io_diffRat_intRat_30, io_diffRat_intRat_29, io_diffRat_intRat_28,
    io_diffRat_intRat_27, io_diffRat_intRat_26, io_diffRat_intRat_25, io_diffRat_intRat_24,
    io_diffRat_intRat_23, io_diffRat_intRat_22, io_diffRat_intRat_21, io_diffRat_intRat_20,
    io_diffRat_intRat_19, io_diffRat_intRat_18, io_diffRat_intRat_17, io_diffRat_intRat_16,
    io_diffRat_intRat_15, io_diffRat_intRat_14, io_diffRat_intRat_13, io_diffRat_intRat_12,
    io_diffRat_intRat_11, io_diffRat_intRat_10, io_diffRat_intRat_9,  io_diffRat_intRat_8,
    io_diffRat_intRat_7,  io_diffRat_intRat_6,  io_diffRat_intRat_5,  io_diffRat_intRat_4,
    io_diffRat_intRat_3,  io_diffRat_intRat_2,  io_diffRat_intRat_1,  io_diffRat_intRat_0
  } = out_packed;
endmodule
