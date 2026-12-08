// FTQ may change these payloads while clock is high, even with train.valid low.
  // The registered predictor responses have only two normal-path outcomes:
  // S1 accepted or stalled. A redirect recovers a new history from the ring.
  wire fire1 = s1_valid && io_toFtq_prediction_ready;
  wire override_pending = io_toFtq_prediction_bits_s2Override || io_toFtq_prediction_bits_s3Override;
  wire fire0 = sramResetDone && (fire1 || !s1_valid || override_pending || io_fromFtq_redirect_valid);
  wire [6:0] pc = io_fromFtq_redirect_valid ? io_fromFtq_redirect_bits_target_addr[6:0] : normalPc;
  wire [1:0] oldFold = io_fromFtq_redirect_valid ? io_fromFtq_redirect_bits_meta_phr_phrLowBits[1:0] : savedOldFold;
  wire commonValid = !io_fromFtq_redirect_valid && (fire1 ? commonValidTaken : commonValidHeld);
  wire [9:0] train_start = io_fromFtq_train_bits_meta_phr_phrPtr_value + 10'd1;
  wire [9:0] redirect_start = io_fromFtq_redirect_bits_meta_phr_phrPtr_value + 10'd1;
  wire [1063:0] ring_twice = {ring, ring};
  wire [396:0] train_raw = ring_twice >> train_start;
  wire [396:0] redirect_raw = ring_twice >> redirect_start;
  wire [396:0] train_hist = {train_raw[396:13], io_fromFtq_train_bits_meta_phr_phrLowBits};
  wire [396:0] redirect_before = {redirect_raw[396:13], io_fromFtq_redirect_bits_meta_phr_phrLowBits};
  wire [14:0] path_hash = {2'b0, io_fromFtq_redirect_bits_cfiPc_addr[8:0], 4'b0}
                          ^ io_fromFtq_redirect_bits_target_addr[15:1];
  wire [396:0] redirect_hist = io_fromFtq_redirect_bits_taken ? (redirect_before << 2) ^ path_hash : redirect_before;
  wire [15:0] normal_hist = fire1 ? historyBankTaken : historyBankHeld;
  wire [15:0] predBanks, trainBanks;
  wire [7:0] conflict;
  for (genvar t = 0; t < 8; t++) begin : tage_bank
    for (genvar b = 0; b < 2; b++) begin : bank_bit
      assign predBanks[2*t+b] = pc[b] ^ (io_fromFtq_redirect_valid ? ^(redirect_hist & fold_mask[2*t+b]) : normal_hist[2*t+b]);
      assign trainBanks[2*t+b] = io_fromFtq_train_bits_startPcVec_dup_0_0_addr[b] ^ (^(train_hist & fold_mask[2*t+b]));
    end
    assign conflict[t] = predBanks[2*t+:2] == trainBanks[2*t+:2];
  end

  wire [7:0] sc_requests, tage_requests;
  wire [9:0] slot_matches [0:7], chosen_slot [0:7], sc_update [0:7], tage_update [0:7];
  for (genvar lane = 0; lane < 8; lane++) begin : resolve_branch
    for (genvar slot = 0; slot < 10; slot++) begin : match_slot
      assign slot_matches[lane][slot] = slot_hit[slot] && slot_pos[slot] == branch_pos[lane];
      assign sc_update[lane][slot] = sc_valid[slot] && (!sc_used[slot] || sc_dir[slot] != branch_taken[lane] || sc_dir[slot] != sc_tage[slot]);
      assign tage_update[lane][slot] = branch_miss[lane] || slot_prediction[slot] != branch_taken[lane];
    end
    assign chosen_slot[lane] = slot_matches[lane] & -slot_matches[lane];
    assign sc_requests[lane] = branch_cond[lane] && (|(chosen_slot[lane] & sc_update[lane]));
    assign tage_requests[lane] = branch_cond[lane] && (|(chosen_slot[lane] & tage_update[lane]));
  end
  wire scTrainBank = io_fromFtq_train_bits_startPcVec_dup_1_0_addr[0];
  wire sc_request = enableSc && (|sc_requests);
  wire tage_request = enableTage && (|tage_requests);
  assign io_fromFtq_train_ready = !(fire0 && ((sc_request && scTrainBank == pc[0]) || (tage_request && (|conflict))));
  wire train_fire = io_fromFtq_train_valid && io_fromFtq_train_ready;
  wire scTrain = train_fire && sc_request;
  wire tageTrain = train_fire && tage_request;
  wire trainHistory = io_fromFtq_train_bits_meta_commonHR_valid;
