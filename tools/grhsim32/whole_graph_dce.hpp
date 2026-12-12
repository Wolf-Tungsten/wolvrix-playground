#pragma once

#include "core/grh.hpp"
#include "core/transform.hpp"
#include "transform/dead_code_elim.hpp"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace grhsim32
{

struct WholeGraphDceStats
{
    std::size_t opsBefore = 0;
    std::size_t opsAfter = 0;
    std::size_t regsBefore = 0;
    std::size_t regsAfter = 0;
    std::size_t regBitsBefore = 0;
    std::size_t regBitsAfter = 0;
    std::size_t memsBefore = 0;
    std::size_t memsAfter = 0;
    std::size_t prunedConcatOperands = 0;
    std::size_t iterations = 0;
};

inline void countWholeGraphState(const wolvrix::lib::grh::Design &design,
                                 std::size_t &ops,
                                 std::size_t &regs,
                                 std::size_t &regBits,
                                 std::size_t &mems)
{
    using wolvrix::lib::grh::OperationKind;
    ops = regs = regBits = mems = 0;
    for (const auto &[name, graph] : design.graphs())
    {
        (void)name;
        ops += graph->operations().size();
        for (const auto id : graph->operations())
        {
            const auto kind = graph->opKind(id);
            if (kind == OperationKind::kRegister)
            {
                ++regs;
                if (const auto *attr = graph->opAttr(id, "width"))
                {
                    if (const auto *width = std::get_if<std::int64_t>(attr); width && *width > 0)
                    {
                        regBits += static_cast<std::size_t>(*width);
                    }
                }
            }
            else if (kind == OperationKind::kMemory)
            {
                ++mems;
            }
        }
    }
}

namespace detail
{

// Backward bit-demand propagation through pure lane-wise ops (kSliceStatic, kConcat,
// same-width kAssign/kNot/kAnd/kOr/kXor/kMux). Replaces non-constant operands of kConcat
// whose entire bit range is provably undemanded with zero constants, severing dead lanes
// packed alongside live lanes (e.g. by CombLanePackPass) while leaving live lanes packed.
inline std::size_t pruneUndemandedConcatLanes(wolvrix::lib::grh::Graph &g)
{
    using namespace wolvrix::lib::grh;
    constexpr int kMaxTrackedBits = 4096;

    std::size_t maxValIdx = 0;
    for (const auto v : g.values())
    {
        if (v.valid() && static_cast<std::size_t>(v.index) >= maxValIdx)
        {
            maxValIdx = static_cast<std::size_t>(v.index) + 1;
        }
    }
    if (maxValIdx == 0)
    {
        return 0;
    }

    std::vector<std::uint8_t> allDem(maxValIdx, 0);
    std::vector<std::vector<std::uint64_t>> masks(maxValIdx);
    std::vector<std::uint8_t> inQ(maxValIdx, 0);
    std::deque<ValueId> q;

    auto ensureMask = [&](ValueId v) -> std::vector<std::uint64_t> & {
        auto &m = masks[v.index];
        if (m.empty())
        {
            const int w = g.valueWidth(v);
            m.assign(static_cast<std::size_t>((w + 63) / 64), 0ULL);
        }
        return m;
    };
    auto markAll = [&](ValueId v) {
        if (!v.valid() || v.index >= maxValIdx || allDem[v.index])
        {
            return;
        }
        allDem[v.index] = 1;
        masks[v.index].clear();
        masks[v.index].shrink_to_fit();
        if (!inQ[v.index])
        {
            inQ[v.index] = 1;
            q.push_back(v);
        }
    };
    auto markRange = [&](ValueId v, int lo, int hi) {
        if (!v.valid() || v.index >= maxValIdx || allDem[v.index])
        {
            return;
        }
        const int w = g.valueWidth(v);
        if (w <= 0 || w > kMaxTrackedBits || g.valueType(v) != ValueType::Logic)
        {
            markAll(v);
            return;
        }
        lo = std::max(0, lo);
        hi = std::min(w - 1, hi);
        if (lo > hi)
        {
            return;
        }
        if (lo == 0 && hi == w - 1)
        {
            markAll(v);
            return;
        }
        auto &m = ensureMask(v);
        bool changed = false;
        for (int b = lo; b <= hi;)
        {
            const int wi = b >> 6;
            const int bit = b & 63;
            const int end = std::min(hi, (wi << 6) + 63);
            const int cnt = end - b + 1;
            const std::uint64_t bits = (cnt == 64 ? ~0ULL : (((1ULL << cnt) - 1ULL) << bit));
            const std::uint64_t prev = m[static_cast<std::size_t>(wi)];
            m[static_cast<std::size_t>(wi)] |= bits;
            if (m[static_cast<std::size_t>(wi)] != prev)
            {
                changed = true;
            }
            b = end + 1;
        }
        if (changed && !inQ[v.index])
        {
            inQ[v.index] = 1;
            q.push_back(v);
        }
    };
    auto markMask = [&](ValueId dst, ValueId src) {
        if (!dst.valid() || dst.index >= maxValIdx || allDem[dst.index])
        {
            return;
        }
        if (allDem[src.index])
        {
            markAll(dst);
            return;
        }
        const int dw = g.valueWidth(dst);
        const int sw = g.valueWidth(src);
        if (dw != sw || dw <= 0 || dw > kMaxTrackedBits || g.valueType(dst) != ValueType::Logic)
        {
            markAll(dst);
            return;
        }
        const auto &sm = masks[src.index];
        if (sm.empty())
        {
            return;
        }
        auto &dm = ensureMask(dst);
        bool changed = false;
        for (std::size_t i = 0; i < sm.size(); ++i)
        {
            const std::uint64_t prev = dm[i];
            dm[i] |= sm[i];
            if (dm[i] != prev)
            {
                changed = true;
            }
        }
        if (changed && !inQ[dst.index])
        {
            inQ[dst.index] = 1;
            q.push_back(dst);
        }
    };
    auto anyBitInRange = [&](ValueId v, int lo, int hi) -> bool {
        if (v.index >= maxValIdx || allDem[v.index])
        {
            return true;
        }
        const auto &m = masks[v.index];
        if (m.empty())
        {
            return false;
        }
        for (int b = lo; b <= hi;)
        {
            const int wi = b >> 6;
            const int bit = b & 63;
            const int end = std::min(hi, (wi << 6) + 63);
            const int cnt = end - b + 1;
            const std::uint64_t bits = (cnt == 64 ? ~0ULL : (((1ULL << cnt) - 1ULL) << bit));
            if (m[static_cast<std::size_t>(wi)] & bits)
            {
                return true;
            }
            b = end + 1;
        }
        return false;
    };

    auto hasSideEffects = [&](OperationId opId) -> bool {
        if (const auto *attr = g.opAttr(opId, "hasSideEffects"))
        {
            const auto *flag = std::get_if<bool>(attr);
            if (!flag || *flag)
            {
                return true;
            }
        }
        return false;
    };

    auto isLaneWise = [&](OperationId opId) -> bool {
        if (hasSideEffects(opId))
        {
            return false;
        }
        const auto k = g.opKind(opId);
        const auto ops = g.opOperands(opId);
        const auto res = g.opResults(opId);
        if (res.size() != 1 || g.valueType(res[0]) != ValueType::Logic)
        {
            return false;
        }
        const int rw = g.valueWidth(res[0]);
        if (rw <= 0)
        {
            return false;
        }
        if (k == OperationKind::kSliceStatic)
        {
            return ops.size() == 1 && g.valueType(ops[0]) == ValueType::Logic;
        }
        if (k == OperationKind::kConcat)
        {
            int sumW = 0;
            for (const auto opv : ops)
            {
                if (g.valueType(opv) != ValueType::Logic || g.valueWidth(opv) <= 0)
                {
                    return false;
                }
                sumW += g.valueWidth(opv);
            }
            return !ops.empty() && sumW == rw;
        }
        if (k == OperationKind::kAssign || k == OperationKind::kNot)
        {
            return ops.size() == 1 && g.valueType(ops[0]) == ValueType::Logic && g.valueWidth(ops[0]) == rw;
        }
        if (k == OperationKind::kAnd || k == OperationKind::kOr || k == OperationKind::kXor)
        {
            return ops.size() == 2 &&
                   g.valueType(ops[0]) == ValueType::Logic && g.valueWidth(ops[0]) == rw &&
                   g.valueType(ops[1]) == ValueType::Logic && g.valueWidth(ops[1]) == rw;
        }
        if (k == OperationKind::kMux)
        {
            return ops.size() == 3 &&
                   g.valueType(ops[1]) == ValueType::Logic && g.valueWidth(ops[1]) == rw &&
                   g.valueType(ops[2]) == ValueType::Logic && g.valueWidth(ops[2]) == rw;
        }
        return false;
    };

    for (const auto &p : g.outputPorts())
    {
        markAll(p.value);
    }
    for (const auto &p : g.inoutPorts())
    {
        markAll(p.out);
        markAll(p.oe);
    }
    for (const auto id : g.operations())
    {
        if (!isLaneWise(id))
        {
            for (const auto opv : g.opOperands(id))
            {
                markAll(opv);
            }
        }
    }

    while (!q.empty())
    {
        const ValueId v = q.front();
        q.pop_front();
        inQ[v.index] = 0;
        const OperationId def = g.valueDef(v);
        if (!def.valid() || !isLaneWise(def))
        {
            continue;
        }
        const auto k = g.opKind(def);
        const auto ops = g.opOperands(def);
        if (k == OperationKind::kSliceStatic)
        {
            const auto *a0 = g.opAttr(def, "sliceStart");
            const auto *a1 = g.opAttr(def, "sliceEnd");
            const auto *pLo = a0 ? std::get_if<std::int64_t>(a0) : nullptr;
            const auto *pHi = a1 ? std::get_if<std::int64_t>(a1) : nullptr;
            const int srcW = g.valueWidth(ops[0]);
            const int dstW = g.valueWidth(v);
            if (!pLo || !pHi || *pLo < 0 || *pHi < *pLo || *pHi >= srcW || (*pHi - *pLo + 1) != dstW)
            {
                markAll(ops[0]);
                continue;
            }
            const int lo = static_cast<int>(*pLo);
            const int hi = static_cast<int>(*pHi);
            if (allDem[v.index])
            {
                markRange(ops[0], lo, hi);
            }
            else
            {
                const auto &m = masks[v.index];
                int runStart = -1;
                for (int b = 0; b < dstW; ++b)
                {
                    const bool on = ((m[static_cast<std::size_t>(b >> 6)] >> (b & 63)) & 1ULL) != 0;
                    if (on && runStart < 0)
                    {
                        runStart = b;
                    }
                    else if (!on && runStart >= 0)
                    {
                        markRange(ops[0], lo + runStart, lo + b - 1);
                        runStart = -1;
                    }
                }
                if (runStart >= 0)
                {
                    markRange(ops[0], lo + runStart, lo + dstW - 1);
                }
            }
        }
        else if (k == OperationKind::kAssign || k == OperationKind::kNot)
        {
            markMask(ops[0], v);
        }
        else if (k == OperationKind::kAnd || k == OperationKind::kOr || k == OperationKind::kXor)
        {
            markMask(ops[0], v);
            markMask(ops[1], v);
        }
        else if (k == OperationKind::kMux)
        {
            markAll(ops[0]);
            markMask(ops[1], v);
            markMask(ops[2], v);
        }
        else if (k == OperationKind::kConcat)
        {
            const int w = g.valueWidth(v);
            int curHi = w - 1;
            for (const auto opv : ops)
            {
                const int ow = g.valueWidth(opv);
                const int curLo = curHi - ow + 1;
                if (allDem[v.index] || w > kMaxTrackedBits || ow > kMaxTrackedBits)
                {
                    markAll(opv);
                }
                else if (anyBitInRange(v, curLo, curHi))
                {
                    const auto &m = masks[v.index];
                    int runStart = -1;
                    for (int b = 0; b < ow; ++b)
                    {
                        const int sb = curLo + b;
                        const bool on = ((m[static_cast<std::size_t>(sb >> 6)] >> (sb & 63)) & 1ULL) != 0;
                        if (on && runStart < 0)
                        {
                            runStart = b;
                        }
                        else if (!on && runStart >= 0)
                        {
                            markRange(opv, runStart, b - 1);
                            runStart = -1;
                        }
                    }
                    if (runStart >= 0)
                    {
                        markRange(opv, runStart, ow - 1);
                    }
                }
                curHi -= ow;
            }
        }
    }

    std::unordered_map<std::uint64_t, ValueId> zeroConstByKey;
    auto getZero = [&](int width, bool isSigned) -> ValueId {
        const std::uint64_t key = (static_cast<std::uint64_t>(width) << 1) | (isSigned ? 1ULL : 0ULL);
        if (const auto it = zeroConstByKey.find(key); it != zeroConstByKey.end())
        {
            return it->second;
        }
        const auto op = g.createOperation(OperationKind::kConstant);
        const auto val = g.createValue(width, isSigned);
        g.addResult(op, val);
        g.setAttr(op, "constValue", std::to_string(width) + "'d0");
        zeroConstByKey.emplace(key, val);
        return val;
    };

    std::vector<OperationId> concatOps;
    for (const auto id : g.operations())
    {
        if (g.opKind(id) == OperationKind::kConcat && isLaneWise(id))
        {
            concatOps.push_back(id);
        }
    }

    std::size_t prunedOperands = 0;
    for (const auto id : concatOps)
    {
        const auto res = g.opResults(id).front();
        if (res.index >= maxValIdx || allDem[res.index])
        {
            continue;
        }
        const int w = g.valueWidth(res);
        if (w <= 0 || w > kMaxTrackedBits)
        {
            continue;
        }
        const auto ops = g.opOperands(id);
        int curHi = w - 1;
        for (std::size_t oi = 0; oi < ops.size(); ++oi)
        {
            const ValueId opv = ops[oi];
            const int ow = g.valueWidth(opv);
            const int curLo = curHi - ow + 1;
            if (!anyBitInRange(res, curLo, curHi))
            {
                const OperationId def = g.valueDef(opv);
                if (!def.valid() || g.opKind(def) != OperationKind::kConstant)
                {
                    g.replaceOperand(id, oi, getZero(ow, g.getValue(opv).isSigned()));
                    ++prunedOperands;
                }
            }
            curHi -= ow;
        }
    }
    return prunedOperands;
}

} // namespace detail

inline WholeGraphDceStats applyWholeGraphDce(wolvrix::lib::grh::Design &design)
{
    using namespace wolvrix::lib;
    using namespace wolvrix::lib::transform;

    WholeGraphDceStats stats;
    countWholeGraphState(design, stats.opsBefore, stats.regsBefore, stats.regBitsBefore, stats.memsBefore);

    constexpr int kMaxIterations = 8;
    for (int iter = 0; iter < kMaxIterations; ++iter)
    {
        PassManager manager;
        SessionStore session;
        manager.options().session = &session;
        manager.options().keepDeclaredSymbols = false;
        manager.options().verbosity = PassVerbosity::Info;
        manager.options().logLevel = LogLevel::Info;
        manager.addPass(std::make_unique<DeadCodeElimPass>());

        PassDiagnostics diagnostics;
        const auto result = manager.run(design, diagnostics);
        for (const auto &message : diagnostics.messages())
        {
            std::cerr << message.message << '\n';
        }
        if (!result.success || diagnostics.hasError())
        {
            throw std::runtime_error("whole-graph dead-code elimination failed");
        }

        ++stats.iterations;
        std::size_t prunedThisIter = 0;
        for (const auto &[name, graph] : design.graphs())
        {
            (void)name;
            prunedThisIter += detail::pruneUndemandedConcatLanes(*graph);
        }
        stats.prunedConcatOperands += prunedThisIter;
        if (prunedThisIter == 0)
        {
            break;
        }
    }

    countWholeGraphState(design, stats.opsAfter, stats.regsAfter, stats.regBitsAfter, stats.memsAfter);
    std::cerr << "[whole-graph-dce] iters=" << stats.iterations
              << " pruned_concat_ops=" << stats.prunedConcatOperands
              << " ops=" << stats.opsBefore << "->" << stats.opsAfter
              << " (-" << (stats.opsBefore - stats.opsAfter) << ")"
              << " regs=" << stats.regsBefore << "->" << stats.regsAfter
              << " (-" << (stats.regsBefore - stats.regsAfter) << ")"
              << " reg_bits=" << stats.regBitsBefore << "->" << stats.regBitsAfter
              << " (-" << (stats.regBitsBefore - stats.regBitsAfter) << ")"
              << " mems=" << stats.memsBefore << "->" << stats.memsAfter
              << " (-" << (stats.memsBefore - stats.memsAfter) << ")\n"
              << std::flush;
    return stats;
}

} // namespace grhsim32
