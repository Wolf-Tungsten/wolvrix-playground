#include "ras.hpp"

namespace xs_bpu::cmodel {

void ReturnStack::advance(bool rising, bool reset, bool enabled, bool s3Valid, RasOperation predicted,
                          RasRedirect redirect, RasCommit commit) {
    if (rising) {
        const auto current = checkpoint();
        const bool recover = redirect_.valid && enabled
            && (!nearOverflow_ || before(redirect_.checkpoint.write, current.write));
        const auto saved = recover ? redirect_.checkpoint : current;
        const bool fire = s3Valid && enabled;
        const bool specPush = s3Valid && !nearOverflow_ && predicted.action == RasAction::Push;
        const bool specPop = s3Valid && !nearOverflow_ && predicted.action == RasAction::Pop;
        const bool redoPush = recover && redirect_.action == RasAction::Push;
        const bool redoPop = recover && redirect_.action == RasAction::Pop;
        const bool push = redoPush || (!recover && specPush);
        const bool pop = redoPop || (!recover && specPop);
        const auto addr = redoPush ? (redirect_.pc + 1) & pcMask : predicted.returnPc;
        const Entry oldTop = !recover && store_.forwards() ? static_cast<Entry>(store_.entry)
                                                      : lookup(saved.ssp, saved.read, saved.write);

        const bool samePc = addr == oldTop.pc;
        const SpecEntry newTop{{addr, samePc && oldTop.count < 7 ? (saved.count + 1) % 8 : 0},
                               saved.read};
        const bool forward = recover ? redoPush : (fire ? specPush : store_.forwards());
        if (forward) {
            publishedTop_ = redoPush || specPush ? newTop.pc : store_.entry.pc;
        } else if (pop) {
            const unsigned lowerSp = saved.count ? saved.ssp : (saved.ssp - 1) % 16;
            publishedTop_ = lookup(lowerSp, saved.next, saved.write).pc;
        } else if (!recover && store_.valid()) {
            publishedTop_ = store_.entry.pc;
        } else {
            publishedTop_ = lookup(saved.ssp, saved.read, saved.write).pc;
        }

        nearOverflow_ = distance(current.write, bottom_) > 30;
        cursor_ = saved;
        if (push) {
            cursor_.read = saved.write;
            cursor_.write = (saved.write + 1) % 64;
            if (samePc && saved.count < 7) {
                ++cursor_.count;
            } else {
                cursor_.ssp = (saved.ssp + 1) % 16;
                cursor_.count = 0;
            }
        } else if (pop) {
            if (inQueue(saved.read, saved.write)) cursor_.read = saved.next;
            if (saved.count) {
                --cursor_.count;
            } else {
                cursor_.ssp = (saved.ssp - 1) % 16;
                cursor_.count = lookup(cursor_.ssp, saved.next, saved.write).count;
            }
        }

        if (commit_.valid) {
            const auto old = committed_[commitSp_];
            const unsigned sp = commit_.ssp;
            if (commit_.action == RasAction::Push) {
                const Pc committedPc = queue_[commit_.write % 32].pc;
                if (old.count < 7 && old.pc == committedPc) {
                    commitSp_ = sp;
                    committed_[sp].count = old.count + 1;
                } else {
                    commitSp_ = (sp + 1) % 16;
                    committed_[commitSp_] = {committedPc, 0};
                }
            } else if (commit_.action == RasAction::Pop) {
                commitSp_ = old.count ? sp : (sp - 1) % 16;
                if (old.count) committed_[sp].count = old.count - 1;
            }
            if (commit_.action == RasAction::Push) bottom_ = commit_.write;
            else if (distance(commit_.write, bottom_) > 2) bottom_ = (commit_.write - 1) % 64;
        }
        if (store_.valid()) queue_[store_.at % 32] = store_.entry;
        // The buffered redirect can retain its call attribute when invalid.
        // The store address and link require fire or an accepted call recovery.
        if (fire || redirect_.action == RasAction::Push) {
            store_.entry.pc = newTop.pc;
            store_.entry.count = newTop.count;
        }
        if (fire || redoPush) {
            store_.entry.next = saved.read;
            store_.at = saved.write;
        }
        using Visibility = PendingStore::Visibility;
        if (redoPush || (!recover && fire && specPush)) store_.visibility = Visibility::Forwardable;
        else if (specPush) store_.visibility = Visibility::StoreOnly;
        else store_.visibility = Visibility::Empty;

        if (redirect.valid) redirect_ = redirect;
        redirect_.valid = redirect.valid;
        commit_ = commit;
        commit_.valid &= enabled;
    }
    if (reset) {
        // A disabled speculative push can reuse this payload after reset.
        committed_ = {};
        queue_ = {};
        cursor_ = {};
        cursor_.read = 63;
        bottom_ = commitSp_ = 0;
        nearOverflow_ = false;
        store_.visibility = PendingStore::Visibility::Empty;
        publishedTop_ = 0;
        redirect_.valid = commit_.valid = false;
    }
}

} // namespace xs_bpu::cmodel
