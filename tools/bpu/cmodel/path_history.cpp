#include "path_history.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {
namespace {
constexpr unsigned mask(unsigned width) { return (1u << width) - 1; }

unsigned subtractTwo(unsigned ptr) {
    unsigned value = ptr & 1023;
    unsigned flag = ptr & 1024;
    if (value >= 2) return flag | (value - 2);
    return (flag ^ 1024) | (value + 530);
}
unsigned pathHash(Pc pc, Pc target) {
    return (((pc & 511) << 4) ^ (target >> 1)) & 32767;
}
}

PathHistory::Window PathHistory::current() const {
    return {(ptr_ + 1) & 1023u, pendingBits_, pendingWidth_};
}

unsigned PathHistory::bits(Window window, unsigned index, unsigned width) const {
    const unsigned first = window.start + index;
    unsigned result = 0;
    if (first < 2 * size) {
        const auto word = first / 64, shift = first % 64;
        std::uint64_t value = ring_[word] >> shift;
        if (width + shift > 64) value |= ring_[word + 1] << (64 - shift);
        result = unsigned(value) & mask(width);
    }
    if (index < window.lowWidth) {
        const unsigned overlap = mask(std::min(width, window.lowWidth - index));
        result = (result & ~overlap) | ((window.lowBits >> index) & overlap);
    }
    return result;
}

PathHistory::Checkpoint PathHistory::checkpoint() const {
    return {s1Ptr_, bits(current(), 0, 13)};
}

PathHistory::Folds PathHistory::fold(Window window) const {
    Folds result{};
    // Lengths grow within each fold width. A shorter history is a prefix
    // of every longer history in that width, including the checkpoint overlay.
    std::array<unsigned, 14> nextBit{}, prefix{};
    for (unsigned i = 0; i < geometry.size(); ++i) {
        const auto [length, width] = geometry[i];
        auto& begin = nextBit[width];
        auto& sum = prefix[width];
        while (begin + width <= length) {
            sum ^= bits(window, begin, width);
            begin += width;
        }
        const auto tail = length - begin;
        result[i] = sum ^ (tail ? bits(window, begin, tail) : 0);
    }
    return result;
}

PathHistory::Folds PathHistory::recover(Checkpoint point) const { return fold(window(point)); }

PathHistory::Oldest PathHistory::oldest(Window window) const {
    Oldest result{};
    unsigned previousLength = 0, previousTail = 0;
    for (unsigned i = 0; i < geometry.size(); ++i) {
        const auto [length, width] = geometry[i];
        if (length <= width) continue;
        if (length != previousLength) {
            previousLength = length;
            previousTail = bits(window, length - 2, 2);
        }
        result[i] = previousTail;
    }
    return result;
}

void PathHistory::shift(Folds& folds, const Oldest& oldest, unsigned hash) {
    for (unsigned i = 0; i < geometry.size(); ++i) {
        const auto [length, width] = geometry[i];
        unsigned value = folds[i];
        if (length > width) {
            // Remove the two discarded history bits before rotating the fold.
            for (unsigned k = 0; k < 2; ++k) {
                unsigned index = length - 2 + k;
                if (index < width) value &= ~(1u << index);
                else value ^= ((oldest[i] >> k) & 1u) << (index % width);
            }
            value = (value << 2) | (value >> (width - 2));
        } else {
            value <<= 2;
        }
        unsigned insert = hash & mask(std::min(15u, length));
        while (insert) {
            value ^= insert;
            insert >>= width;
        }
        folds[i] = value & mask(width);
    }
}

PathHistory::Folds PathHistory::shifted(unsigned stage) const {
    auto result = stageFolds_[stage];
    const auto tail = stage == 3 ? s3Oldest_ :
                      stage == 2 ? oldest(window(s2Checkpoint_)) : oldest(current());
    shift(result, tail, 0);
    return result;
}

PathHistory::Lookup PathHistory::lookup(Request request) const {
    const auto& branch = request.branch;
    Lookup out{};
    out.checkpoint = {ptr_, 0};
    if (request.source == Hold) {
        out.previous = stageFolds_[1];
        out.next = stageFolds_[0];
        return out;
    }
    const auto cp = request.source == S1 ? checkpoint() : branch.before;
    out.checkpoint = cp;
    out.previous = request.source == Redirect ? recover(cp) : stageFolds_[request.source];
    out.next = out.previous;
    if (branch.taken) {
        const unsigned hash = pathHash(branch.cfi, branch.target);
        out.checkpoint.ptr = subtractTwo(cp.ptr);
        out.checkpoint.low ^= hash >> 2;
        out.newBits = (out.checkpoint.low << 2) | (hash & 3);
        switch (request.source) {
        case S1: shift(out.next, oldest(current()), hash); break;
        case S2: shift(out.next, oldest(window(s2Checkpoint_)), hash); break;
        case S3: shift(out.next, s3Oldest_, hash); break;
        default: shift(out.next, oldest(window(cp)), hash); break;
        }
    } else {
        out.newBits = cp.low;
        // An ordinary untaken S1 prediction leaves the last S0 fold in place.
        if (request.source == S1) out.next = stageFolds_[0];
    }
    return out;
}

void PathHistory::write(unsigned ptr, unsigned width, unsigned data) {
    auto update = [&](unsigned first, unsigned count, unsigned value) {
        while (count) {
            unsigned shift = first % 64;
            unsigned n = std::min(count, 64 - shift);
            auto field = std::uint64_t(mask(n)) << shift;
            auto& word = ring_[first / 64];
            word = (word & ~field) | ((std::uint64_t(value) << shift) & field);
            first += n;
            count -= n;
            value >>= n;
        }
    };
    unsigned first = (ptr & 1023) + 1;
    if (first >= size) first -= size;
    const unsigned n = std::min(width, size - first);
    update(first, n, data);
    update(first + size, n, data);
    if (n < width) {
        update(0, width - n, data >> n);
        update(size, width - n, data >> n);
    }
}

void PathHistory::advance(bool reset, bool stall, PipelineFire fire,
                          const Request& request, const Lookup& lookup) {
    if (reset) {
        *this = {};
        return;
    }
    if (fire.s2) {
        stageFolds_[3] = stageFolds_[2];
        s3Oldest_ = oldest(window(s2Checkpoint_));
    }
    if (fire.s1) {
        stageFolds_[2] = stageFolds_[1];
        s2Checkpoint_ = checkpoint();
    }
    if (fire.s0) {
        stageFolds_[1] = lookup.next;
        s1Ptr_ = lookup.checkpoint.ptr;
    }
    if (!stall) stageFolds_[0] = lookup.next;

    const bool take = request.branch.taken;
    if (request.source == Redirect) {
        write(lookup.checkpoint.ptr, take ? 15 : 13, lookup.newBits);
    } else if (pendingWidth_) {
        write(ptr_, pendingWidth_, pendingBits_);
    }
    pendingWidth_ = 0;
    if (request.source == S2 || request.source == S3 || (request.source == S1 && take)) {
        pendingWidth_ = take ? 15 : 13;
        pendingBits_ = lookup.newBits;
    }
    ptr_ = lookup.checkpoint.ptr;
}
} // namespace xs_bpu::cmodel
