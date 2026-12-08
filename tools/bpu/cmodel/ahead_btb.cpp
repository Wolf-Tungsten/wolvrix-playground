#include "ahead_btb.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {

AheadBtb::Line AheadBtb::Line::unpack(std::uint64_t data) {
    return {unsigned(data >> 31) & 0xffffff, unsigned(data >> 26) & 31,
            unsigned(data >> 24) & 3, unsigned(data >> 22) & 3,
            unsigned(data & 0x3fffff), bool(data >> 55)};
}
std::uint64_t AheadBtb::Line::pack() const {
    return (std::uint64_t(valid) << 55) | (std::uint64_t(tag) << 31)
           | (std::uint64_t(pos) << 26) | (type << 24) | (ras << 22) | target;
}

void AheadBtb::State::rematch(Pc newPc) {
    pc = newPc;
    hits = 0;
    for (unsigned w = 0; w < 4; ++w)
        if (lines[w].valid && lines[w].tag == (pc & 0xffffff)) hits |= 1u << w;
}
AheadBtb::State AheadBtb::readState() const {
    State s{};
    s.set = s1Set_;
    s.bank = s1Bank_;
    s.bankMask = s1Mask_;
    s.counters = counters_[s1Bank_][s1Set_];
    if (s1Mask_) {
        for (unsigned w = 0; w < 4; ++w) s.lines[w] = Line::unpack(ram_[2 * s1Bank_ + w / 2].response()[w % 2]);
    }
    return s;
}
std::array<unsigned, 4> AheadBtb::readPositions() const {
    std::array<unsigned, 4> out{};
    if (s1Mask_) {
        for (unsigned w = 0; w < 4; ++w) out[w] = Line::unpack(ram_[2 * s1Bank_ + w / 2].response()[w % 2]).pos;
    }
    return out;
}

