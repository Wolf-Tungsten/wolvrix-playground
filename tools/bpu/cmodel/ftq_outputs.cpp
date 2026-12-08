#include "bpu.hpp"

namespace xs_bpu::cmodel {

void Bpu::publish(Outputs& out) const {
    using namespace pins::output;
    namespace c = pins::output::commit;
    namespace r = pins::output::redirect;
    namespace m = pins::output::resolve;
    namespace p = pins::output::perf;
    const auto& guesses = predictions_;
    const auto& late = guesses.late;
    const auto& chosen = late.override ? late : guesses.middle.override ? guesses.middle : guesses.early;
    out.add(toFtq_prediction_valid, valid1_ || guesses.middle.override || late.override);
    out.add(toFtq_prediction_bits_startPc_addr, late.override ? s3_.pc : guesses.middle.override ? s2_.pc : s1Pc_);
    out.add(toFtq_prediction_bits_taken, chosen.branch.taken);
    out.add(toFtq_prediction_bits_endPosition, chosen.branch.position ^ 31);
    out.add(toFtq_prediction_bits_s2Override, guesses.middle.override);
    out.add(toFtq_prediction_bits_s3Override, late.override);
    out.add(toFtq_s2FtqPtr_flag, s2_.ftqPtr >> 6);
    out.add(toFtq_s2FtqPtr_value, s2_.ftqPtr);
    out.add(toFtq_s3FtqPtr_flag, s3_.ftqPtr >> 6);
    out.add(toFtq_s3FtqPtr_value, s3_.ftqPtr);
    out.add(toFtq_meta_valid, valid3_);

    const auto rs = ras_.checkpoint();
    out.add(c::attribute_rasAction, unsigned(late.branch.ras));
    out.add(c::ras_ssp, rs.ssp);
    out.add(c::ras_tosw_flag, rs.write >> 5);
    out.add(c::ras_tosw_value, rs.write);
    out.add(r::ras_ssp, rs.ssp);
    out.add(r::ras_sctr, rs.count);
    out.add(r::ras_tosw_flag, rs.write >> 5);
    out.add(r::ras_tosw_value, rs.write);
    out.add(r::ras_tosr_flag, rs.read >> 5);
    out.add(r::ras_tosr_value, rs.read);
    out.add(r::ras_nos_flag, rs.next >> 5);
    out.add(r::ras_nos_value, rs.next);
    out.add(r::ras_topRetAddr_addr, ras_.top());

    const auto& saved = s3_.meta;
    out.add(r::phr_phrPtr_flag, saved.history.ptr >> 10);
    out.add(r::phr_phrPtr_value, saved.history.ptr);
    out.add(r::phr_phrLowBits, saved.history.low);
    out.add(m::phr_phrPtr_value, saved.history.ptr);
    out.add(m::phr_phrLowBits, saved.history.low);
    for (unsigned i = 0; i < saved.folds.size(); ++i) out.add(m::phr_predFoldedHist_hist_foldedHist[i], saved.folds[i]);
    const auto hr = common_.stage(3);
    out.add(r::commonHRMeta_ghr, hr.ghr);
    out.add(r::commonHRMeta_bw, hr.backward);
    out.add(r::commonHRMeta_imli, common_.imli(3));
    out.add(m::commonHR_ghr, hr.ghr);
    out.add(m::commonHR_bw, hr.backward);
    out.add(m::commonHR_imli, common_.imli(3));
    out.add(m::commonHR_valid, hr.valid);
    const auto& ind = indirect_.meta();
    out.add(m::ittage_provider_bits, ind.provider);
    out.add(m::ittage_provider_valid, ind.provided);
    out.add(m::ittage_providerTarget_addr, ind.providerTarget);
    out.add(m::ittage_altProvider_bits, ind.alt);
    out.add(m::ittage_altProvider_valid, ind.hasAlt);
    out.add(m::ittage_altProviderTarget_addr, ind.altTarget);
    out.add(m::ittage_altDiffers, ind.altDiffers);
    out.add(m::ittage_providerCnt_value, ind.count);
    out.add(m::ittage_providerUsefulCnt_value, ind.useful);
    out.add(m::ittage_altProviderCnt_value, ind.altCount);
    out.add(m::ittage_allocate_bits, ind.allocate);
    out.add(m::ittage_allocate_valid, ind.canAllocate);

    for (unsigned i = 0; i < 10; ++i) {
        const auto& w = s3_.ways[i];
        const unsigned a = i/5, n = i%5;
        out.add(r::commonHRMeta_attribute_branchType[i], unsigned(w.branch.type));
        out.add(r::commonHRMeta_position[i], w.branch.position);
        out.add(r::commonHRMeta_hitMask[i], common_.hitMask() >> i);
        out.add(m::mbtb_entries_rawHit[a][n], w.rawHit);
        out.add(m::mbtb_entries_counter_value[a][n], w.count);
        out.add(m::mbtb_entries_position[a][n], w.branch.position);
        if (n < 4) {
            out.add(m::mbtb_entries_attribute_branchType[a][n], unsigned(w.branch.type));
            out.add(m::mbtb_entries_attribute_rasAction[a][n], unsigned(w.branch.ras));
        }
        out.add(p::mbtbMeta_entries_attribute_branchType[a][n], unsigned(w.branch.type));
        out.add(p::mbtbMeta_entries_attribute_rasAction[a][n], unsigned(w.branch.ras));
        out.add(p::mbtbMeta_entries_position[a][n], w.branch.position);
        out.add(p::mbtbMeta_entries_rawHit[a][n], w.rawHit);
        const auto& tag = s3_.tage[i];
        out.add(m::tage_entries_useProvider[i], s3_.useProvider >> i);
        out.add(m::tage_entries_hasProvider[i], tag.provider.hit);
        out.add(m::tage_entries_providerTableIdx[i], tag.provider.table);
        out.add(m::tage_entries_providerWayIdx[i], tag.provider.way);
        out.add(m::tage_entries_providerTakenCtr_value[i], tag.provider.counter);
        out.add(m::tage_entries_providerUsefulCtr_value[i], tag.provider.useful);
        out.add(m::tage_entries_hasAlt[i], tag.alternate.hit);
        out.add(m::tage_entries_altTableIdx[i], tag.alternate.hit ? tag.alternate.table : 0);
        out.add(m::tage_entries_altWayIdx[i], tag.alternate.way);
        out.add(m::tage_entries_altTakenCtr_value[i], tag.alternate.counter);
        const auto& s = sc_.meta()[i];
        out.add(m::sc_scBiasLowerBits[i], s.bias);
        out.add(m::sc_scPred[i], s.predicted);
        out.add(m::sc_tagePred[i], s.tageTaken);
        out.add(m::sc_tageCtr[i], s.tageCounter);
        out.add(m::sc_tagePredValid[i], s.tageValid);
        out.add(m::sc_useScPred[i], s.used);
        out.add(m::sc_sumAboveThres[i], s.confident);
        out.add(m::sc_debug_scPathTakenVec[i], s.componentTaken[0]);
        out.add(m::sc_debug_scGlobalTakenVec[i], s.componentTaken[1]);
        out.add(m::sc_debug_scBWTakenVec[i], s.componentTaken[2]);
        out.add(m::sc_debug_scImliTakenVec[i], s.componentTaken[3]);
        out.add(m::sc_debug_scBiasTakenVec[i], s.componentTaken[4]);
    }
    const auto& idx = sc_.indices();
    for (unsigned i = 0; i < 2; ++i) {
        out.add(m::sc_debug_predPathIdx[i], idx[i]);
        out.add(m::sc_debug_predGlobalIdx[i], idx[i+2]);
        out.add(m::sc_debug_predBWIdx[i], idx[i+4]);
    }
    out.add(m::sc_debug_predImliIdx, idx[StatisticalCorrector::Imli]);
    out.add(m::sc_debug_predBiasIdx, idx[StatisticalCorrector::Bias]);

    auto perf = [&](Prediction b, Pin target, Pin pos, Pin type, Pin action, Pin taken) {
        out.add(target,b.target);
        out.add(pos,b.position);
        out.add(type,unsigned(b.type));
        out.add(action,unsigned(b.ras));
        out.add(taken,b.taken);
    };
    perf(s3_.early, p::s1Prediction_target_addr, p::s1Prediction_cfiPosition, p::s1Prediction_attribute_branchType,
         p::s1Prediction_attribute_rasAction, p::s1Prediction_taken);
    perf(s3_.middle, p::s2Prediction_target_addr, p::s2Prediction_cfiPosition, p::s2Prediction_attribute_branchType,
         p::s2Prediction_attribute_rasAction, p::s2Prediction_taken);
    perf(late.branch, p::s3Prediction_target_addr, p::s3Prediction_cfiPosition, p::s3Prediction_attribute_branchType,
         p::s3Prediction_attribute_rasAction, p::s3Prediction_taken);
    out.add(p::bpSource_s1Source, s3_.earlySource);
    out.add(p::bpSource_s2Source, s3_.middleSource);
    out.add(p::bpSource_s3Source, late.source ^ 5);
    out.add(p::bpSource_s2Override, s3_.middleOverride);
    out.add(p::bpSource_s3Override, late.override);
    out.add(p::scUsed, s3_.useSc);
    publishSram(out);

    out.add(s1_valid, valid1_);
    out.add(sramResetDone, ready_);
    out.add(enableTage, ctrl_.tage);
    out.add(enableSc, ctrl_.sc);
    const auto hold = request(false,nullptr);
    out.add(normalPc, hold.pc);
    const auto hist = path_.lookup(hold.path);
    out.add(oldFold, hist.previous[2]);
    const auto packBanks = [](const PathHistory::Folds& f) {
        constexpr unsigned index[] = {0,7,13,16,21,24,27,30};
        unsigned banks = 0;
        for (unsigned i = 0; i < 8; ++i) banks |= (f[index[i]] & 3u) << (2*i);
        return banks;
    };
    const auto accept = request(true,nullptr);
    out.add(historyBank[0], packBanks(hist.next));
    out.add(historyBank[1], accept.path.source == hold.path.source ? packBanks(hist.next) : packBanks(path_.lookup(accept.path).next));
    out.add(commonValid[0], common_.lookup(hold.common).history.valid);
    out.add(commonValid[1], common_.lookup(accept.common).history.valid);
    for (unsigned i=0; i<ring.width; i+=64)
        out.add({ring.bit+i, std::min(64u,ring.width-i)}, path_.ring()[i/64]);
}
} // namespace xs_bpu::cmodel
