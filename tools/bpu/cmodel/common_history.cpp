#include "common_history.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {
namespace {
bool backward(Pc cfi, Pc target) { return (cfi & 0xfffff) > (target & 0xfffff); }
unsigned loop(unsigned old, bool again) { return again ? std::min(255u, old + 1) : 0; }
}

CommonHistory::Entry CommonHistory::updated(Entry old, unsigned older, bool conditionalTaken,
                                            bool takenBackward, bool valid) {
    const unsigned shift = older + unsigned(conditionalTaken);
    return {((old.ghr << shift) | unsigned(conditionalTaken)) & 65535,
            ((old.backward << shift) | unsigned(conditionalTaken && takenBackward)) & 255, valid};
}

CommonHistory::Entry CommonHistory::resolve(const Input& in) const {
    if (!in.s3.prediction.taken) return updated(history_, count_, false, false, in.fire.s3);
    Entry result{};
    for (unsigned bits = in.firstTaken; bits; bits &= bits - 1) {
        const auto i = std::countr_zero(bits);
        auto candidate = updated(history_, older_[i], in.s3.prediction.type == BranchType::Conditional,
                                 backward_[i], true);
        result.ghr |= candidate.ghr;
        result.backward |= candidate.backward;
        result.valid = in.fire.s3;
    }
    return result;
}

CommonHistory::View CommonHistory::lookup(const Input& in) const {
    const auto& r = in.redirect;
    View next{};
    if (r.valid) next.history = {r.meta.ghr, r.meta.backward, false};
    else if (redirectLast_) next.history = redirected_;
    else if (in.s3.override) next.history = atDepth(recoveryDepth_);
    else if (in.s2.override) next.history = stages_[1];
    else if (in.fire.s0)
        next.history = in.fire.s3 && predictionDepth_ == 0 ? resolve(in) : atDepth(predictionDepth_);

    const auto advanceLoop = [&](unsigned stage, const Stage& s) {
        return loop(loops_[stage], s.prediction.taken && s.prediction.type == BranchType::Conditional
                    && backward(cfiPc(s.pc, s.prediction.position), s.prediction.target));
    };
    if (r.valid) next.imli = loop(r.imli, r.taken && r.conditional && backward(r.pc, r.target));
    else if (in.s3.override) next.imli = advanceLoop(3, in.s3);
    else if (in.s2.override) next.imli = advanceLoop(2, in.s2);
    else if (in.fire.s1) next.imli = loop(loops_[1], in.s1ImliTaken);
    else next.imli = loops_[0];
    return next;
}

void CommonHistory::advance(bool rising, bool reset, const Input& in) {
    if (rising) {
        const auto next = lookup(in);
        const auto latest = resolve(in);
        if (in.fire.s2) {
            stages_[3] = stages_[2];
            loops_[3] = loops_[2];
            unsigned positions = 0;
            hitMask_ = 0;
            for (unsigned i = 0; i < 10; ++i) {
                const auto bit = std::uint32_t{1} << in.positions[i];
                if ((in.condHits & (1u << i)) && !(positions & bit)) {
                    positions |= bit;
                    hitMask_ |= 1u << i;
                }
            }
            count_ = std::popcount(positions);
            for (unsigned i = 0; i < 10; ++i) {
                older_[i] = std::popcount(positions & ((std::uint32_t{1} << in.positions[i]) - 1));
                backward_[i] = backward(cfiPc(in.s2.pc, in.positions[i]), in.targets[i]);
            }
        }
        if (in.fire.s1) {
            stages_[2] = stages_[1];
            loops_[2] = loops_[1];
        }
        if (in.fire.s0) {
            stages_[1] = next.history;
            loops_[1] = next.imli;
        }
        loops_[0] = next.imli;
        const bool resolved = in.fire.s3 && !in.redirect.valid;
        if (resolved) {
            recent_[1] = recent_[0];
            recent_[0] = latest;
            recoveryDepth_ = std::min(2, recoveryDepth_ + 1);
        }
        if (in.redirect.valid) {
            recent_[0] = {in.redirect.meta.ghr, in.redirect.meta.backward, false};
            reservations_ = predictionDepth_ = recoveryDepth_ = 1;
        } else if (in.s3.override) {
            reservations_ = 1;
            predictionDepth_ = recoveryDepth_;
        } else {
            if (in.s2.override) {
                reservations_ = 2;
            } else {
                if (in.fire.s0 && reservations_ + predictionDepth_ == 3) --predictionDepth_;
                reservations_ += int(in.fire.s0) - int(resolved);
            }
            predictionDepth_ += int(resolved);
        }
        if (redirectLast_) {
            // A redirect flushed S3. Its repair writes the newest history,
            // even when another redirect installed a placeholder this edge.
            recent_[0] = redirected_;
            recent_[0].valid = true;
            history_ = stages_[1] = stages_[2] = redirected_;
        } else if (in.fire.s3) {
            history_ = latest;
        }
        const auto& r = in.redirect;
        if (r.valid) {
            unsigned count = 0;
            for (unsigned bits = r.hitMask; bits; bits &= bits - 1) {
                const auto i = std::countr_zero(bits);
                count += !r.taken || r.positions[i] < (r.pc & 15);
            }
            redirected_ = updated(r.meta, count, r.taken && r.conditional, backward(r.pc, r.target), false);
        }
        redirectLast_ = r.valid;
    }
    if (reset) {
        // The S1-S3 IMLI payloads and the selected hit candidates are unreset.
        const auto loopPayload = loops_;
        const auto hit = hitMask_, count = count_;
        const auto older = older_;
        const auto directions = backward_;
        *this = {};
        loops_ = loopPayload;
        loops_[0] = 0;
        hitMask_ = hit;
        count_ = count;
        older_ = older;
        backward_ = directions;
    }
}
} // namespace xs_bpu::cmodel