void AheadBtb::advance(bool rising, bool rst, const Input& in) {
    if (rising) {
        const bool override = in.override2 || in.override3;
        const bool consume = s2Valid_ && in.fire.s1 && !override && !in.redirect;
        const bool fetch = in.enabled && in.fire.s0;
        const bool move = fetch && s1Valid_ && (consume || !s2Valid_ || override || in.redirect);
        const unsigned index = ((in.pc << 1) ^ (in.history & 15)) & 255;
        const unsigned readBank = index % 4;
        auto next = in.override3 ? replay_ : in.override2 ? s2_ : readState();
        next.rematch(override ? in.overridePc : in.next);

        TrainingWrite update{};
        const auto& meta = t1_.predicted;
        const auto& branch = t1_.final;
        if (t1_.valid) {
            update.valid = true;
            update.set = meta.set;
            update.bankMask = meta.bankMask;
            update.taken = branch.taken;
            update.line = {unsigned(t1_.pc & 0xffffff), branch.position, unsigned(branch.type),
                           unsigned(branch.ras), unsigned(branch.target & 0x3fffff), true};
            for (unsigned w = 0; w < 4; ++w) {
                const auto& predicted = meta.lines[w];
                if ((meta.hits & (1u << w)) && predicted.pos == branch.position &&
                    predicted.type == unsigned(branch.type) && predicted.ras == unsigned(branch.ras))
                    update.hits |= 1u << w;
            }
            update.allocate = !update.hits && branch.taken;
            update.correct = update.hits && branch.type == BranchType::Indirect &&
                meta.lines[std::countr_zero(update.hits)].target != update.line.target;
        }

        unsigned duplicate = 4;
        if (consume) {
            for (unsigned i = 0; i < 4; ++i) {
                if (!(s2_.hits & (1u << i))) continue;
                for (unsigned j = i + 1; j < 4; ++j) {
                    if ((s2_.hits & (1u << j)) && s2_.lines[i].pos == s2_.lines[j].pos) duplicate = i;
                }
            }
        }
        bool cleaned = false;
        for (unsigned b = 0; b < 4; ++b) {
            update.victim[b] = replacement_[b][update.set].victim();
            const bool read = fetch && b == readBank;
            const Write* pending = writes_[b].first();
            const bool drain = pending && !read && initialized();
            const bool trainThisBank = t1_.valid && ((meta.bankMask >> b) & 1);
            if (trainThisBank) {
                for (unsigned w = 0; w < 4; ++w) {
                    if (!((meta.hits >> w) & 1) || meta.lines[w].type != unsigned(BranchType::Conditional)) continue;
                    auto& ctr = counters_[b][meta.set][w];
                    if (!branch.taken || meta.lines[w].pos < branch.position) ctr -= ctr != 0;
                    else if (meta.lines[w].pos == branch.position) ctr = std::min(3u, ctr + 1);
                }
            }
            if (t2_.valid && ((t2_.bankMask >> b) & 1) && t2_.taken &&
                !(drain && pending->set == t2_.set)) {
                for (unsigned w = 0; w < 4; ++w)
                    if ((t2_.hits >> w) & 1) replacement_[b][t2_.set].touch(w);
            }
            if (drain) {
                replacement_[b][pending->set].touch(pending->way);
                if (pending->resetCounter) counters_[b][pending->set][pending->way] = 2;
            }
            for (unsigned pair = 0; pair < 2; ++pair) {
                auto n = 2 * b + pair;
                Ram::Access port{};
                port.read = read;
                port.readSet = index >> 2;
                port.write = pending && !read;
                if (port.write) {
                    port.writeSet = pending->set;
                    port.writeMask = pending->way / 2 == pair ? 1u << (pending->way % 2) : 0;
                    port.data.fill(pending->line.pack());
                }
                const auto& test = in.tests[n];
                const bool gate = test.forceClock || (test.normalClock &&
                    (init_ < 64 || ((in.lowReadMask >> b) & 1) || pending));
                ram_[n].advance(gate, rst, init_, port, test.bus);
            }
            Write write{};
            const Write* enqueue = nullptr;
            if (t2_.valid && ((t2_.bankMask >> b) & 1) && (t2_.allocate || t2_.correct)) {
                write = {t2_.set, t2_.allocate ? t2_.victim[b] : unsigned(std::countr_zero(t2_.hits)), t2_.line, t2_.allocate};
                enqueue = &write;
            } else if ((cleanBanks_ >> b) & 1) {
                enqueue = &clean_;
                cleaned = true;
            }
            if (!rst) writes_[b].update(drain, enqueue);
        }
        if (duplicate < 4) {
            clean_ = {s2_.set, duplicate, {}, true};
            cleanBanks_ = s2_.bankMask;
        } else if (cleaned) cleanBanks_ = 0;

        const bool replayValid = replayValid_;
        if (!in.enabled || in.redirect || in.override3) replayValid_ = false;
        else if (in.fire.s2) {
            replayValid_ = s2Valid_;
            replay_ = s2_;
        }
        if (!in.enabled || in.redirect) s2Valid_ = false;
        else if (in.override3) s2Valid_ = replayValid;
        else if (move && !in.override2) s2Valid_ = true;
        else if (consume) s2Valid_ = false;
        if (move || override) s2_ = next;
        if (!in.enabled) s1Valid_ = false;
        else if (fetch) s1Valid_ = true;
        else if (in.redirect || move) s1Valid_ = false;
        if (fetch) {
            s1Set_ = index >> 2;
            s1Bank_ = readBank;
            s1Mask_ = 1u << readBank;
        }
        t2_ = update;
        t1_ = in.train;
        t1_.valid &= in.enabled;
        if (init_ < 64) ++init_;
    }
    if (rst) {
        s1Valid_ = s2Valid_ = replayValid_ = false;
        s2_ = replay_ = {};
        t1_.valid = t2_.valid = false;
        init_ = cleanBanks_ = 0;
        writes_ = {};
        counters_ = {};
        replacement_ = {};
        for (auto& ram : ram_) ram.reset();
    }
}
} // namespace xs_bpu::cmodel
