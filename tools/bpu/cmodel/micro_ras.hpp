#pragma once

#include "prediction.hpp"

namespace xs_bpu::cmodel {

struct RasOperation {
    RasAction action{};
    Pc returnPc{};
    static RasOperation at(Pc pc, unsigned position, RasAction action) {
        return {action, (cfiPc(pc, position) + 1) & pcMask};
    }
};

struct ReturnTarget {
    Pc pc{};
    bool valid{};
};

// MicroRas.scala forwards pending calls in front of the main return stack.
// Only a known pending push can cancel a younger pop.
class MicroRas {
public:
    ReturnTarget target() const { return top_; }

    void advance(bool reset, const PipelineFire& fire, bool redirect,
                 bool override2, bool override3, RasOperation s1, RasOperation s2,
                 RasOperation s3, Pc stackTop) {
        if (reset) {
            *this = {};
            return;
        }

        const auto older = pending3_;
        const auto younger = override2 ? s2 : pending2_;
        if (redirect) {
            top_.valid = false;
        } else if (override3) {
            top_ = pendingTop(stackTop, {}, {}, s3, false);
        } else if (override2 || fire.s1) {
            top_ = pendingTop(stackTop, older, younger, override2 ? RasOperation{} : s1, redirectLast_);
        }

        if (override3 || redirect) {
            pending2_ = pending3_ = {};
        } else {
            if (fire.s2) pending3_ = younger;
            else if (fire.s3) pending3_ = {};
            if (override2) pending2_ = fire.s2 ? RasOperation{} : s2;
            else if (fire.s1) pending2_ = s1;
            else if (fire.s2) pending2_ = {};
        }
        redirectLast_ = redirect;
    }

private:
    // The main stack supplies one known value. Replay at most three younger
    // operations in program order. A pop below the known suffix makes the
    // next return unknown until a later push provides a new address.
    static ReturnTarget pendingTop(Pc mainTop, RasOperation oldest, RasOperation middle,
                                   RasOperation newest, bool afterRedirect) {
        std::array<Pc, 4> known{mainTop};
        unsigned depth = 1;
        bool changed = false;
        for (const auto op : {oldest, middle, newest}) {
            if (op.action == RasAction::Push) {
                known[depth++] = op.returnPc;
                changed = true;
            } else if (op.action == RasAction::Pop) {
                if (depth) --depth;
                changed = true;
            }
        }
        if (!depth || (afterRedirect && !changed)) {
            return {};
        }
        return {known[depth - 1], true};
    }

    ReturnTarget top_;
    RasOperation pending2_, pending3_;
    bool redirectLast_{};
};

} // namespace xs_bpu::cmodel
