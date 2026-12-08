#include "bpu.hpp"

namespace xs_bpu::cmodel {

Tage::Lookup Bpu::tageIndex(Pc pc, const PathHistory::Folds& h) {
    constexpr unsigned set[] = {0,7,13,16,21,24,27,30};
    constexpr unsigned tag[] = {0,7,15,18,23,26,29,32};
    constexpr unsigned shorter[] = {0,7,14,17,22,25,28,31};
    Tage::Lookup lookup{};
    for (unsigned t = 0; t < Tage::tables; ++t)
        lookup[t] = Tage::index(pc, h[set[t]], h[tag[t]], h[shorter[t]]);
    return lookup;
}

IndirectTage::Folds Bpu::indirectFolds(const PathHistory::Folds& h) {
    return {{{h[0],h[0],h[0]}, {h[3],h[4],h[4]}, {h[8],h[9],h[8]},
             {h[11],h[12],h[11]}, {h[19],h[20],h[19]}}};
}

Bpu::Training Bpu::training(const Inputs& in, bool fire) const {
    using namespace pins::input::train;
    Training tr{};
    if (!fire) return tr;
    const auto get = [&](Pin p) { return unsigned(in.get(p)); };
    tr.main.valid = true;
    tr.indirect.valid = true;
    tr.main.pc = {in.get(startPcVec_dup_addr[2][0]), in.get(startPcVec_dup_addr[2][1])};
    tr.indirect.pc = tr.main.pc[0];
    tr.micro.pc = in.get(startPcVec_dup_addr[1][0]);
    std::array<unsigned char,32> firstSlot{};  // one-based, zero means no raw hit
    for (unsigned i = 0; i < 10; ++i) {
        const unsigned a = i / 5, w = i % 5;
        auto& m = tr.main.meta[i];
        m.rawHit = get(meta_mbtb_entries_rawHit[a][w]);
        m.branch.position = get(meta_mbtb_entries_position[a][w]);
        if (m.rawHit && !firstSlot[m.branch.position]) firstSlot[m.branch.position] = i + 1;
        m.count = get(meta_mbtb_entries_counter_value[a][w]);
        if (w < 4) {
            m.branch.type = BranchType(get(meta_mbtb_entries_attribute_branchType[a][w]));
            m.branch.ras = RasAction(get(meta_mbtb_entries_attribute_rasAction[a][w]));
        }
    }
    for (unsigned lane = 0; lane < 8; ++lane) {
        if (!get(branches_valid[lane])) continue;
        Branch b{};
        b.valid = true;
        b.taken = get(branches_bits_taken[lane]);
        b.mispredict = get(branches_bits_mispredict[lane]);
        b.type = BranchType(get(branches_bits_attribute_branchType[lane]));
        b.ras = RasAction(get(branches_bits_attribute_rasAction[lane]));
        b.target = in.get(branches_bits_target_addr[lane]);
        b.position = get(branches_bits_cfiPosition[lane]);
        tr.main.outcomes.record(b);
        if (b.taken && b.type == BranchType::Indirect && !(unsigned(b.ras) & 1) && !tr.indirect.indirectTaken) {
            tr.indirect.indirectTaken = true;
            tr.indirect.target = b.target;
            tr.indirect.mispredict = b.mispredict;
        }
        if (b.type != BranchType::Conditional) continue;
        tr.tage.valid = ctrl_.tage;
        auto& tag = tr.tage.branches[lane];
        tag.position = b.position;
        tag.taken = b.taken;
        tag.mispredicted = b.mispredict;
        if (firstSlot[b.position]) {
            const unsigned w = firstSlot[b.position] - 1;
            const auto& m = tr.main.meta[w];
            tag.conditionalHit = true;
            tag.base = m.count;
            tag.useProvider = get(meta_tage_entries_useProvider[w]);
            tag.provider = {get(meta_tage_entries_providerTableIdx[w]), get(meta_tage_entries_providerWayIdx[w]),
                            get(meta_tage_entries_providerTakenCtr_value[w]), get(meta_tage_entries_providerUsefulCtr_value[w]),
                            bool(get(meta_tage_entries_hasProvider[w]))};
            tag.alternate = {get(meta_tage_entries_altTableIdx[w]), get(meta_tage_entries_altWayIdx[w]),
                             get(meta_tage_entries_altTakenCtr_value[w]), 0, bool(get(meta_tage_entries_hasAlt[w]))};
            tr.tage.readTables |= Tage::needRead(tag);
            if (ctrl_.sc) {
                StatisticalCorrector::Meta sc{};
                sc.bias = get(meta_sc_scBiasLowerBits[w]);
                sc.predicted = get(meta_sc_scPred[w]);
                sc.tageTaken = get(meta_sc_tagePred[w]);
                sc.tageValid = get(meta_sc_tagePredValid[w]);
                sc.used = get(meta_sc_useScPred[w]);
                sc.confident = get(meta_sc_sumAboveThres[w]);
                tr.sc.resolve(b.position, b.taken, sc);
            }
        }
    }
    tr.micro.valid = tr.main.outcomes.miss.valid;
    tr.micro.branch = tr.main.outcomes.miss;
    auto& m = tr.indirect.meta;
    m = {in.get(meta_ittage_providerTarget_addr), in.get(meta_ittage_altProviderTarget_addr),
         get(meta_ittage_provider_bits), get(meta_ittage_altProvider_bits), get(meta_ittage_allocate_bits),
         get(meta_ittage_providerCnt_value), get(meta_ittage_altProviderCnt_value), get(meta_ittage_providerUsefulCnt_value),
         bool(get(meta_ittage_provider_valid)), bool(get(meta_ittage_altProvider_valid)),
         bool(get(meta_ittage_allocate_valid)), bool(get(meta_ittage_altDiffers))};
    if (tr.tage.valid || tr.sc.needsRead || (ctrl_.indirect && tr.indirect.indirectTaken)) {
        const auto h = path_.recover({get(meta_phr_phrPtr_value), get(meta_phr_phrLowBits)});
        tr.tage.lookup = tageIndex(in.get(startPcVec_dup_addr[0][0]), h);
        tr.indirect.folds = indirectFolds(h);
        tr.sc.context = {tr.micro.pc, h[3], h[10], get(meta_commonHR_ghr), get(meta_commonHR_bw),
                         get(meta_commonHR_imli), bool(get(meta_commonHR_valid))};
    }
    return tr;
}
} // namespace xs_bpu::cmodel
