#include "bpu.hpp"

namespace xs_bpu::cmodel {
int Bpu::firstTaken(unsigned mask, const Positions& order) {
    int best = -1;
    for (; mask; mask &= mask - 1) {
        int i = std::countr_zero(mask);
        if (best < 0 || order[i] <= order[best]) best = i;
    }
    return best;
}
namespace {
bool jumps(BranchType type) { return type == BranchType::Direct || type == BranchType::Indirect; }
}

Bpu::Choice Bpu::earlyPrediction() const {
    const auto& a = ahead_.prediction();
    const auto& u = microTage_.prediction();
    Choice choice{fallThrough(s1Pc_), 4};
    const bool fromAhead = ctrl_.ahead && ahead_.valid() && a.hits;
    if (fromAhead) {
        for (unsigned w = 0; w < 4; ++w) {
            if (!(a.hits & (1u << w))) continue;
            const auto& l = a.lines[w];
            const auto kind = BranchType(l.type);
            const bool useTage = kind == BranchType::Conditional && u.hit[w];
            if (!jumps(kind) && !(kind == BranchType::Conditional && (useTage ? u.taken[w] : a.counters[w] >= 2))) continue;
            if (choice.way >= 0 && choice.branch.position < l.pos) continue;
            choice = {{(a.pc & ~Pc{0x3fffff}) | l.target, l.pos, kind, RasAction(l.ras), true},
                      useTage ? 3u : 1u, int(w)};
        }
    } else if (auto b = microBtb_.prediction(); b.taken) {
        choice = {b, 0};
    }
    if (choice.branch.taken && choice.branch.ras == RasAction::Pop && microRas_.target().valid) {
        choice.branch.target = microRas_.target().pc;
        if (choice.source != 3) choice.source = fromAhead ? 6 : 5;
    }
    return choice;
}

Bpu::Predictions Bpu::predict() const {
    Predictions p{};
    p.early = earlyPrediction();
    p.ways = main_.results();
    unsigned fastMask = 0;
    const unsigned selectors = tage_.altSelectorMask();
    for (unsigned i = 0; i < 10; ++i) {
        auto& m = p.ways[i];
        if (i % 5 < 4) m.rawHit &= ctrl_.main;
        const auto& b = m.branch;
        const auto& tagged = tage_.result(i);
        const auto& provider = tagged.provider;
        const auto& alt = tagged.alternate;
        const bool weak = Tage::weak(provider.counter);
        const bool altConf = alt.hit ? !Tage::weak(alt.counter) : (m.count == 0 || m.count == 3);
        const bool use = provider.hit && !(weak && ((selectors >> (2 * provider.table + altConf)) & 1));
        if (use) p.useProvider |= 1u << i;
        const bool valid = ctrl_.tage && m.hit && provider.hit;
        const bool cond = m.hit && b.type == BranchType::Conditional;
        const auto& sc = p.scMeta[i] = sc_.predict({b.position, provider.counter, cond, valid}, ctrl_.sc);
        if (cond) p.condHits |= 1u << i;
        const bool jump = m.hit && jumps(b.type);
        if (jump || (cond && (provider.hit ? tagged.fastTaken : b.taken))) fastMask |= 1u << i;

        if (sc.used) p.useSc |= 1u << i;
        bool taken = b.taken;
        if (ctrl_.tage && (use || alt.hit)) taken = (use ? provider.counter : alt.counter) >= 4;
        if (sc.used) taken = sc.predicted;
        if (jump || (cond && taken)) p.slowMask |= 1u << i;
    }
    auto& mid = p.middle;
    mid.way = firstTaken(fastMask, s2_.order);
    mid.branch = mid.way >= 0 ? p.ways[mid.way].branch : s2_.sequential;
    mid.branch.taken = mid.way >= 0;
    mid.source = mid.way < 0 ? 2 : (mid.branch.type == BranchType::Conditional && tage_.result(mid.way).provider.hit) ? 0 : 1;
    mid.override = valid2_ && (mid.branch.taken != s2_.early.taken ||
        (mid.branch.taken && (mid.branch.position != s2_.early.position || mid.branch.type != s2_.early.type ||
                              mid.branch.ras != s2_.early.ras)));
    p.late = latePrediction();
    return p;
}

Bpu::Choice Bpu::latePrediction() const {
    const int first = s3_.takenWay;
    if (first < 0) return {s3_.sequential, 5, -1, valid3_ && s3_.middle.taken};
    auto b = s3_.ways[first].branch;
    b.taken = true;
    const bool ras = ctrl_.ras && b.ras == RasAction::Pop;
    const bool indirect = ctrl_.indirect && valid3_ && indirect_.meta().provided &&
                          b.type == BranchType::Indirect && !(unsigned(b.ras) & 1);
    unsigned source = 4;
    if (ras) { b.target = ras_.top(); source = 0; }
    else if (indirect) { b.target = indirect_.target(); source = 1; }
    else if (b.type == BranchType::Conditional) source = (s3_.useSc & (1u << first)) ? 2 : 3;
    const Pc earlier = s3_.middleOverride ? s3_.middle.target : s3_.early.target;
    const bool targetChanged = ras || indirect ? b.target != earlier :
        !s3_.middleOverride && ((b.target ^ earlier) & 0x3fffff);
    return {b, source, first, valid3_ && (first != s3_.middleWay || targetChanged)};
}

Bpu::EarlyMeta Bpu::earlyMeta() const {
    EarlyMeta m{};
    m.ahead = ahead_.prediction();
    m.aheadValid = ctrl_.ahead && ahead_.valid();
    m.history = path_.checkpoint();
    m.folds = path_.stage(1);
    auto& tr = m.microTage;
    const auto& p = microTage_.prediction();
    tr.index = p.index;
    tr.folds = p.folds;
    for (unsigned w = 0; w < 4; ++w) {
        const bool valid = m.aheadValid && (m.ahead.hits & (1u << w));
        tr.branch[w] = {p.pos[w], p.table[w], p.entries[p.table[w]].ctr,
                        valid && m.ahead.lines[w].type == 1 && microTage_.allowMeta(),
                        m.ahead.counters[w] >= 2, valid && p.hit[w], p.taken[w]};
    }
    return m;
}
} // namespace xs_bpu::cmodel
