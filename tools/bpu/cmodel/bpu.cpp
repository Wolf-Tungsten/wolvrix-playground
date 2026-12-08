#include "bpu.hpp"

namespace xs_bpu::cmodel {
namespace {
constexpr Pc unguarded = pcMask >> 1;
RasOperation operation(Pc pc, Prediction b) { return RasOperation::at(pc, b.position, b.ras); }

RasRedirect rasRedirect(const Inputs& in) {
    using namespace pins::input::redirect;
    const auto get = [&](Pin p) { return unsigned(in.get(p)); };
    const auto ptr = [&](Pin f, Pin v) { return 32 * get(f) + get(v); };
    return {in.get(cfiPc_addr), RasAction(get(attribute_rasAction)),
            {get(meta_ras_ssp), get(meta_ras_sctr), ptr(meta_ras_tosw_flag,meta_ras_tosw_value),
             ptr(meta_ras_tosr_flag,meta_ras_tosr_value), ptr(meta_ras_nos_flag,meta_ras_nos_value)}, true};
}
RasCommit rasCommit(const Inputs& in) {
    using namespace pins::input::commit;
    return {unsigned(in.get(meta_ras_ssp)), unsigned(in.get(meta_ras_tosw_flag)*32 + in.get(meta_ras_tosw_value)),
            RasAction(in.get(meta_attribute_rasAction)), bool(in.get(pins::input::fromFtq_commit_valid))};
}
}

Bpu::Bpu() : predictions_(predict()) {}

Bpu::Control Bpu::Control::sample(const Inputs& in) {
    using namespace pins::input::ctrl;
    const bool main = in.get(mbtbEnable);
    return {bool(in.get(ubtbEnable)), bool(in.get(abtbEnable)), main, main && in.get(tageEnable),
            main && in.get(scEnable), main && in.get(ittageEnable), main && in.get(rasEnable)};
}

Bpu::Request Bpu::request(bool ftqReady, const Inputs* redirectInput) const {
    const auto& early = predictions_.early;
    const auto& middle = predictions_.middle;
    const auto& late = predictions_.late;
    Request r{};
    r.redirect = redirectInput != nullptr;
    r.fire.s1 = valid1_ && ftqReady;
    r.fire.s2 = valid2_;
    r.fire.s3 = valid3_;
    r.fire.s0 = ready_ && (r.fire.s1 || !valid1_ || r.redirect || late.override || middle.override);
    r.stall = !r.redirect && !late.override && !middle.override && !valid1_;
    r.pc = r.redirect ? redirectInput->get(pins::input::redirect::target_addr) : late.override ? late.branch.target :
           middle.override ? middle.branch.target : valid1_ ? early.branch.target : startPc_;
    auto& hr = r.common;
    hr.fire = r.fire;
    hr.s2 = {s2_.pc, middle.branch, middle.override};
    hr.s3 = {s3_.pc, late.branch, late.override};
    hr.s1ImliTaken = early.branch.taken && early.branch.type == BranchType::Conditional &&
                     (cfiPc(s1Pc_, early.branch.position) & 0xfffff) > (early.branch.target & 0xfffff);
    hr.condHits = predictions_.condHits;
    hr.firstTaken = late.way >= 0 ? (1u << late.way) : 0;
    if (r.fire.s2) {
        for (unsigned i = 0; i < predictions_.ways.size(); ++i) {
            hr.positions[i] = predictions_.ways[i].branch.position;
            hr.targets[i] = predictions_.ways[i].branch.target & unguarded;
        }
    }
    if (r.redirect) {
        using namespace pins::input::redirect;
        const auto& in = *redirectInput;
        const auto get = [&](Pin p) { return unsigned(in.get(p)); };
        auto& d = hr.redirect;
        d.valid = true;
        d.pc = in.get(cfiPc_addr) & unguarded;
        d.target = r.pc & unguarded;
        d.taken = get(taken);
        d.conditional = get(attribute_branchType) == 1;
        d.meta = {get(meta_commonHRMeta_ghr), get(meta_commonHRMeta_bw), false};
        d.imli = get(meta_commonHRMeta_imli);
        for (unsigned i = 0; i < 10; ++i) {
            d.hitMask |= get(meta_commonHRMeta_hitMask[i]) << i;
            d.positions[i] = get(meta_commonHRMeta_position[i]);
        }
        r.path = {PathHistory::Redirect, {{get(meta_phr_phrPtr_flag)*1024 + get(meta_phr_phrPtr_value),
                                          get(meta_phr_phrLowBits)}, d.pc, d.target, d.taken}};
    } else if (late.override || middle.override) {
        const auto& s = late.override ? static_cast<const FetchPayload&>(s3_) : static_cast<const FetchPayload&>(s2_);
        const auto& b = late.override ? late.branch : middle.branch;
        r.path = {late.override ? PathHistory::S3 : PathHistory::S2,
                  {s.meta.history, cfiPc(s.pc, b.position), b.target, b.taken}};
    } else if (r.fire.s1) {
        r.path = {PathHistory::S1, {path_.checkpoint(), cfiPc(s1Pc_, early.branch.position),
                                   early.branch.target, early.branch.taken}};
    }
    return r;
}

void Bpu::latch(bool rising, bool reset, bool initialized, const Request& r, const Inputs& in,
                const Positions& positions, const EarlyMeta& meta, const std::array<Tage::Result,10>& tagged) {
    const auto& p = predictions_;
    if (rising) {
        if (r.fire.s2) {
            static_cast<FetchPayload&>(s3_) = s2_;
            for (auto& b : s3_.meta.microTage.branch) b.valid &= b.pos <= s2_.early.position;
            s3_.middle = p.middle.branch;
            s3_.middleSource = p.middle.source;
            s3_.middleWay = p.middle.way;
            s3_.middleOverride = p.middle.override;
            s3_.takenWay = firstTaken(p.slowMask, s2_.order);
            s3_.victimTaken = {bool(p.slowMask & (1u << 4)), bool(p.slowMask & (1u << 9))};
            s3_.useSc = p.useSc;
            s3_.useProvider = p.useProvider;
            s3_.ways = p.ways;
            s3_.tage = tagged;
        }
        if (r.fire.s1) {
            s2_.pc = s1Pc_;
            s2_.early = p.early.branch;
            s2_.earlySource = p.early.source;
            s2_.sequential = fallThrough(s1Pc_);
            s2_.order = positions;
            s2_.meta = meta;
            s2_.ftqPtr = in.get(pins::input::fromFtq_bpuPtr_flag)*64 + in.get(pins::input::fromFtq_bpuPtr_value);
        }
        if (r.fire.s0) s1Pc_ = r.pc;
        if (reset2_ && !reset) startPc_ = in.get(pins::input::resetVector_addr);
        else if (!r.stall) startPc_ = r.pc;
        reset2_ = reset1_;
        reset1_ = reset;
        ctrl_ = delayed_;
        delayed_ = Control::sample(in);
        const bool flush2 = r.redirect || p.late.override;
        const bool flush1 = flush2 || p.middle.override;
        valid3_ = r.fire.s2 && !flush2;
        valid2_ = r.fire.s1 && !flush1;
        valid1_ = r.fire.s0 || (valid1_ && !flush1 && !r.fire.s1);
        ready_ |= initialized;
    }
    if (reset) valid1_ = valid2_ = valid3_ = ready_ = false;
}

void Bpu::step(bool rising, bool reset, bool trainFire, const Inputs& in, const LowPhase& gates, Outputs& out) {
    using namespace pins::input;
    const auto r = request(in.get(toFtq_prediction_ready), in.get(fromFtq_redirect_valid) ? &in : nullptr);
    const auto history = path_.lookup(r.path);
    const auto hr = common_.lookup(r.common);
    const auto positions = r.fire.s1 ? main_.positions() : Positions{};
    const auto meta = r.fire.s1 ? earlyMeta() : EarlyMeta{};
    std::array<Tage::Result,10> tagged{};
    if (r.fire.s2) for (unsigned i = 0; i < tagged.size(); ++i) tagged[i] = tage_.result(i);
    const bool initialized = ahead_.initialized() && microTage_.initialized() && main_.initialized() &&
                             tage_.initialized() && sc_.initialized() && indirect_.initialized();
    const auto tr = training(in, trainFire);
    const auto& p = predictions_;
    const auto& final = p.late.branch;
    Access a{};
    sramAccess(a, in, gates);
    auto& ab = a.ahead;
    ab.fire = r.fire;
    ab.pc = r.pc;
    ab.next = p.early.branch.target;
    ab.overridePc = p.late.override ? final.target : p.middle.branch.target;
    ab.history = history.previous[2];
    ab.enabled = ctrl_.ahead;
    ab.redirect = r.redirect;
    ab.override2 = p.middle.override;
    ab.override3 = p.late.override;
    ab.train = {s3_.pc & unguarded, final, s3_.meta.ahead, valid3_ && s3_.meta.aheadValid};
    ab.train.final.target &= unguarded;

    auto& ut = a.microTage;
    ut.pc = r.pc;
    ut.nextPc = ab.next;
    ut.overridePc = ab.overridePc;
    ut.enable = ctrl_.ahead;
    ut.redirect = r.redirect;
    ut.fire0 = r.fire.s0;
    ut.fire2 = r.fire.s2;
    ut.override2 = ab.override2;
    ut.override3 = ab.override3;
    ut.normalTags = microFolds(path_.stage(1));
    ut.overrideTags = microFolds(path_.stage(ab.override3 ? 3 : 2));
    ut.indexFold = {history.previous[2], history.previous[7]};
    ut.aheadPos = ahead_.readPositions();
    if (ab.override2 || ab.override3) {
        const auto& source = ab.override3 ? ahead_.replay() : ahead_.prediction();
        for (unsigned w = 0; w < 4; ++w) ut.aheadPos[w] = source.lines[w].pos;
    }
    ut.train = s3_.meta.microTage;
    ut.train.valid = valid3_;
    ut.train.pc = s3_.pc & unguarded;
    ut.train.pos = final.position;
    ut.train.taken = final.taken;
    ut.train.conditional = final.type == BranchType::Conditional;

    a.main.fire = r.fire;
    a.main.enable = ctrl_.main;
    a.main.pc = r.pc;
    a.main.train = tr.main;
    a.main.victimTaken = s3_.victimTaken;
    a.indirect.fire = r.fire;
    a.indirect.enabled = ctrl_.indirect;
    a.indirect.pc = r.pc;
    a.indirect.history = indirectFolds(path_.stage(1));
    a.indirect.train = tr.indirect;
    StatisticalCorrector::Context scLookup{r.pc, history.next[3], history.next[10],
                                           hr.history.ghr, hr.history.backward, hr.imli, hr.history.valid};
    MicroBtb::Training fast{s3_.pc & unguarded, ab.train.final, valid3_};
    if (rising || reset)
        microRas_.advance(reset, r.fire, r.redirect, ab.override2, ab.override3, operation(s1Pc_, p.early.branch),
                          operation(s2_.pc, p.middle.branch), operation(s3_.pc, final), ras_.top());
    ras_.advance(rising, reset, ctrl_.ras, r.fire.s3, operation(s3_.pc, final),
                 r.redirect ? rasRedirect(in) : RasRedirect{}, rasCommit(in));
    microBtb_.advance(rising, reset, ctrl_.micro, r.fire, r.pc, fast, tr.micro);
    ahead_.advance(rising, reset, ab);
    microTage_.advance(rising, reset, ut);
    main_.advance(rising, reset, a.main);
    tage_.advance(rising, reset, ctrl_.tage, r.fire, tageIndex(r.pc, history.next), positions, tr.tage, a.tageTest, a.tageLow, allocationPhase_);
    sc_.advance(rising, reset, r.fire, ctrl_.sc, scLookup, tr.sc, trainFire, p.scMeta, a.scTest, a.scClocks);
    indirect_.advance(rising, reset, a.indirect, allocationPhase_);
    // The two 15-bit LFSRs share their initial state, reset and clock.
    // Both predictors see the same pre-edge allocation mask, even on reset.
    if (reset) allocationPhase_ = 1;
    else if (rising) {
        const unsigned feedback = ((allocationPhase_ >> 13) ^ (allocationPhase_ >> 14)) & 1u;
        allocationPhase_ = ((allocationPhase_ << 1) | feedback) & 32767;
    }
    common_.advance(rising, reset, r.common);
    if (rising || reset) {
        path_.advance(reset, r.stall, r.fire, r.path, history);
        sampleMbist(reset, in);
    }
    latch(rising, reset, initialized, r, in, positions, meta, tagged);
    predictions_ = predict();
    publish(out);
}
} // namespace xs_bpu::cmodel
