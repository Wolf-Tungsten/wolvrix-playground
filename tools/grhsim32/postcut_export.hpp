#pragma once

#include "arrival_context_cost.hpp"
#include "core/mux1h.hpp"
#include "postcut_model.hpp"
#include "postcut_pgo.hpp"
#include "state_hold_analysis.hpp"
#include "static_sparsity_prior.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <optional>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace postcut
{

struct PreScheduleAtomFacts
{
    std::vector<uint32_t> sinkCount;
    std::vector<uint32_t> dpicCalls;
    std::vector<uint32_t> dpicOperandBits;
    std::vector<uint32_t> dpicResultBits;
};

template <typename ExtractorT>
inline PreScheduleAtomFacts collectPreScheduleAtomFacts(const ExtractorT &extract)
{
    const uint32_t nAtoms = extract.model.atomCount;
    PreScheduleAtomFacts facts;
    facts.sinkCount.assign(nAtoms, 0u);
    facts.dpicCalls.assign(nAtoms, 0u);
    facts.dpicOperandBits.assign(nAtoms, 0u);
    facts.dpicResultBits.assign(nAtoms, 0u);

    for (const auto opId : extract.g.operations())
    {
        const NodeId node = extract.a.findNode(opId);
        if (node == kInvalidNode) continue;
        const auto kind = extract.g.opKind(opId);
        const bool isEffectResult = opProducesEffectResultFast(extract.g, opId);
        if (!stateWrite(kind) && !isEffectResult) continue;
        const auto &owners = extract.b.nodeToAscs[node];
        for (const uint32_t a : owners)
            ++facts.sinkCount.at(a);
        if (kind == OpKind::kDpicCall && isEffectResult)
        {
            const uint32_t owner = owners.at(0);
            ++facts.dpicCalls.at(owner);
            uint64_t opBits = 0, resBits = 0;
            for (const auto v : extract.g.opOperands(opId)) opBits += static_cast<uint64_t>(extract.g.valueWidth(v));
            for (const auto v : extract.g.opResults(opId)) resBits += static_cast<uint64_t>(extract.g.valueWidth(v));
            facts.dpicOperandBits.at(owner) += static_cast<uint32_t>(std::min<uint64_t>(opBits, UINT32_MAX));
            facts.dpicResultBits.at(owner) += static_cast<uint32_t>(std::min<uint64_t>(resBits, UINT32_MAX));
        }
    }
    return facts;
}

namespace detail_pre
{

using wolvrix::lib::grh::Graph;
using wolvrix::lib::grh::Operation;
using wolvrix::lib::grh::OperationId;
using wolvrix::lib::grh::OperationKind;
using wolvrix::lib::grh::ValueId;

struct VecHash
{
    std::size_t operator()(const std::vector<uint32_t> &v) const noexcept
    {
        std::size_t h = 0xcbf29ce484222325ULL ^ v.size();
        for (uint32_t x : v)
            h = (h ^ static_cast<std::size_t>(x)) * 0x100000001b3ULL;
        return h;
    }
};

template <typename T>
inline std::optional<T> getOpAttr(const Graph &graph, OperationId id, std::string_view key)
{
    for (const auto &kv : graph.opAttrs(id))
        if (kv.key == key && std::holds_alternative<T>(kv.value))
            return std::get<T>(kv.value);
    return std::nullopt;
}

inline uint64_t effWords(int32_t bits) noexcept
{
    const uint64_t w = (static_cast<uint64_t>(std::max<int32_t>(1, bits)) + 63ULL) / 64ULL;
    if (w <= 2ULL) return w;
    // Sub-linear SIMD / cache-line word scaling on x86-64 (-O3 -march=znver4):
    // prevents 512..2048-bit cold cache-line copies from masquerading as 32..64 scalar control gates.
    return 2ULL + (w - 2ULL + 3ULL) / 4ULL;
}

inline bool isConstValue(const Graph &graph, ValueId v)
{
    if (!v.valid() || graph.valueIsInput(v)) return false;
    const auto def = graph.valueDef(v);
    return def.valid() && graph.opKind(def) == OperationKind::kConstant;
}

inline std::optional<bool> constBit(const Graph &graph, ValueId v)
{
    if (!v.valid() || graph.valueWidth(v) != 1) return std::nullopt;
    const auto c = state_hold::parseConstant(graph, v);
    if (!c) return std::nullopt;
    return c->countOnes() != 0;
}

inline int32_t maxResultBits(const Graph &graph, OperationId id)
{
    int32_t m = 1;
    for (auto r : graph.opResults(id))
        if (r.valid()) m = std::max(m, graph.valueWidth(r));
    return m;
}

inline int32_t maxOperandBits(const Graph &graph, OperationId id)
{
    int32_t m = 1;
    for (auto u : graph.opOperands(id))
        if (u.valid()) m = std::max(m, graph.valueWidth(u));
    return m;
}

// Lowered C++ execution cost per active evaluation (pure static IR kind + width, zero symbol names).
inline std::pair<uint64_t, uint64_t> estimateOpUnits(const Graph &graph, OperationId id, bool isBankedWrite)
{
    if (isBankedWrite) return {0ULL, 0ULL};
    const auto kind = graph.opKind(id);
    const auto ops = graph.opOperands(id);
    const int32_t outBits = maxResultBits(graph, id);
    const int32_t inBits = maxOperandBits(graph, id);
    const uint64_t outW = effWords(outBits);
    const uint64_t inW = effWords(inBits);
    const uint64_t rawOutWords = (static_cast<uint64_t>(std::max<int32_t>(1, outBits)) + 63ULL) / 64ULL;

    using K = OperationKind;
    switch (kind)
    {
    case K::kConstant:
    case K::kRegister:
    case K::kLatch:
    case K::kMemory:
    case K::kDpicImport:
    case K::kAssign:
    case K::kRegisterReadPort:
    case K::kLatchReadPort:
    case K::kDpicCall:
    case K::kSystemTask:
        return {0ULL, 0ULL};

    case K::kAnd:
    case K::kOr:
    case K::kXor:
    case K::kXnor:
    case K::kNot:
    case K::kLogicNot:
    case K::kLogicAnd:
    case K::kLogicOr:
    case K::kSliceStatic:
    case K::kReplicate:
        return {outW, 1ULL};

    case K::kEq:
    case K::kNe:
    case K::kCaseEq:
    case K::kCaseNe:
    case K::kWildcardEq:
    case K::kWildcardNe:
    case K::kLt:
    case K::kLe:
    case K::kGt:
    case K::kGe:
        return {inW, 1ULL};

    case K::kAdd:
    case K::kSub:
        return {rawOutWords == 1ULL ? 1ULL : 2ULL * outW, 1ULL};

    case K::kMux:
        return {1ULL + outW, 1ULL};

    case K::kReduceAnd:
    case K::kReduceNand:
    case K::kReduceOr:
    case K::kReduceNor:
        return {1ULL + inW, 1ULL};

    case K::kReduceXor:
    case K::kReduceXnor:
    case K::kCountOnes:
    case K::kCountTrailingZeros:
    case K::kGrayDecode:
        return {2ULL * inW, 2ULL};

    case K::kConcat:
    {
        uint64_t dynOps = 0;
        for (auto u : ops)
            if (u.valid() && !isConstValue(graph, u)) ++dynOps;
        if (outBits <= 64)
            return {std::min<uint64_t>(8ULL, 1ULL + dynOps / 2ULL), 1ULL};
        return {outW + std::min<uint64_t>(8ULL, dynOps / 4ULL), 1ULL};
    }

    case K::kShl:
    case K::kLShr:
    case K::kAShr:
    {
        const bool constShift = (ops.size() >= 2 && isConstValue(graph, ops[1]));
        return {constShift ? outW : (2ULL + outW), 1ULL};
    }

    case K::kSliceDynamic:
    case K::kSliceArray:
    case K::kDecodeTable:
        // Runtime index calculation, bounds check, word select and variable funnel shift.
        return {3ULL + outW + inW / 2ULL, 2ULL};

    case K::kMemoryReadPort:
        return {3ULL + outW, 2ULL};

    case K::kMul:
        return {rawOutWords == 1ULL ? 3ULL : 4ULL * outW, 3ULL};
    case K::kDiv:
    case K::kMod:
        return {rawOutWords == 1ULL ? 8ULL : 12ULL * outW, 8ULL};

    case K::kRegisterWritePort:
    case K::kLatchWritePort:
    case K::kMemoryWritePort:
    {
        const bool mem = (kind == K::kMemoryWritePort);
        const std::size_t dataIdx = mem ? 2u : 1u;
        const int32_t dBits = (dataIdx < ops.size() && ops[dataIdx].valid()) ? graph.valueWidth(ops[dataIdx]) : 1;
        return {2ULL + effWords(dBits), 0ULL};
    }

    default:
        return {outW, 1ULL};
    }
}

class PreScheduleSparsity
{
    const Graph &graph;
    ValueId clock;
    bool np1bMode = false;
    bool foldCgMode = false;
    std::size_t maxValIdx = 1;
    std::size_t maxOpIdx = 1;

    struct WriteInfo
    {
        OperationId opId;
        std::string state;
        OperationKind readKind;
        bool isMemory = false;
        ValueId enable;
        ValueId cgGate;
        ValueId data;
        ValueId mask;
        uint32_t dataWidth = 1;
        int enConst = -1; // -1 dynamic, 0 false, 1 true
        bool maskZero = false;
        size_t stateIndex = 0;
    };

    std::vector<WriteInfo> writes;
    std::vector<uint8_t> zeroValues;

    bool isZero(ValueId value) const noexcept
    {
        return value.valid() && value.index < zeroValues.size() && zeroValues[value.index] != 0;
    }
    std::unordered_map<std::string, uint8_t> bankedStates;

    static double clamp01(double x) noexcept { return std::clamp(x, 0.0, 1.0); }
    static double clampProb(double x) noexcept
    {
        return std::clamp(x, static_sparsity::kMinSignalProb, 1.0 - static_sparsity::kMinSignalProb);
    }

    double getSigProb(ValueId v) const noexcept
    {
        return (v.valid() && v.index < maxValIdx) ? sigProbVal[v.index] : 0.5;
    }

    uint32_t effectiveEqBits(ValueId a, ValueId b) const
    {
        if (!a.valid() || !b.valid()) return 1u;
        const uint32_t w = static_cast<uint32_t>(std::max<int32_t>(1, graph.valueWidth(a)));
        auto checkMask = [&](ValueId side, ValueId other) -> std::optional<uint32_t> {
            if (!side.valid() || !other.valid() || !isConstValue(graph, other) || graph.valueIsInput(side))
                return std::nullopt;
            const auto def = graph.valueDef(side);
            if (!def.valid() || graph.opKind(def) != OperationKind::kAnd) return std::nullopt;
            const auto ops = graph.opOperands(def);
            if (ops.size() != 2) return std::nullopt;
            for (int idx = 0; idx < 2; ++idx)
            {
                if (const auto m = state_hold::parseConstant(graph, ops[idx]))
                {
                    const uint32_t ones = static_cast<uint32_t>(m->countOnes());
                    if (ones > 0 && ones < w) return ones;
                }
            }
            return std::nullopt;
        };
        if (auto k = checkMask(a, b)) return *k;
        if (auto k = checkMask(b, a)) return *k;
        return w;
    }

    double evalEqProb(ValueId a, ValueId b) const
    {
        if (!a.valid() || !b.valid()) return 0.5;
        if (graph.valueWidth(a) == 1 && graph.valueWidth(b) == 1)
        {
            const double pa = getSigProb(a), pb = getSigProb(b);
            return clamp01(pa * pb + (1.0 - pa) * (1.0 - pb));
        }
        if (isConstValue(graph, a) && isConstValue(graph, b))
        {
            const auto ca = state_hold::parseConstant(graph, a);
            const auto cb = state_hold::parseConstant(graph, b);
            if (ca && cb && ca->getBitWidth() == cb->getBitWidth())
                return (*ca == *cb) ? 1.0 : 0.0;
        }
        auto checkZeroConcat = [&](ValueId vec, ValueId zeroCand) -> std::optional<double> {
            if (!vec.valid() || !zeroCand.valid() || !isZero(zeroCand) ||
                graph.valueIsInput(vec))
                return std::nullopt;
            const auto def = graph.valueDef(vec);
            if (!def.valid() || graph.opKind(def) != OperationKind::kConcat) return std::nullopt;
            const auto ops = graph.opOperands(def);
            if (ops.size() > 32) return std::nullopt;
            double allZero = 1.0;
            for (auto lane : ops)
            {
                if (!lane.valid()) continue;
                if (graph.valueWidth(lane) == 1) allZero *= (1.0 - getSigProb(lane));
                else allZero *= std::pow(0.5, std::min<int32_t>(6, graph.valueWidth(lane)));
            }
            return clampProb(allZero);
        };
        if (auto p = checkZeroConcat(a, b)) return *p;
        if (auto p = checkZeroConcat(b, a)) return *p;
        const uint32_t k = std::min<uint32_t>(6u, effectiveEqBits(a, b));
        return std::ldexp(1.0, -static_cast<int>(k));
    }

    double evalUnsignedBoundProb(ValueId lhs, ValueId rhs, bool strictLt) const
    {
        if (!lhs.valid() || !rhs.valid()) return 0.5;
        const int32_t w = graph.valueWidth(lhs);
        if (w <= 0 || w > 20) return 0.5;
        const double denom = std::ldexp(1.0, w);
        if (const auto cRhs = state_hold::parseConstant(graph, rhs); cRhs && !isConstValue(graph, lhs))
            if (auto v = cRhs->as<uint64_t>())
                return clampProb((strictLt ? static_cast<double>(*v) : static_cast<double>(*v) + 1.0) / denom);
        if (const auto cLhs = state_hold::parseConstant(graph, lhs); cLhs && !isConstValue(graph, rhs))
            if (auto v = cLhs->as<uint64_t>())
                return clampProb((strictLt ? (denom - 1.0 - static_cast<double>(*v)) : (denom - static_cast<double>(*v))) / denom);
        return 0.5;
    }

    double eval1BitOpProb(OperationId def, ValueId resVal, OperationKind kind, std::span<const ValueId> ops) const
    {
        if (kind == OperationKind::kConstant)
        {
            if (const auto cb = constBit(graph, resVal)) return *cb ? 1.0 : 0.0;
        }
        using K = OperationKind;
        switch (kind)
        {
        case K::kRegisterReadPort:
        case K::kLatchReadPort:
        {
            const auto sym = getOpAttr<std::string>(graph, def, kind == K::kLatchReadPort ? "latchSymbol" : "regSymbol");
            return (sym && stateOneProb.contains(*sym)) ? stateOneProb.at(*sym) : 0.35;
        }
        case K::kMemoryReadPort: return 0.35;
        case K::kAssign: return (ops.size() == 1) ? getSigProb(ops[0]) : 0.5;
        case K::kNot:
        case K::kLogicNot: return (ops.size() == 1) ? (1.0 - getSigProb(ops[0])) : 0.5;
        case K::kAnd:
        case K::kLogicAnd: return (ops.size() == 2) ? clampProb(getSigProb(ops[0]) * getSigProb(ops[1])) : 0.5;
        case K::kOr:
        case K::kLogicOr:
            return (ops.size() == 2) ? clampProb(1.0 - (1.0 - getSigProb(ops[0])) * (1.0 - getSigProb(ops[1]))) : 0.5;
        case K::kXor:
            if (ops.size() == 2)
            {
                const double a = getSigProb(ops[0]), b = getSigProb(ops[1]);
                return clampProb(a * (1.0 - b) + (1.0 - a) * b);
            }
            return 0.5;
        case K::kXnor:
            if (ops.size() == 2)
            {
                const double a = getSigProb(ops[0]), b = getSigProb(ops[1]);
                return clampProb(a * b + (1.0 - a) * (1.0 - b));
            }
            return 0.5;
        case K::kMux:
            if (ops.size() == 3)
            {
                const double s = getSigProb(ops[0]);
                return clamp01(s * getSigProb(ops[1]) + (1.0 - s) * getSigProb(ops[2]));
            }
            return 0.5;
        case K::kEq:
        case K::kCaseEq:
        case K::kWildcardEq: return (ops.size() == 2) ? evalEqProb(ops[0], ops[1]) : 0.5;
        case K::kNe:
        case K::kCaseNe:
        case K::kWildcardNe: return (ops.size() == 2) ? (1.0 - evalEqProb(ops[0], ops[1])) : 0.5;
        case K::kLt: return (ops.size() == 2 && ops[0].valid() && !graph.valueSigned(ops[0])) ? evalUnsignedBoundProb(ops[0], ops[1], true) : 0.5;
        case K::kLe: return (ops.size() == 2 && ops[0].valid() && !graph.valueSigned(ops[0])) ? evalUnsignedBoundProb(ops[0], ops[1], false) : 0.5;
        case K::kGt: return (ops.size() == 2 && ops[0].valid() && !graph.valueSigned(ops[0])) ? evalUnsignedBoundProb(ops[1], ops[0], true) : 0.5;
        case K::kGe: return (ops.size() == 2 && ops[0].valid() && !graph.valueSigned(ops[0])) ? evalUnsignedBoundProb(ops[1], ops[0], false) : 0.5;
        case K::kReduceAnd:
        case K::kReduceNand:
            if (ops.size() == 1 && ops[0].valid())
            {
                const uint32_t k = std::min<uint32_t>(6u, std::max<int32_t>(1, graph.valueWidth(ops[0])));
                const double p = std::ldexp(1.0, -static_cast<int>(k));
                return (kind == K::kReduceNand) ? (1.0 - p) : p;
            }
            return 0.5;
        case K::kReduceOr:
        case K::kReduceNor:
            if (ops.size() == 1 && ops[0].valid())
            {
                const auto srcDef = graph.valueIsInput(ops[0]) ? OperationId::invalid() : graph.valueDef(ops[0]);
                if (srcDef.valid() && graph.opKind(srcDef) == K::kConcat)
                {
                    const auto lanes = graph.opOperands(srcDef);
                    if (lanes.size() <= 64)
                    {
                        double prodZero = 1.0;
                        for (auto lane : lanes)
                        {
                            if (!lane.valid()) continue;
                            if (graph.valueWidth(lane) == 1) prodZero *= (1.0 - getSigProb(lane));
                            else prodZero *= std::ldexp(1.0, -static_cast<int>(std::min<int32_t>(6, std::max<int32_t>(1, graph.valueWidth(lane)))));
                        }
                        const double pOr = clampProb(1.0 - prodZero);
                        return (kind == K::kReduceNor) ? clampProb(1.0 - pOr) : pOr;
                    }
                }
                const uint32_t k = std::min<uint32_t>(6u, std::max<int32_t>(1, graph.valueWidth(ops[0])));
                const double pOr = 1.0 - std::ldexp(1.0, -static_cast<int>(k));
                return (kind == K::kReduceNor) ? clampProb(1.0 - pOr) : pOr;
            }
            return 0.5;
        case K::kSliceStatic:
            if (ops.size() == 1 && ops[0].valid())
            {
                const auto lo = getOpAttr<int64_t>(graph, def, "sliceStart");
                const auto srcDef = graph.valueIsInput(ops[0]) ? OperationId::invalid() : graph.valueDef(ops[0]);
                if (lo && *lo >= 0 && srcDef.valid() && graph.opKind(srcDef) == K::kConcat)
                {
                    const auto lanes = graph.opOperands(srcDef);
                    int64_t cur = 0;
                    for (std::size_t i = lanes.size(); i > 0; --i)
                    {
                        if (!lanes[i - 1].valid()) break;
                        const int64_t lw = graph.valueWidth(lanes[i - 1]);
                        if (*lo >= cur && *lo < cur + lw)
                        {
                            if (lw == 1) return getSigProb(lanes[i - 1]);
                            break;
                        }
                        cur += lw;
                    }
                }
            }
            return 0.35;
        default:
            return 0.35;
        }
    }

    std::optional<double> extractMaskNonZeroProb(ValueId m, unsigned depth = 0) const
    {
        if (depth > 8 || !m.valid()) return std::nullopt;
        if (isZero(m)) return 0.0;
        if (graph.valueWidth(m) == 1) return getSigProb(m);
        if (graph.valueIsInput(m)) return std::nullopt;
        const auto def = graph.valueDef(m);
        if (!def.valid()) return std::nullopt;
        const auto kind = graph.opKind(def);
        const auto ops = graph.opOperands(def);
        using K = OperationKind;
        if ((kind == K::kAssign || kind == K::kReplicate) && ops.size() == 1)
            return extractMaskNonZeroProb(ops[0], depth + 1);
        if (kind == K::kNot && ops.size() == 1)
        {
            if (const auto allOnes = extractMaskAllOnesProb(ops[0], depth + 1))
                return clamp01(1.0 - *allOnes);
            return std::nullopt;
        }
        if (kind == K::kSub && ops.size() == 2 && isZero(ops[0]))
            return extractMaskNonZeroProb(ops[1], depth + 1);
        if (kind == K::kConcat && !ops.empty() && ops.size() <= 64)
        {
            std::vector<std::pair<uint32_t, double>> distinctLanes;
            for (auto lane : ops)
            {
                if (!lane.valid() || isZero(lane)) continue;
                const auto lp = extractMaskNonZeroProb(lane, depth + 1);
                if (!lp) return std::nullopt;
                bool seen = false;
                for (const auto &[idx, _] : distinctLanes)
                    if (idx == lane.index) { seen = true; break; }
                if (!seen) distinctLanes.emplace_back(lane.index, *lp);
                if (distinctLanes.size() > 16) return std::nullopt;
            }
            double sumP = 0.0;
            for (const auto &[_, lp] : distinctLanes) sumP += lp;
            return clamp01(sumP);
        }
        return std::nullopt;
    }

    std::optional<double> extractMaskAllOnesProb(ValueId m, unsigned depth = 0) const
    {
        if (depth > 8 || !m.valid()) return std::nullopt;
        if (graph.valueWidth(m) == 1) return getSigProb(m);
        if (graph.valueIsInput(m)) return std::nullopt;
        const auto def = graph.valueDef(m);
        if (!def.valid()) return std::nullopt;
        const auto kind = graph.opKind(def);
        const auto ops = graph.opOperands(def);
        using K = OperationKind;
        if ((kind == K::kAssign || kind == K::kReplicate) && ops.size() == 1)
            return extractMaskAllOnesProb(ops[0], depth + 1);
        if (kind == K::kNot && ops.size() == 1)
        {
            if (const auto nz = extractMaskNonZeroProb(ops[0], depth + 1))
                return clamp01(1.0 - *nz);
            return std::nullopt;
        }
        if (kind == K::kConcat && !ops.empty() && ops.size() <= 64)
        {
            const uint32_t firstIdx = ops[0].index;
            for (auto lane : ops)
                if (!lane.valid() || lane.index != firstIdx) return std::nullopt;
            return extractMaskAllOnesProb(ops[0], depth + 1);
        }
        return std::nullopt;
    }

    bool isSelfHoldSlice(const std::string &state, OperationKind readKind, uint32_t regW,
                         ValueId v, uint32_t vLo, uint32_t stLo, uint32_t spanW, unsigned depth = 0) const
    {
        if (depth > 16 || !v.valid() || spanW == 0 || graph.valueIsInput(v)) return false;
        const auto vw = static_cast<uint32_t>(graph.valueWidth(v));
        if (vLo + spanW > vw || stLo + spanW > regW) return false;
        const auto id = graph.valueDef(v);
        if (!id.valid()) return false;
        const auto kind = graph.opKind(id);
        const auto ops = graph.opOperands(id);
        using K = OperationKind;
        if (kind == readKind)
        {
            const auto a = getOpAttr<std::string>(graph, id, readKind == K::kRegisterReadPort ? "regSymbol" : "latchSymbol");
            return a && *a == state && vw == regW && vLo == stLo;
        }
        if (kind == K::kAssign && ops.size() == 1)
            return isSelfHoldSlice(state, readKind, regW, ops[0], vLo, stLo, spanW, depth + 1);
        if (kind == K::kSliceStatic && ops.size() == 1)
        {
            const auto lo = getOpAttr<int64_t>(graph, id, "sliceStart");
            const auto hi = getOpAttr<int64_t>(graph, id, "sliceEnd");
            if (lo && hi && *lo >= 0 && *hi >= *lo && static_cast<uint32_t>(*hi - *lo + 1) == vw)
                return isSelfHoldSlice(state, readKind, regW, ops[0], static_cast<uint32_t>(*lo) + vLo, stLo, spanW, depth + 1);
        }
            return false;
    }

    bool hasAnySelfHoldImpl(const std::string &state, OperationKind readKind, uint32_t regW,
                            ValueId v, uint32_t vLo, uint32_t stLo, uint32_t spanW,
                            std::unordered_set<uint64_t> &visited, unsigned depth) const
    {
        if (depth > 16 || !v.valid() || spanW == 0 || graph.valueIsInput(v)) return false;
        const uint64_t key = (static_cast<uint64_t>(v.index) << 32) ^ (static_cast<uint64_t>(vLo) << 16) ^ stLo;
        if (!visited.insert(key).second) return false;
        if (isSelfHoldSlice(state, readKind, regW, v, vLo, stLo, spanW, 0)) return true;
        const auto vw = static_cast<uint32_t>(graph.valueWidth(v));
        if (vLo + spanW > vw || stLo + spanW > regW) return false;
        const auto id = graph.valueDef(v);
        if (!id.valid()) return false;
        const auto kind = graph.opKind(id);
        const auto ops = graph.opOperands(id);
        using K = OperationKind;
        if (kind == K::kAssign && ops.size() == 1)
            return hasAnySelfHoldImpl(state, readKind, regW, ops[0], vLo, stLo, spanW, visited, depth + 1);
        if (kind == K::kSliceStatic && ops.size() == 1)
        {
            const auto lo = getOpAttr<int64_t>(graph, id, "sliceStart");
            const auto hi = getOpAttr<int64_t>(graph, id, "sliceEnd");
            if (lo && hi && *lo >= 0 && *hi >= *lo && static_cast<uint32_t>(*hi - *lo + 1) == vw)
                return hasAnySelfHoldImpl(state, readKind, regW, ops[0], static_cast<uint32_t>(*lo) + vLo, stLo, spanW, visited, depth + 1);
        }
        if (kind == K::kMux && ops.size() == 3)
            return hasAnySelfHoldImpl(state, readKind, regW, ops[1], vLo, stLo, spanW, visited, depth + 1) ||
                   hasAnySelfHoldImpl(state, readKind, regW, ops[2], vLo, stLo, spanW, visited, depth + 1);
        if (kind == K::kOr && ops.size() == 2)
        {
            for (int arm = 0; arm < 2; ++arm)
            {
                if (!ops[arm].valid() || graph.valueIsInput(ops[arm])) continue;
                const auto aDef = graph.valueDef(ops[arm]);
                if (aDef.valid() && graph.opKind(aDef) == K::kAnd)
                {
                    const auto aOps = graph.opOperands(aDef);
                    if (aOps.size() == 2 &&
                        (hasAnySelfHoldImpl(state, readKind, regW, aOps[0], vLo, stLo, spanW, visited, depth + 1) ||
                         hasAnySelfHoldImpl(state, readKind, regW, aOps[1], vLo, stLo, spanW, visited, depth + 1)))
                        return true;
                }
            }
        }
        if (kind == K::kConcat && !ops.empty() && ops.size() <= 64)
        {
            uint32_t curLo = 0;
            const uint32_t reqHi = vLo + spanW;
            for (std::size_t i = ops.size(); i > 0; --i)
            {
                if (!ops[i - 1].valid()) return false;
                const uint32_t lw = static_cast<uint32_t>(graph.valueWidth(ops[i - 1]));
                const uint32_t curHi = curLo + lw;
                const uint32_t ovLo = std::max(curLo, vLo);
                const uint32_t ovHi = std::min(curHi, reqHi);
                if (ovLo < ovHi &&
                    hasAnySelfHoldImpl(state, readKind, regW, ops[i - 1], ovLo - curLo, stLo + (ovLo - vLo), ovHi - ovLo, visited, depth + 1))
                    return true;
                curLo = curHi;
            }
        }
        return false;
    }

    bool hasAnySelfHold(const std::string &state, OperationKind readKind, uint32_t regW,
                        ValueId v, uint32_t vLo, uint32_t stLo, uint32_t spanW) const
    {
        std::unordered_set<uint64_t> visited;
        return hasAnySelfHoldImpl(state, readKind, regW, v, vLo, stLo, spanW, visited, 0u);
    }

    double estimateExpectedFlipGivenEnable(const std::string &state, OperationKind readKind, uint32_t regW,
                                           ValueId v, uint32_t vLo, uint32_t stLo, uint32_t spanW, unsigned depth = 0) const
    {
        if (!v.valid() || spanW == 0) return 0.0;
        const auto vw = static_cast<uint32_t>(graph.valueWidth(v));
        if (vLo + spanW > vw || stLo + spanW > regW) return 0.5;
        if (isSelfHoldSlice(state, readKind, regW, v, vLo, stLo, spanW, 0)) return 0.0;
        if (const auto cb = constBit(graph, v); cb && regW == 1)
        {
            if (depth == 0) return 0.0;
            const double p1 = stateOneProb.contains(state) ? stateOneProb.at(state) : 0.35;
            return clamp01(std::abs((*cb ? 1.0 : 0.0) - p1));
        }
        if (isConstValue(graph, v)) return (depth == 0) ? 0.0 : 0.5;
        if (depth > 16 || graph.valueIsInput(v))
            return (v.index < maxValIdx) ? std::clamp(valTau[v.index], static_sparsity::kMinSignalProb, 1.0) : 0.35;

        const auto id = graph.valueDef(v);
        if (!id.valid()) return 0.35;
        const auto kind = graph.opKind(id);
        const auto ops = graph.opOperands(id);
        using K = OperationKind;
        if (kind == K::kAssign && ops.size() == 1)
            return estimateExpectedFlipGivenEnable(state, readKind, regW, ops[0], vLo, stLo, spanW, depth + 1);
        if (kind == K::kSliceStatic && ops.size() == 1)
        {
            const auto lo = getOpAttr<int64_t>(graph, id, "sliceStart");
            const auto hi = getOpAttr<int64_t>(graph, id, "sliceEnd");
            if (lo && hi && *lo >= 0 && *hi >= *lo && static_cast<uint32_t>(*hi - *lo + 1) == vw)
                return estimateExpectedFlipGivenEnable(state, readKind, regW, ops[0],
                                                       static_cast<uint32_t>(*lo) + vLo, stLo, spanW, depth + 1);
        }
        if (kind == K::kMux && ops.size() == 3)
        {
            const double ps = (ops[0].valid() && graph.valueWidth(ops[0]) == 1) ? getSigProb(ops[0]) : 0.5;
            const double ft = estimateExpectedFlipGivenEnable(state, readKind, regW, ops[1], vLo, stLo, spanW, depth + 1);
            const double ff = estimateExpectedFlipGivenEnable(state, readKind, regW, ops[2], vLo, stLo, spanW, depth + 1);
            return clamp01(ps * ft + (1.0 - ps) * ff);
        }
        if (kind == K::kConcat && !ops.empty() && ops.size() <= 64)
        {
            uint32_t curLo = 0;
            double maxLaneFlip = 0.0;
            const uint32_t reqHi = vLo + spanW;
            for (std::size_t i = ops.size(); i > 0; --i)
            {
                if (!ops[i - 1].valid()) return std::clamp(valTau[v.index], static_sparsity::kMinSignalProb, 1.0);
                const uint32_t lw = static_cast<uint32_t>(graph.valueWidth(ops[i - 1]));
                const uint32_t curHi = curLo + lw;
                const uint32_t ovLo = std::max(curLo, vLo);
                const uint32_t ovHi = std::min(curHi, reqHi);
                if (ovLo < ovHi)
                {
                    maxLaneFlip = std::max(maxLaneFlip,
                        estimateExpectedFlipGivenEnable(state, readKind, regW, ops[i - 1],
                                                        ovLo - curLo, stLo + (ovLo - vLo), ovHi - ovLo, depth + 1));
                }
                curLo = curHi;
            }
            return clamp01(maxLaneFlip);
        }
        if (kind == K::kOr && ops.size() == 2)
        {
            auto checkMaskArm = [&](ValueId holdArm, ValueId writeArm) -> std::optional<double> {
                if (!holdArm.valid() || graph.valueIsInput(holdArm)) return std::nullopt;
                const auto hDef = graph.valueDef(holdArm);
                if (!hDef.valid() || graph.opKind(hDef) != K::kAnd) return std::nullopt;
                const auto aOps = graph.opOperands(hDef);
                if (aOps.size() != 2) return std::nullopt;
                ValueId keepMask = ValueId::invalid();
                if (isSelfHoldSlice(state, readKind, regW, aOps[0], vLo, stLo, spanW)) keepMask = aOps[1];
                else if (isSelfHoldSlice(state, readKind, regW, aOps[1], vLo, stLo, spanW)) keepMask = aOps[0];
                if (!keepMask.valid()) return std::nullopt;
                double pWrite = (keepMask.index < maxValIdx) ? valTau[keepMask.index] : 0.35;
                if (const auto allOnes = extractMaskAllOnesProb(keepMask))
                    pWrite = clamp01(1.0 - *allOnes);
                double dTau = (writeArm.valid() && writeArm.index < maxValIdx)
                    ? std::clamp(valTau[writeArm.index], static_sparsity::kMinSignalProb, 1.0) : 0.5;
                if (writeArm.valid() && !graph.valueIsInput(writeArm))
                {
                    const auto wDef = graph.valueDef(writeArm);
                    if (wDef.valid() && graph.opKind(wDef) == K::kAnd)
                    {
                        const auto wOps = graph.opOperands(wDef);
                        if (wOps.size() == 2)
                        {
                            const bool m0 = extractMaskNonZeroProb(wOps[0]).has_value();
                            const bool m1 = extractMaskNonZeroProb(wOps[1]).has_value();
                            if (m0 && !m1 && wOps[1].index < maxValIdx)
                                dTau = std::clamp(valTau[wOps[1].index], static_sparsity::kMinSignalProb, 1.0);
                            else if (m1 && !m0 && wOps[0].index < maxValIdx)
                                dTau = std::clamp(valTau[wOps[0].index], static_sparsity::kMinSignalProb, 1.0);
                        }
                    }
                }
                return clamp01(pWrite * dTau);
            };
            if (const auto f0 = checkMaskArm(ops[0], ops[1])) return *f0;
            if (const auto f1 = checkMaskArm(ops[1], ops[0])) return *f1;
        }
        return (v.index < maxValIdx) ? std::clamp(valTau[v.index], static_sparsity::kMinSignalProb, 1.0) : 0.35;
    }

    // Evaluates BOTH (wire transition rate valTau, gate-attenuated cone ceiling coneTau).
    // Crucially, PLA OR/Concat/Xor trees recover their union activity up to coneTau instead of collapsing to 1/32!
    std::pair<double, double> evalOpTauAndCone(OperationId id, OperationKind kind,
                                               std::span<const ValueId> ops,
                                               std::span<const ValueId> results) const
    {
        using K = OperationKind;
        switch (kind)
        {
        case K::kConstant:
        case K::kRegister:
        case K::kLatch:
        case K::kMemory:
        case K::kDpicImport:
            return {0.0, 0.0};
        case K::kRegisterReadPort:
        case K::kLatchReadPort:
        case K::kMemoryReadPort:
        {
            const char *key = kind == K::kMemoryReadPort ? "memSymbol"
                            : kind == K::kLatchReadPort ? "latchSymbol" : "regSymbol";
            const auto sym = getOpAttr<std::string>(graph, id, key);
            if (sym && bankedStates.contains(*sym)) return {0.0, 0.0};
            const double st = (sym && stateTau.contains(*sym)) ? stateTau.at(*sym) : 0.25;
            if (kind == K::kMemoryReadPort)
            {
                double maxAddrT = 0.0, maxAddrC = 0.0;
                for (auto u : ops)
                {
                    if (u.valid() && u.index < maxValIdx)
                    {
                        maxAddrT = std::max(maxAddrT, valTau[u.index]);
                        maxAddrC = std::max(maxAddrC, coneTau[u.index]);
                    }
                }
                return {clamp01(std::max(maxAddrT, st * 0.25)), clamp01(std::max(maxAddrC, st * 0.25))};
            }
            return {st, st};
        }
        case K::kAssign:
        case K::kReplicate:
            if (ops.size() == 1 && ops[0].valid() && ops[0].index < maxValIdx)
                return {valTau[ops[0].index], coneTau[ops[0].index]};
            return {0.0, 0.0};
        case K::kAnd:
            if (ops.size() == 2 && ops[0].valid() && ops[1].valid())
            {
                if (isZero(ops[0]) || isZero(ops[1]))
                    return {0.0, 0.0};
                double rawT = std::max(valTau[ops[0].index], valTau[ops[1].index]);
                double rawC = std::max(coneTau[ops[0].index], coneTau[ops[1].index]);
                if (const auto pm0 = extractMaskNonZeroProb(ops[0]))
                {
                    rawT = std::min({rawT, 1.0 - (1.0 - *pm0) * (1.0 - *pm0), valTau[ops[0].index] + (*pm0) * valTau[ops[1].index]});
                    rawC = std::min({rawC, 1.0 - (1.0 - *pm0) * (1.0 - *pm0), valTau[ops[0].index] + (*pm0) * coneTau[ops[1].index]});
                }
                if (const auto pm1 = extractMaskNonZeroProb(ops[1]))
                {
                    rawT = std::min({rawT, 1.0 - (1.0 - *pm1) * (1.0 - *pm1), valTau[ops[1].index] + (*pm1) * valTau[ops[0].index]});
                    rawC = std::min({rawC, 1.0 - (1.0 - *pm1) * (1.0 - *pm1), valTau[ops[1].index] + (*pm1) * coneTau[ops[0].index]});
                }
                if (results.size() == 1 && results[0].valid() && graph.valueWidth(results[0]) == 1)
                {
                    const double p = getSigProb(results[0]);
                    rawT = std::min(rawT, 2.0 * std::min(p, 1.0 - p));
                }
                return {clamp01(rawT), clamp01(rawC)};
            }
            break;
        case K::kOr:
        case K::kLogicOr:
            if (ops.size() == 2 && ops[0].valid() && ops[1].valid())
            {
                double rawC = std::max(coneTau[ops[0].index], coneTau[ops[1].index]);
                // Union transition rate bounded by active cone ceiling (recovers multi-minterm PLA activity!)
                double rawT = std::min(rawC, valTau[ops[0].index] + valTau[ops[1].index]);
                if (kind == K::kOr)
                {
                    if (const auto po0 = extractMaskAllOnesProb(ops[0]))
                    {
                        rawT = std::min({rawT, 1.0 - (*po0) * (*po0), valTau[ops[0].index] + (1.0 - *po0) * valTau[ops[1].index]});
                        rawC = std::min({rawC, 1.0 - (*po0) * (*po0), valTau[ops[0].index] + (1.0 - *po0) * coneTau[ops[1].index]});
                    }
                    if (const auto po1 = extractMaskAllOnesProb(ops[1]))
                    {
                        rawT = std::min({rawT, 1.0 - (*po1) * (*po1), valTau[ops[1].index] + (1.0 - *po1) * valTau[ops[0].index]});
                        rawC = std::min({rawC, 1.0 - (*po1) * (*po1), valTau[ops[1].index] + (1.0 - *po1) * coneTau[ops[0].index]});
                    }
                }
                if (results.size() == 1 && results[0].valid() && graph.valueWidth(results[0]) == 1)
                {
                    const double p = getSigProb(results[0]);
                    rawT = std::min(rawT, 2.0 * std::min(p, 1.0 - p));
                }
                return {clamp01(rawT), clamp01(rawC)};
            }
            break;
        case K::kMux:
            if (ops.size() == 3 && ops[0].valid() && ops[1].valid() && ops[2].valid())
            {
                const double ps = (graph.valueWidth(ops[0]) == 1) ? getSigProb(ops[0]) : 0.5;
                const double ts = valTau[ops[0].index], tt = valTau[ops[1].index], tf = valTau[ops[2].index];
                const double cs = coneTau[ops[0].index], ct = coneTau[ops[1].index], cf = coneTau[ops[2].index];
                double rawT = clamp01(std::max(ts, ps * tt + (1.0 - ps) * tf));
                double rawC = clamp01(std::max(cs, ps * ct + (1.0 - ps) * cf));
                if (tf == 0.0) rawT = std::min(rawT, 1.0 - (1.0 - ps) * (1.0 - ps));
                if (tt == 0.0) rawT = std::min(rawT, 1.0 - ps * ps);
                if (cf == 0.0) rawC = std::min(rawC, 1.0 - (1.0 - ps) * (1.0 - ps));
                if (ct == 0.0) rawC = std::min(rawC, 1.0 - ps * ps);
                return {clamp01(rawT), clamp01(rawC)};
            }
            break;
        case K::kSliceStatic:
            if (ops.size() == 1 && ops[0].valid())
            {
                const auto lo = getOpAttr<int64_t>(graph, id, "sliceStart");
                const auto hi = getOpAttr<int64_t>(graph, id, "sliceEnd");
                const auto srcDef = graph.valueIsInput(ops[0]) ? OperationId::invalid() : graph.valueDef(ops[0]);
                if (lo && hi && *lo >= 0 && *hi >= *lo && srcDef.valid() && graph.opKind(srcDef) == K::kConcat)
                {
                    const auto lanes = graph.opOperands(srcDef);
                    int64_t cur = 0;
                    double maxT = 0.0, maxC = 0.0;
                    for (std::size_t i = lanes.size(); i > 0; --i)
                    {
                        if (!lanes[i - 1].valid()) break;
                        const int64_t lw = graph.valueWidth(lanes[i - 1]);
                        if (std::max<int64_t>(cur, *lo) < std::min<int64_t>(cur + lw, *hi + 1))
                        {
                            maxT = std::max(maxT, valTau[lanes[i - 1].index]);
                            maxC = std::max(maxC, coneTau[lanes[i - 1].index]);
                        }
                        cur += lw;
                    }
                    return {clamp01(maxT), clamp01(maxC)};
                }
                return {valTau[ops[0].index], coneTau[ops[0].index]};
            }
            break;
        case K::kConcat:
        case K::kReduceOr:
        case K::kReduceNor:
        case K::kXor:
        {
            double sumT = 0.0, maxC = 0.0;
            for (auto u : ops)
            {
                if (u.valid() && u.index < maxValIdx)
                {
                    sumT += valTau[u.index];
                    maxC = std::max(maxC, coneTau[u.index]);
                }
            }
            double t = clamp01(std::min(maxC, sumT));
            if (results.size() == 1 && results[0].valid() && graph.valueWidth(results[0]) == 1)
            {
                const double p = getSigProb(results[0]);
                t = std::min(t, 2.0 * std::min(p, 1.0 - p));
            }
            return {clamp01(t), clamp01(maxC)};
        }
        default:
            break;
        }
        double maxInT = 0.0, maxInC = 0.0;
        for (auto u : ops)
        {
            if (u.valid() && u.index < maxValIdx)
            {
                maxInT = std::max(maxInT, valTau[u.index]);
                maxInC = std::max(maxInC, coneTau[u.index]);
            }
        }
        if (np1bMode &&
            (kind == K::kLt || kind == K::kLe || kind == K::kGt || kind == K::kGe) &&
            ops.size() == 2 && ops[0].valid() && ops[1].valid())
        {
            const int32_t cmpW = std::max(graph.valueWidth(ops[0]), graph.valueWidth(ops[1]));
            if (cmpW >= 16)
            {
                const double scale = std::min(1.0, 4.0 / static_cast<double>(cmpW));
                maxInT *= scale;
                maxInC *= scale;
            }
        }
        double tau = clamp01(maxInT);
        if (results.size() == 1 && results[0].valid() && graph.valueWidth(results[0]) == 1)
        {
            const double p = getSigProb(results[0]);
            tau = std::min(tau, 2.0 * std::min(p, 1.0 - p));
        }
        return {clamp01(tau), clamp01(maxInC)};
    }

    static ValueId stripAssigns(const Graph &g, ValueId v)
    {
        for (int depth = 0; depth < 16 && v.valid() && !g.valueIsInput(v); ++depth)
        {
            const auto def = g.valueDef(v);
            if (!def.valid() || g.opKind(def) != OperationKind::kAssign) break;
            const auto ops = g.opOperands(def);
            if (ops.size() != 1u || !ops[0].valid()) break;
            v = ops[0];
        }
        return v;
    }

    static bool isNegatedClockVal(const Graph &g, ValueId v, ValueId clk)
    {
        v = stripAssigns(g, v);
        if (!v.valid() || g.valueIsInput(v) || g.valueWidth(v) != 1) return false;
        const auto def = g.valueDef(v);
        if (!def.valid()) return false;
        const auto k = g.opKind(def);
        const auto ops = g.opOperands(def);
        if ((k == OperationKind::kNot || k == OperationKind::kLogicNot) && ops.size() == 1u)
            return stripAssigns(g, ops[0]) == clk;
        if (k == OperationKind::kEq && ops.size() == 2u)
        {
            if (stripAssigns(g, ops[0]) == clk && constBit(g, ops[1]) == false) return true;
            if (stripAssigns(g, ops[1]) == clk && constBit(g, ops[0]) == false) return true;
        }
        if (k == OperationKind::kNe && ops.size() == 2u)
        {
            if (stripAssigns(g, ops[0]) == clk && constBit(g, ops[1]) == true) return true;
            if (stripAssigns(g, ops[1]) == clk && constBit(g, ops[0]) == true) return true;
        }
        return false;
    }

    void detectFoldableClockGates()
    {
        if (!foldCgMode || !clock.valid()) return;
        struct CgCand
        {
            OperationId latchOp;
            OperationId writeOp;
            ValueId gateData;
            std::vector<OperationId> readOps;
        };
        std::unordered_map<std::string, CgCand> cands;
        for (auto opId : graph.operations())
        {
            const auto k = graph.opKind(opId);
            if (k == OperationKind::kLatch)
            {
                if (getOpAttr<int64_t>(graph, opId, "width").value_or(0) == 1)
                    cands[std::string(graph.getOperation(opId).symbolText())].latchOp = opId;
            }
            else if (k == OperationKind::kLatchWritePort)
            {
                if (const auto sym = getOpAttr<std::string>(graph, opId, "latchSymbol"))
                {
                    auto &c = cands[*sym];
                    if (c.writeOp.valid() || getOpAttr<std::vector<std::string>>(graph, opId, "eventEdge").has_value())
                        c.gateData = ValueId::invalid();
                    else
                    {
                        c.writeOp = opId;
                        const auto ops = graph.opOperands(opId);
                        if (ops.size() >= 3u && isNegatedClockVal(graph, ops[0], clock) &&
                            ops[1].valid() && graph.valueWidth(ops[1]) == 1 &&
                            constBit(graph, ops[2]).value_or(false))
                        {
                            c.gateData = ops[1];
                        }
                    }
                }
            }
            else if (k == OperationKind::kLatchReadPort)
            {
                if (const auto sym = getOpAttr<std::string>(graph, opId, "latchSymbol"))
                    cands[*sym].readOps.push_back(opId);
            }
        }
        for (const auto &[sym, c] : cands)
        {
            if (!c.latchOp.valid() || !c.writeOp.valid() || !c.gateData.valid() || c.readOps.empty())
                continue;
            bool allValid = true;
            std::vector<OperationId> localFoldOps{c.latchOp, c.writeOp};
            std::vector<ValueId> gatedClkVals;
            for (auto rOpId : c.readOps)
            {
                localFoldOps.push_back(rOpId);
                const auto rRes = graph.opResults(rOpId);
                if (rRes.size() != 1u || !rRes[0].valid() || graph.valueIsOutput(rRes[0]))
                {
                    allValid = false;
                    break;
                }
                std::vector<ValueId> rFrontier{rRes[0]};
                while (!rFrontier.empty() && allValid)
                {
                    const ValueId rv = rFrontier.back();
                    rFrontier.pop_back();
                    if (graph.valueIsOutput(rv)) { allValid = false; break; }
                    const auto rvObj = graph.getValue(rv);
                    for (const auto &u : rvObj.users())
                    {
                        if (!u.operation.valid()) continue;
                        const auto uk = graph.opKind(u.operation);
                        const auto uOps = graph.opOperands(u.operation);
                        const auto uRes = graph.opResults(u.operation);
                        if (uk == OperationKind::kAssign && uRes.size() == 1u)
                        {
                            localFoldOps.push_back(u.operation);
                            rFrontier.push_back(uRes[0]);
                            continue;
                        }
                        if ((uk == OperationKind::kAnd || uk == OperationKind::kLogicAnd) && uOps.size() == 2u)
                        {
                            const ValueId other = (u.operandIndex == 0u) ? uOps[1] : uOps[0];
                            if (constBit(graph, other) == false)
                            {
                                localFoldOps.push_back(u.operation);
                                continue;
                            }
                            if (stripAssigns(graph, other) == clock && uRes.size() == 1u)
                            {
                                localFoldOps.push_back(u.operation);
                                gatedClkVals.push_back(uRes[0]);
                                continue;
                            }
                            allValid = false;
                            break;
                        }
                        if (uk == OperationKind::kMux && uOps.size() == 3u && u.operandIndex == 2u &&
                            uRes.size() == 1u && isNegatedClockVal(graph, uOps[0], clock))
                        {
                            localFoldOps.push_back(u.operation);
                            rFrontier.push_back(uRes[0]);
                            continue;
                        }
                        allValid = false;
                        break;
                    }
                }
            }
            if (!allValid || gatedClkVals.empty()) continue;
            std::vector<ValueId> allQValues;
            std::vector<ValueId> qWork(gatedClkVals.begin(), gatedClkVals.end());
            while (!qWork.empty() && allValid)
            {
                const ValueId qv = qWork.back();
                qWork.pop_back();
                if (!qv.valid() || graph.valueIsOutput(qv)) { allValid = false; break; }
                allQValues.push_back(qv);
                const auto qvObj = graph.getValue(qv);
                for (const auto &u : qvObj.users())
                {
                    if (!u.operation.valid()) continue;
                    const auto uk = graph.opKind(u.operation);
                    const auto uOps = graph.opOperands(u.operation);
                    const auto uRes = graph.opResults(u.operation);
                    if (uk == OperationKind::kAssign && uRes.size() == 1u)
                    {
                        localFoldOps.push_back(u.operation);
                        qWork.push_back(uRes[0]);
                        continue;
                    }
                    const auto edges = getOpAttr<std::vector<std::string>>(graph, u.operation, "eventEdge");
                    const std::size_t evCount = edges ? edges->size() : 0u;
                    if (evCount == 0u || uOps.size() < evCount ||
                        u.operandIndex < uOps.size() - evCount)
                    {
                        allValid = false;
                        break;
                    }
                    const std::size_t evIdx = u.operandIndex - (uOps.size() - evCount);
                    if ((*edges)[evIdx] != "posedge" ||
                        (uk != OperationKind::kRegisterWritePort &&
                         uk != OperationKind::kMemoryWritePort &&
                         uk != OperationKind::kSystemTask &&
                         uk != OperationKind::kDpicCall))
                    {
                        allValid = false;
                        break;
                    }
                }
            }
            if (!allValid) continue;
            foldedCgLatches.insert(sym);
            for (auto fOp : localFoldOps)
                if (fOp.valid() && fOp.index < maxOpIdx) foldedCgOps[fOp.index] = 1u;
            for (auto qv : allQValues)
                if (qv.valid() && qv.index < maxValIdx) cgGateByClockVal[qv.index] = c.gateData;
        }
    }

public:
    std::vector<OperationId> topoOps;
    std::vector<double> sigProbVal;
    std::vector<double> valTau;
    std::vector<double> coneTau;
    std::vector<double> writeEffProb;
    std::vector<double> writeEnProb;
    std::vector<double> writeEnTau;
    std::vector<double> writeFlipProb;
    std::vector<int8_t> writeEnConst;
    std::vector<ValueId> cgGateByClockVal;
    std::vector<uint8_t> foldedCgOps;
    std::unordered_set<std::string> foldedCgLatches;
    std::unordered_map<std::string, double> stateOneProb;
    std::unordered_map<std::string, double> stateTau;
    std::unordered_map<std::string, uint8_t> unguardedStates;

    PreScheduleSparsity(const Graph &g, ValueId clk, bool np1b = false, bool foldCg = false)
        : graph(g), clock(clk), np1bMode(np1b), foldCgMode(foldCg)
    {
        for (auto v : graph.values()) maxValIdx = std::max(maxValIdx, std::size_t(v.index) + 1);
        for (auto op : graph.operations()) maxOpIdx = std::max(maxOpIdx, std::size_t(op.index) + 1);
        sigProbVal.assign(maxValIdx, 0.35);
        valTau.assign(maxValIdx, 0.35);
        coneTau.assign(maxValIdx, 0.35);
        writeEffProb.assign(maxOpIdx, 0.35);
        writeEnProb.assign(maxOpIdx, 0.35);
        writeEnTau.assign(maxOpIdx, 0.05);
        writeFlipProb.assign(maxOpIdx, 0.35);
        writeEnConst.assign(maxOpIdx, -1);
        cgGateByClockVal.assign(maxValIdx, ValueId::invalid());
        foldedCgOps.assign(maxOpIdx, 0u);
    }

    void run()
    {
        // The graph stays immutable during the five propagation passes.
        zeroValues.resize(maxValIdx);
        for (auto v : graph.values())
            if (isConstValue(graph, v))
                zeroValues[v.index] = state_hold::isConstantZero(graph, v);
        detectFoldableClockGates();
        // 1. Collect state write ports & banked accumulate registers
        for (auto opId : graph.operations())
        {
            if (foldedCgOps[opId.index] != 0u) continue;
            const auto kind = graph.opKind(opId);
            if (kind == OperationKind::kRegisterWritePort && getOpAttr<bool>(graph, opId, "accumulate").value_or(false))
            {
                if (const auto sym = getOpAttr<std::string>(graph, opId, "regSymbol"))
                    bankedStates[*sym] = 1u;
                continue;
            }
            if (kind != OperationKind::kRegisterWritePort && kind != OperationKind::kLatchWritePort &&
                kind != OperationKind::kMemoryWritePort)
                continue;

            const bool isMem = (kind == OperationKind::kMemoryWritePort);
            const char *key = isMem ? "memSymbol" : (kind == OperationKind::kLatchWritePort ? "latchSymbol" : "regSymbol");
            const auto sym = getOpAttr<std::string>(graph, opId, key);
            if (!sym) continue;

            const auto ops = graph.opOperands(opId);
            WriteInfo wi;
            wi.opId = opId;
            wi.state = *sym;
            wi.isMemory = isMem;
            wi.readKind = isMem ? OperationKind::kMemoryReadPort
                                : (kind == OperationKind::kLatchWritePort ? OperationKind::kLatchReadPort
                                                                         : OperationKind::kRegisterReadPort);
            const std::size_t enIdx = (isMem && !np1bMode) ? 1u : 0u;
            const std::size_t dataIdx = isMem ? 2u : 1u;
            const std::size_t maskIdx = isMem ? 3u : 2u;
            if (enIdx < ops.size()) wi.enable = ops[enIdx];
            if (dataIdx < ops.size()) wi.data = ops[dataIdx];
            if (maskIdx < ops.size()) wi.mask = ops[maskIdx];
            if (foldCgMode && !ops.empty())
            {
                const auto edges = getOpAttr<std::vector<std::string>>(graph, opId, "eventEdge");
                if (edges && edges->size() == 1u && (*edges)[0] == "posedge")
                {
                    const ValueId clkOpnd = ops.back();
                    if (clkOpnd.valid() && clkOpnd.index < maxValIdx && cgGateByClockVal[clkOpnd.index].valid())
                        wi.cgGate = cgGateByClockVal[clkOpnd.index];
                }
            }
            wi.dataWidth = wi.data.valid() ? static_cast<uint32_t>(std::max<int32_t>(1, graph.valueWidth(wi.data))) : 1u;
            if (const auto cb = constBit(graph, wi.enable)) wi.enConst = *cb ? 1 : 0;
            if (wi.cgGate.valid())
            {
                if (const auto cgConst = constBit(graph, wi.cgGate))
                {
                    if (!*cgConst) wi.enConst = 0;
                }
                else if (wi.enConst == 1)
                {
                    wi.enConst = -1;
                }
            }
            if (wi.mask.valid() && state_hold::isConstantZero(graph, wi.mask)) wi.maskZero = true;

            bool maskAllOnes = !wi.mask.valid();
            if (!maskAllOnes)
            {
                if (const auto cm = state_hold::parseConstant(graph, wi.mask))
                    maskAllOnes = (cm->countOnes() == cm->getBitWidth());
            }
            const bool unguardedWrite = (!wi.isMemory && wi.enConst == 1 && !wi.maskZero && maskAllOnes &&
                                         wi.data.valid() && !isConstValue(graph, wi.data) &&
                                         !hasAnySelfHold(wi.state, wi.readKind, wi.dataWidth, wi.data, 0u, 0u, wi.dataWidth));
            if (unguardedWrite && !stateTau.contains(wi.state))
                unguardedStates[wi.state] = 1u;
            else if (!unguardedWrite)
                unguardedStates.erase(wi.state);
            stateOneProb[wi.state] = 0.35;
            stateTau[wi.state] = 0.35;
            writes.push_back(std::move(wi));
        }

        // 2. Build topological order over combinational cones
        topoOps.reserve(graph.operations().size());
        std::vector<uint8_t> visitState(maxOpIdx, 0u);
        auto isStateCut = [](OperationKind k) {
            return k == OperationKind::kRegisterReadPort || k == OperationKind::kLatchReadPort ||
                   k == OperationKind::kMemoryReadPort || k == OperationKind::kConstant ||
                   k == OperationKind::kRegister || k == OperationKind::kLatch || k == OperationKind::kMemory ||
                   k == OperationKind::kDpicImport;
        };
        std::vector<std::pair<OperationId, std::size_t>> stack;
        for (auto rootOp : graph.operations())
        {
            if (visitState[rootOp.index] != 0u) continue;
            stack.emplace_back(rootOp, 0u);
            while (!stack.empty())
            {
                auto &[id, nextIdx] = stack.back();
                if (visitState[id.index] == 2u) { stack.pop_back(); continue; }
                visitState[id.index] = 1u;
                if (!isStateCut(graph.opKind(id)))
                {
                    const auto ops = graph.opOperands(id);
                    bool pushed = false;
                    while (nextIdx < ops.size())
                    {
                        const ValueId u = ops[nextIdx++];
                        if (!u.valid() || graph.valueIsInput(u)) continue;
                        const OperationId def = graph.valueDef(u);
                        if (!def.valid() || visitState[def.index] != 0u) continue;
                        stack.emplace_back(def, 0u);
                        pushed = true;
                        break;
                    }
                    if (pushed) continue;
                }
                visitState[id.index] = 2u;
                topoOps.push_back(id);
                stack.pop_back();
            }
        }

        // 3. Initialize inputs & constants
        for (auto v : graph.values())
        {
            if (graph.valueIsInput(v))
            {
                sigProbVal[v.index] = (v == clock) ? 0.5 : static_sparsity::kMinSignalProb;
                valTau[v.index] = (v == clock) ? 1.0 : static_sparsity::kMinSignalProb;
                coneTau[v.index] = (v == clock) ? 1.0 : static_sparsity::kMinSignalProb;
            }
            else if (const auto cb = constBit(graph, v))
            {
                sigProbVal[v.index] = *cb ? 1.0 : 0.0;
                valTau[v.index] = 0.0;
                coneTau[v.index] = 0.0;
            }
            else if (isConstValue(graph, v))
            {
                valTau[v.index] = 0.0;
                coneTau[v.index] = 0.0;
            }
        }

        // All state keys are now final. Aggregate writes in their original
        // order and apply the state updates together at the end of each pass.
        struct StateUpdate
        {
            double &tau;
            double &one;
            bool unguarded;
            bool banked;
            double tauSum = 0.0;
            double oneWeighted = 0.0;
            double enSum = 0.0;
        };
        std::vector<StateUpdate> updates;
        updates.reserve(stateTau.size());
        {
            std::unordered_map<std::string_view, size_t> indices;
            indices.reserve(stateTau.size());
            for (auto &[name, tau] : stateTau)
            {
                indices.emplace(name, updates.size());
                updates.push_back({tau, stateOneProb.at(name), unguardedStates.contains(name),
                                   bankedStates.contains(name)});
            }
            for (auto &w : writes) w.stateIndex = indices.at(w.state);
        }
        // 4. 5-round joint fixed-point propagation
        for (int iter = 0; iter < 5; ++iter)
        {
            for (auto opId : topoOps)
            {
                const auto results = graph.opResults(opId);
                const auto operands = graph.opOperands(opId);
                const auto kind = graph.opKind(opId);
                for (auto r : results)
                    if (r.valid() && r.index < maxValIdx && graph.valueWidth(r) == 1)
                        sigProbVal[r.index] = eval1BitOpProb(opId, r, kind, operands);
                const auto [tVal, tCone] = evalOpTauAndCone(opId, kind, operands, results);
                for (auto r : results)
                {
                    if (r.valid() && r.index < maxValIdx)
                    {
                        valTau[r.index] = tVal;
                        coneTau[r.index] = tCone;
                    }
                }
            }

            for (const auto &w : writes)
            {
                if (w.enConst == 0 || w.maskZero)
                {
                    writeEffProb[w.opId.index] = static_sparsity::kMinWakeupPrior;
                    writeEnProb[w.opId.index] = 0.0;
                    writeFlipProb[w.opId.index] = 0.0;
                    writeEnConst[w.opId.index] = 0;
                    continue;
                }
                writeEnConst[w.opId.index] = static_cast<int8_t>(w.enConst);
                double enProb = 1.0;
                double enTau = 0.0;
                if (w.enConst != 1)
                {
                    if (w.enable.valid() && !constBit(graph, w.enable).has_value())
                    {
                        enProb *= (graph.valueWidth(w.enable) == 1) ? getSigProb(w.enable) : 0.35;
                        if (w.enable.index < maxValIdx) enTau += valTau[w.enable.index];
                    }
                    if (w.cgGate.valid() && !constBit(graph, w.cgGate).has_value())
                    {
                        enProb *= (graph.valueWidth(w.cgGate) == 1) ? getSigProb(w.cgGate) : 0.35;
                        if (w.cgGate.index < maxValIdx) enTau += valTau[w.cgGate.index];
                    }
                }
                enProb = clamp01(enProb);
                enTau = clamp01(enTau);
                writeEnTau[w.opId.index] = enTau;

                auto &update = updates[w.stateIndex];
                double expFlipGivenEn = 0.5;
                if (!w.isMemory && w.data.valid())
                {
                    expFlipGivenEn = estimateExpectedFlipGivenEnable(
                        w.state, w.readKind, w.dataWidth, w.data, 0u, 0u, w.dataWidth, 0u);
                    if (w.dataWidth == 1 && w.data.index < maxValIdx)
                    {
                        update.oneWeighted += enProb * getSigProb(w.data);
                        update.enSum += enProb;
                    }
                }
                else if (w.isMemory && w.data.valid() && w.data.index < maxValIdx)
                {
                    expFlipGivenEn = std::clamp(valTau[w.data.index], static_sparsity::kMinSignalProb, 1.0);
                }

                const double flipRate = clamp01(enProb * expFlipGivenEn);
                update.tauSum = clamp01(update.tauSum + flipRate);
                const double eff = (w.enConst == 1) ? flipRate : std::max(flipRate, 0.5 * (enProb + flipRate));
                writeEffProb[w.opId.index] = std::clamp(eff, static_sparsity::kMinWakeupPrior, 1.0);
                writeEnProb[w.opId.index] = clamp01(enProb);
                writeFlipProb[w.opId.index] = flipRate;
            }

            for (auto &update : updates)
            {
                const double floorTau = update.unguarded ? 0.35 : static_sparsity::kMinSignalProb;
                update.tau = std::clamp(update.banked ? 0.0 : update.tauSum, floorTau, 1.0);
                if (update.enSum > 0.0)
                {
                    const double en = std::min(1.0, update.enSum);
                    const double dAvg = clamp01(update.oneWeighted / update.enSum);
                    update.one = clampProb(0.15 * 0.35 + 0.85 * (en * dAvg + (1.0 - en) * update.one));
                }
                update.tauSum = update.oneWeighted = update.enSum = 0.0;
            }
        }
    }
};

} // namespace detail_pre

// Index by original RepCut node, before ActivitySchedule clones local operations.
// Zero means absorbed, UINT32_MAX means unchanged. Do not edit the replay graph.
struct TableReadWeights
{
    std::vector<uint32_t> node;
    uint64_t roots = 0;
    uint64_t absorbed = 0;
};

// Captures the complete untruncated post-cut model directly on the pre-ActivitySchedule graph
// (right after AccumulateSinkPass(Mode::Bank), before ActivitySchedulePass creates 2.17M clones).
template <typename ExtractorT>
inline ModelData buildUntruncatedPostcutModel(
    ExtractorT &extract,
    const wolvrix::lib::grh::Graph &graph,
    wolvrix::lib::grh::ValueId clock,
    const std::vector<uint32_t> &nodePiece,
    std::string_view originAttr,
    const std::map<std::string, uint32_t> &stateOwners,
    const PreScheduleAtomFacts &facts,
    postcut_pgo::OpTableData *outOpTable, TableReadWeights &tableWeights)
{
    const auto t0 = std::chrono::steady_clock::now();
    ModelData m;
    m.atomCount = extract.model.atomCount;
    m.atomSinkCount = facts.sinkCount;
    m.atomBankedCount.assign(m.atomCount, 0u);
    m.atomDpicCalls = facts.dpicCalls;
    m.atomDpicOperandBits = facts.dpicOperandBits;
    m.atomDpicResultBits = facts.dpicResultBits;
    m.atomHgrWeights.assign(m.atomCount, {0, 0, 0, 0, 0, 0});

    const auto envBoolTrue = [](const char *envKey) -> bool {
        const char *v = std::getenv(envKey);
        return v != nullptr &&
               (std::string_view(v) == "1" || std::string_view(v) == "true" ||
                std::string_view(v) == "yes" || std::string_view(v) == "on");
    };
    const auto envBoolOr = [&](const char *envKey, bool fallback) -> bool {
        const char *v = std::getenv(envKey);
        if (v == nullptr || *v == '\0') return fallback;
        return std::string_view(v) == "1" || std::string_view(v) == "true" ||
               std::string_view(v) == "yes" || std::string_view(v) == "on";
    };
    const bool np1bModelActive = envBoolTrue("WOLVRIX_POSTCUT_MODEL_NP1B");
    const bool foldClockGateActive = envBoolOr("WOLVRIX_FOLD_CLOCK_GATE", np1bModelActive);
    const bool decoupleColdSinksActive =
        envBoolOr("WOLVRIX_GRHSIM_DECOUPLE_COLD_EVENT_SINKS", np1bModelActive);
    const bool sparseCommitDirtyActive =
        envBoolOr("WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY", false);
    std::unordered_set<std::string> coldAssertDpiImports;
    if (const char *envCsv = std::getenv("WOLVRIX_GRHSIM_COLD_ASSERT_DPI_IMPORTS"); envCsv != nullptr)
    {
        std::string_view sv(envCsv);
        std::size_t pos = 0;
        while (pos <= sv.size())
        {
            const std::size_t comma = sv.find(',', pos);
            std::string_view tok =
                (comma == std::string_view::npos) ? sv.substr(pos) : sv.substr(pos, comma - pos);
            while (!tok.empty() && (tok.front() == ' ' || tok.front() == '\t')) tok.remove_prefix(1);
            while (!tok.empty() && (tok.back() == ' ' || tok.back() == '\t')) tok.remove_suffix(1);
            if (!tok.empty()) coldAssertDpiImports.emplace(tok);
            if (comma == std::string_view::npos) break;
            pos = comma + 1u;
        }
    }

    // 1. Run fast 5-round static sparsity analysis directly on pre-schedule graph
    detail_pre::PreScheduleSparsity sp(graph, clock, np1bModelActive, foldClockGateActive);
    sp.run();

    // 2. Count banked accumulate write ports & detect any negedge states
    std::size_t maxOpIdx = 1, maxValIdx = 1;
    for (auto op : graph.operations()) maxOpIdx = std::max(maxOpIdx, std::size_t(op.index) + 1);
    for (auto v : graph.values()) maxValIdx = std::max(maxValIdx, std::size_t(v.index) + 1);

    std::vector<uint8_t> isBankedOp(maxOpIdx, 0u);
    std::unordered_map<std::string, uint8_t> stateIsNegedge;
    std::unordered_map<std::string, uint8_t> stateIsBanked;
    std::unordered_map<std::string, uint32_t> regWritePortCount;
    struct LatchMeta
    {
        int64_t width = 0;
        std::vector<wolvrix::lib::grh::OperationId> writePorts;
        std::vector<wolvrix::lib::grh::OperationId> readPorts;
    };
    std::unordered_map<std::string, LatchMeta> latchMetaBySym;
    for (auto opId : graph.operations())
    {
        if (sp.foldedCgOps[opId.index] != 0u) continue;
        const auto kind = graph.opKind(opId);
        if (kind == OpKind::kLatch)
        {
            const auto opObj = graph.getOperation(opId);
            latchMetaBySym[std::string(opObj.symbolText())].width =
                detail_pre::getOpAttr<int64_t>(graph, opId, "width").value_or(0);
            continue;
        }
        if (kind == OpKind::kLatchReadPort)
        {
            if (const auto sym = detail_pre::getOpAttr<std::string>(graph, opId, "latchSymbol"))
                latchMetaBySym[*sym].readPorts.push_back(opId);
            continue;
        }
        if (kind == OpKind::kRegisterWritePort &&
            detail_pre::getOpAttr<bool>(graph, opId, "accumulate").value_or(false))
        {
            isBankedOp[opId.index] = 1u;
            if (const auto sym = detail_pre::getOpAttr<std::string>(graph, opId, "regSymbol"))
            {
                stateIsBanked[*sym] = 1u;
                if (const auto it = stateOwners.find(*sym); it != stateOwners.end() && it->second < m.atomCount)
                    ++m.atomBankedCount.at(it->second);
            }
            continue;
        }
        if (stateWrite(kind))
        {
            const char *key = kind == OpKind::kMemoryWritePort ? "memSymbol"
                            : (kind == OpKind::kLatchWritePort ? "latchSymbol" : "regSymbol");
            if (const auto sym = detail_pre::getOpAttr<std::string>(graph, opId, key))
            {
                if (kind == OpKind::kRegisterWritePort)
                    ++regWritePortCount[*sym];
                if (kind == OpKind::kLatchWritePort)
                    latchMetaBySym[*sym].writePorts.push_back(opId);
                if (const auto edges = detail_pre::getOpAttr<std::vector<std::string>>(graph, opId, "eventEdge"))
                {
                    for (const auto &e : *edges)
                        if (e.find("negedge") != std::string::npos) stateIsNegedge[*sym] = 1u;
                }
            }
        }
    }

    const bool replicateClockGateLatches =
        envBoolTrue("WOLVRIX_REPCUT_REPLICATE_CLOCK_GATE") || foldClockGateActive;
    const bool mux1hTableReadActive = envBoolTrue("WOLVRIX_GRHSIM_MUX1H_TABLE_READ");

    std::unordered_set<std::string> replicableLatches;
    std::vector<std::string> resolvedLatchOrder;
    std::unordered_map<std::string, std::vector<uint32_t>> latchDirectRegOwners;
    std::unordered_map<std::string, std::vector<std::string>> latchDepsBySym;
    std::unordered_map<std::string, bool> latchHasUnownedDep;
    if (replicateClockGateLatches && !latchMetaBySym.empty())
    {
        std::unordered_set<std::string> candLatches;
        for (const auto &[lSym, lm] : latchMetaBySym)
        {
            if (lm.width != 1 || lm.writePorts.size() != 1 || lm.readPorts.empty() || stateIsNegedge.contains(lSym))
                continue;
            if (detail_pre::getOpAttr<std::vector<std::string>>(graph, lm.writePorts[0], "eventEdge").has_value())
                continue;
            bool feedsOutput = false;
            for (auto rOpId : lm.readPorts)
            {
                for (auto rVal : graph.opResults(rOpId))
                    if (rVal.valid() && graph.valueIsOutput(rVal)) { feedsOutput = true; break; }
                if (feedsOutput) break;
            }
            if (!feedsOutput) candLatches.insert(lSym);
        }
        for (auto it = candLatches.begin(); it != candLatches.end();)
        {
            const std::string &lSym = *it;
            const auto wOperands = graph.opOperands(latchMetaBySym.at(lSym).writePorts[0]);
            std::vector<wolvrix::lib::grh::ValueId> wl(wOperands.begin(), wOperands.end());
            std::unordered_set<uint32_t> seenVals;
            std::vector<uint32_t> regAtoms;
            std::vector<std::string> depLatches;
            bool unowned = false;
            bool ok = true;
            while (!wl.empty())
            {
                const auto v = wl.back();
                wl.pop_back();
                if (!v.valid() || !seenVals.insert(v.index).second || graph.valueIsInput(v))
                    continue;
                const auto defId = graph.valueDef(v);
                if (!defId.valid()) { ok = false; break; }
                const auto dk = graph.opKind(defId);
                if (dk == OpKind::kConstant) continue;
                if (dk == OpKind::kRegisterReadPort)
                {
                    const auto rSym = detail_pre::getOpAttr<std::string>(graph, defId, "regSymbol");
                    if (!rSym || stateIsNegedge.contains(*rSym)) { ok = false; break; }
                    if (!stateIsBanked.contains(*rSym))
                    {
                        if (const auto oIt = stateOwners.find(*rSym); oIt != stateOwners.end() && oIt->second < m.atomCount)
                            regAtoms.push_back(oIt->second);
                        else
                            unowned = true;
                    }
                    continue;
                }
                if (dk == OpKind::kLatchReadPort)
                {
                    const auto dSym = detail_pre::getOpAttr<std::string>(graph, defId, "latchSymbol");
                    if (!dSym || *dSym == lSym || !candLatches.contains(*dSym)) { ok = false; break; }
                    depLatches.push_back(*dSym);
                    continue;
                }
                if (dk == OpKind::kMemoryReadPort || dk == OpKind::kDpicCall || dk == OpKind::kSystemTask ||
                    dk == OpKind::kRegister || dk == OpKind::kLatch || dk == OpKind::kMemory ||
                    dk == OpKind::kDpicImport || stateWrite(dk) ||
                    detail_pre::getOpAttr<bool>(graph, defId, "hasSideEffects").value_or(false) ||
                    detail_pre::getOpAttr<std::vector<std::string>>(graph, defId, "eventEdge").has_value())
                {
                    ok = false;
                    break;
                }
                for (auto u : graph.opOperands(defId)) wl.push_back(u);
            }
            if (!ok)
            {
                it = candLatches.erase(it);
            }
            else
            {
                sortUnique(regAtoms);
                sortUnique(depLatches);
                latchDirectRegOwners.emplace(lSym, std::move(regAtoms));
                latchDepsBySym.emplace(lSym, std::move(depLatches));
                latchHasUnownedDep.emplace(lSym, unowned);
                ++it;
            }
        }
        std::vector<std::string> sortedCand(candLatches.begin(), candLatches.end());
        std::sort(sortedCand.begin(), sortedCand.end());
        for (bool progress = true; progress;)
        {
            progress = false;
            for (const auto &lSym : sortedCand)
            {
                if (replicableLatches.contains(lSym)) continue;
                const auto &deps = latchDepsBySym.at(lSym);
                if (std::all_of(deps.begin(), deps.end(), [&](const std::string &d) {
                        return replicableLatches.contains(d);
                    }))
                {
                    replicableLatches.insert(lSym);
                    resolvedLatchOrder.push_back(lSym);
                    progress = true;
                }
            }
        }
    }
    // Any non-replicable level-sensitive latch mutates on negedge (!clk) and must retain negedge provenance.
    for (const auto &[lSym, _] : latchMetaBySym)
    {
        if (!replicableLatches.contains(lSym))
            stateIsNegedge[lSym] = 1u;
    }

    // 3. Single-pass topological provenance over sp.topoOps (capped at 24 distinct owner atoms;
    //    >24 owner atoms span multiple partitions in any balanced 30-way cut -> fixedMask = 3u).
    constexpr std::size_t kMaxExactOwners = 24;
    std::vector<std::vector<uint32_t>> ownerVecs(1);
    std::unordered_map<std::vector<uint32_t>, uint32_t, detail_pre::VecHash> ownerMap;
    ownerMap.reserve(131072);
    ownerMap.emplace(std::vector<uint32_t>{}, 0u);

    const auto internOwners = [&](std::vector<uint32_t> v) -> uint32_t {
        if (v.empty()) return 0u;
        auto [it, added] = ownerMap.try_emplace(v, static_cast<uint32_t>(ownerVecs.size()));
        if (added) ownerVecs.push_back(std::move(v));
        return it->second;
    };

    struct ValProv
    {
        uint32_t posSet = 0;
        uint32_t negSet = 0;
        uint8_t fixedMask = 0;
        bool operator==(const ValProv &o) const noexcept
        {
            return posSet == o.posSet && negSet == o.negSet && fixedMask == o.fixedMask;
        }
        bool empty() const noexcept { return posSet == 0 && negSet == 0 && fixedMask == 0; }
    };
    std::unordered_map<std::string, ValProv> replicableLatchProv;
    for (const auto &lSym : resolvedLatchOrder)
    {
        std::vector<uint32_t> posAtoms = latchDirectRegOwners.at(lSym);
        bool unowned = latchHasUnownedDep.at(lSym);
        for (const auto &depSym : latchDepsBySym.at(lSym))
        {
            const auto &dp = replicableLatchProv.at(depSym);
            if (dp.fixedMask != 0) unowned = true;
            if (dp.posSet != 0)
                posAtoms.insert(posAtoms.end(), ownerVecs[dp.posSet].begin(), ownerVecs[dp.posSet].end());
        }
        sortUnique(posAtoms);
        if (posAtoms.size() > kMaxExactOwners)
            replicableLatchProv[lSym] = {0u, 0u, 3u};
        else
            replicableLatchProv[lSym] = {internOwners(std::move(posAtoms)), 0u, static_cast<uint8_t>(unowned ? 1u : 0u)};
    }

    std::vector<ValProv> valProv(maxValIdx);
    if (clock.valid() && clock.index < maxValIdx)
        valProv[clock.index] = {0u, 0u, 3u};

    const auto mergeValProvs = [&](std::span<const wolvrix::lib::grh::ValueId> vals, ValProv extra = {}) -> ValProv {
        ValProv first{};
        bool haveFirst = false;
        bool allSame = true;
        bool anyNegSet = (extra.negSet != 0u);
        uint8_t fMask = extra.fixedMask;
        if (!extra.empty()) { first = extra; haveFirst = true; }
        for (auto u : vals)
        {
            if (!u.valid() || u.index >= maxValIdx) continue;
            const auto &vp = valProv[u.index];
            if (vp.empty()) continue;
            if (vp.negSet != 0u) anyNegSet = true;
            fMask |= vp.fixedMask;
            if (!haveFirst) { first = vp; haveFirst = true; }
            else if (!(vp == first)) allSame = false;
        }
        if (!haveFirst) return {};
        if (!anyNegSet && (fMask & 3u) == 3u) return {0u, 0u, 3u};
        if (allSame) return first;

        std::vector<uint32_t> posU, negU;
        if (extra.posSet) posU.insert(posU.end(), ownerVecs[extra.posSet].begin(), ownerVecs[extra.posSet].end());
        if (extra.negSet) negU.insert(negU.end(), ownerVecs[extra.negSet].begin(), ownerVecs[extra.negSet].end());
        for (auto u : vals)
        {
            if (!u.valid() || u.index >= maxValIdx) continue;
            const auto &vp = valProv[u.index];
            if (vp.posSet) posU.insert(posU.end(), ownerVecs[vp.posSet].begin(), ownerVecs[vp.posSet].end());
            if (vp.negSet) negU.insert(negU.end(), ownerVecs[vp.negSet].begin(), ownerVecs[vp.negSet].end());
        }
        sortUnique(posU);
        sortUnique(negU);
        if (posU.size() > kMaxExactOwners && negU.empty())
            return {0u, 0u, 3u};
        if (posU.size() > kMaxExactOwners)
        {
            posU.clear();
            fMask |= 1u;
        }
        if (negU.size() > kMaxExactOwners)
            return {0u, 0u, 3u};
        return {internOwners(std::move(posU)), internOwners(std::move(negU)), fMask};
    };

    for (auto opId : sp.topoOps)
    {
        const auto kind = graph.opKind(opId);
        ValProv opP{};
        if (kind == OpKind::kRegisterReadPort || kind == OpKind::kLatchReadPort || kind == OpKind::kMemoryReadPort)
        {
            const char *key = kind == OpKind::kMemoryReadPort ? "memSymbol"
                            : (kind == OpKind::kLatchReadPort ? "latchSymbol" : "regSymbol");
            const auto sym = detail_pre::getOpAttr<std::string>(graph, opId, key);
            if (kind == OpKind::kLatchReadPort && sym && replicableLatchProv.contains(*sym))
            {
                opP = replicableLatchProv.at(*sym);
            }
            else if (sym && !stateIsBanked.contains(*sym))
            {
                if (const auto it = stateOwners.find(*sym); it != stateOwners.end())
                {
                    if (it->second < m.atomCount)
                    {
                        const uint32_t single = internOwners({it->second});
                        if (stateIsNegedge.contains(*sym)) opP.negSet = single;
                        else opP.posSet = single;
                    }
                }
                else
                {
                    opP.fixedMask = 1u;
                }
            }
            if (kind == OpKind::kMemoryReadPort)
                opP = mergeValProvs(graph.opOperands(opId), opP);
        }
        else if (kind == OpKind::kDpicCall)
        {
            opP = {0u, 0u, 1u};
        }
        else if (kind != OpKind::kConstant && kind != OpKind::kRegister && kind != OpKind::kLatch &&
                 kind != OpKind::kMemory && kind != OpKind::kDpicImport && !stateWrite(kind))
        {
            opP = mergeValProvs(graph.opOperands(opId));
        }

        for (auto r : graph.opResults(opId))
            if (r.valid() && r.index < maxValIdx)
                valProv[r.index] = opP;
    }

    // 4. Build untruncated piece demands & fold/deduplicate items
    std::vector<uint32_t> pieceDemand(extract.model.pieces.size(), UINT32_MAX);
    std::unordered_map<std::vector<uint32_t>, uint32_t, detail_pre::VecHash> demMap;
    demMap.reserve(524288);
    std::vector<std::vector<uint32_t>> demVecs;
    demVecs.reserve(524288);

    const auto getPieceDemand = [&](uint32_t piece) -> uint32_t {
        if (piece >= pieceDemand.size()) return UINT32_MAX;
        if (pieceDemand[piece] != UINT32_MAX) return pieceDemand[piece];
        const auto &atoms = extract.model.pieces[piece].atoms;
        if (atoms.empty()) return UINT32_MAX;
        auto [it, added] = demMap.try_emplace(atoms, static_cast<uint32_t>(demVecs.size()));
        if (added) demVecs.push_back(atoms);
        pieceDemand[piece] = it->second;
        return it->second;
    };

    std::vector<uint32_t> opDemand(maxOpIdx, UINT32_MAX);
    std::vector<uint32_t> globalEnWriteCount(maxValIdx, 0u);
    for (auto opId : graph.operations())
    {
        const auto origIdx = detail_pre::getOpAttr<int64_t>(graph, opId, originAttr);
        if (!origIdx || *origIdx < 0 || static_cast<std::size_t>(*origIdx) >= nodePiece.size())
            continue;
        const uint32_t d = getPieceDemand(nodePiece[static_cast<std::size_t>(*origIdx)]);
        opDemand[opId.index] = d;
        if (d != UINT32_MAX && isBankedOp[opId.index] == 0)
        {
            const auto kind = graph.opKind(opId);
            if (stateWrite(kind) && sp.writeEnConst[opId.index] == -1)
            {
                const auto ops = graph.opOperands(opId);
                const std::size_t enIdx = (kind == OpKind::kMemoryWritePort && !np1bModelActive) ? 1u : 0u;
                wolvrix::lib::grh::ValueId effEnVal =
                    (enIdx < ops.size()) ? ops[enIdx] : wolvrix::lib::grh::ValueId::invalid();
                if (foldClockGateActive && !ops.empty() &&
                    (!effEnVal.valid() || detail_pre::constBit(graph, effEnVal).value_or(false)))
                {
                    const auto clkOpnd = ops.back();
                    if (clkOpnd.valid() && clkOpnd.index < maxValIdx && sp.cgGateByClockVal[clkOpnd.index].valid())
                        effEnVal = sp.cgGateByClockVal[clkOpnd.index];
                }
                if (effEnVal.valid() && effEnVal.index < maxValIdx)
                    ++globalEnWriteCount[effEnVal.index];
            }
        }
    }

    // 4a. Static absorption of wide (>64-bit) priority/bitmask mux chains and >=16-leaf Mux1H table-read families,
    //     matching EmitGrhSimCpp::collectPriorityMuxChains(allowWideAndBitmask=true) + collectMux1HTableReads.
    struct OverrideOpCost
    {
        uint64_t fullWork = 0;
        uint64_t legWork = 0;
        double prior = 1.0;
        ValProv prov{};
        bool active = false;
    };
    std::vector<uint8_t> absorbedOp = sp.foldedCgOps;
    std::vector<uint32_t> absorbedRootOpIdx;
    if (outOpTable != nullptr)
        absorbedRootOpIdx.assign(maxOpIdx, UINT32_MAX);
    std::vector<uint8_t> coldOnlyOp(maxOpIdx, 0u);
    if (decoupleColdSinksActive)
    {
        std::vector<uint8_t> nonColdLiveVal(maxValIdx, 0u);
        for (auto v : graph.values())
        {
            if (v.valid() && v.index < maxValIdx)
            {
                const auto vObj = graph.getValue(v);
                if (vObj.isOutput() || vObj.isInout())
                    nonColdLiveVal[v.index] = 1u;
            }
        }
        auto isDecoupledColdSink = [&](wolvrix::lib::grh::OperationId id) -> bool {
            const auto k = graph.opKind(id);
            const auto edges = detail_pre::getOpAttr<std::vector<std::string>>(graph, id, "eventEdge");
            if (!edges || edges->size() != 1u || ((*edges)[0] != "posedge" && (*edges)[0] != "negedge"))
                return false;
            const auto ops = graph.opOperands(id);
            if (ops.empty() || !ops.back().valid() || graph.valueWidth(ops.back()) != 1)
                return false;
            if (k == OpKind::kSystemTask)
            {
                if (!graph.opResults(id).empty()) return false;
                const auto name = detail_pre::getOpAttr<std::string>(graph, id, "name").value_or("display");
                return name != "finish" && name != "fatal" && name != "stop";
            }
            if (k == OpKind::kDpicCall)
            {
                if (!graph.opResults(id).empty()) return false;
                const auto targetImport = detail_pre::getOpAttr<std::string>(graph, id, "targetImportSymbol");
                if (!targetImport || !coldAssertDpiImports.contains(*targetImport)) return false;
                const auto dirs = detail_pre::getOpAttr<std::vector<std::string>>(graph, id, "argsDirection");
                if (dirs)
                {
                    for (const auto &dir : *dirs)
                        if (dir != "input") return false;
                }
                return true;
            }
            return false;
        };
        for (auto opId : graph.operations())
        {
            if (absorbedOp[opId.index] != 0u) continue;
            const auto k = graph.opKind(opId);
            if (stateWrite(k) || ((k == OpKind::kSystemTask || k == OpKind::kDpicCall) && !isDecoupledColdSink(opId)))
            {
                for (auto u : graph.opOperands(opId))
                    if (u.valid() && u.index < maxValIdx) nonColdLiveVal[u.index] = 1u;
            }
        }
        for (std::size_t ti = sp.topoOps.size(); ti-- > 0;)
        {
            const auto opId = sp.topoOps[ti];
            if (absorbedOp[opId.index] != 0u) continue;
            const auto k = graph.opKind(opId);
            if (stateWrite(k) || k == OpKind::kSystemTask || k == OpKind::kDpicCall) continue;
            bool anyLive = false;
            for (auto r : graph.opResults(opId))
                if (r.valid() && r.index < maxValIdx && nonColdLiveVal[r.index] != 0u) anyLive = true;
            if (anyLive)
            {
                for (auto u : graph.opOperands(opId))
                    if (u.valid() && u.index < maxValIdx) nonColdLiveVal[u.index] = 1u;
            }
            else if (!graph.opResults(opId).empty())
            {
                coldOnlyOp[opId.index] = 1u;
            }
        }
    }
    std::vector<OverrideOpCost> overrideOp(maxOpIdx);
    if (mux1hTableReadActive)
    {
        std::vector<wolvrix::lib::grh::OperationId> valSingleUser(maxValIdx, wolvrix::lib::grh::OperationId::invalid());
        std::vector<uint32_t> valUserCount(maxValIdx, 0u);
        std::vector<uint8_t> valNonOutput(maxValIdx, 0u);
        for (auto v : graph.values())
        {
            if (!v.valid() || v.index >= maxValIdx || graph.valueType(v) != wolvrix::lib::grh::ValueType::Logic)
                continue;
            const auto vObj = graph.getValue(v);
            const auto users = vObj.users();
            valUserCount[v.index] = static_cast<uint32_t>(users.size());
            if (!vObj.isOutput() && !vObj.isInout())
            {
                valNonOutput[v.index] = 1u;
                if (users.size() == 1u)
                    valSingleUser[v.index] = users[0].operation;
            }
        }

        std::vector<uint8_t> isAllBitsEqual(maxValIdx, 0u);
        for (auto v : graph.values())
        {
            if (v.valid() && v.index < maxValIdx &&
                graph.valueType(v) == wolvrix::lib::grh::ValueType::Logic && graph.valueWidth(v) == 1)
                isAllBitsEqual[v.index] = 1u;
        }
        for (auto opId : sp.topoOps)
        {
            const auto res = graph.opResults(opId);
            if (res.size() != 1u || !res[0].valid() || res[0].index >= maxValIdx) continue;
            const auto r = res[0];
            if (graph.valueType(r) != wolvrix::lib::grh::ValueType::Logic) continue;
            const int32_t w = graph.valueWidth(r);
            if (w <= 0) continue;
            if (w == 1) { isAllBitsEqual[r.index] = 1u; continue; }
            if (graph.valueIsInput(r)) continue;
            const auto ops = graph.opOperands(opId);
            const auto k = graph.opKind(opId);
            bool eq = false;
            if (k == OpKind::kConstant)
            {
                if (const auto c = state_hold::parseConstant(graph, r))
                    eq = (c->countOnes() == 0 || c->countOnes() == c->getBitWidth());
            }
            else if ((k == OpKind::kAssign || k == OpKind::kNot) && ops.size() == 1u &&
                     ops[0].valid() && graph.valueWidth(ops[0]) == w)
            {
                eq = isAllBitsEqual[ops[0].index] != 0u;
            }
            else if (k == OpKind::kReplicate && ops.size() == 1u && ops[0].valid())
            {
                eq = isAllBitsEqual[ops[0].index] != 0u;
            }
            else if ((k == OpKind::kAnd || k == OpKind::kOr || k == OpKind::kXor || k == OpKind::kXnor) && !ops.empty())
            {
                eq = std::all_of(ops.begin(), ops.end(), [&](auto u) {
                    return u.valid() && graph.valueWidth(u) == w && isAllBitsEqual[u.index] != 0u;
                });
            }
            else if (k == OpKind::kMux && ops.size() == 3u && ops[0].valid() && graph.valueWidth(ops[0]) == 1 &&
                     ops[1].valid() && ops[2].valid() && graph.valueWidth(ops[1]) == w && graph.valueWidth(ops[2]) == w)
            {
                eq = (isAllBitsEqual[ops[1].index] != 0u) && (isAllBitsEqual[ops[2].index] != 0u);
            }
            else if (k == OpKind::kConcat && !ops.empty() && ops[0].valid() && isAllBitsEqual[ops[0].index] != 0u)
            {
                eq = std::all_of(ops.begin(), ops.end(), [&](auto u) { return u == ops[0]; });
            }
            if (eq) isAllBitsEqual[r.index] = 1u;
        }

        struct PeeledSel
        {
            wolvrix::lib::grh::ValueId value;
            bool selectOnTrue = true;
            bool isMaskWord0 = false;
        };
        const auto peelBroadcastMask = [&](wolvrix::lib::grh::ValueId maskVal, uint32_t reqDem) -> PeeledSel {
            bool selTrue = true;
            auto cur = maskVal;
            for (unsigned depth = 0; depth < 16; ++depth)
            {
                if (!cur.valid() || cur.index >= maxValIdx) break;
                if (graph.valueWidth(cur) == 1)
                    return {cur, selTrue, false};
                if (valNonOutput[cur.index] == 0u || graph.valueIsInput(cur)) break;
                const auto defId = graph.valueDef(cur);
                if (!defId.valid() || opDemand[defId.index] != reqDem) break;
                const auto dk = graph.opKind(defId);
                const auto dOps = graph.opOperands(defId);
                if ((dk == OpKind::kAssign || dk == OpKind::kReplicate || dk == OpKind::kSliceStatic) && dOps.size() == 1u)
                {
                    cur = dOps[0];
                    continue;
                }
                if (dk == OpKind::kNot && dOps.size() == 1u)
                {
                    selTrue = !selTrue;
                    cur = dOps[0];
                    continue;
                }
                if (dk == OpKind::kConcat && !dOps.empty() &&
                    std::all_of(dOps.begin(), dOps.end(), [&](auto v) { return v == dOps[0]; }))
                {
                    cur = dOps[0];
                    continue;
                }
                if (dk == OpKind::kMux && dOps.size() == 3u && dOps[0].valid() && graph.valueWidth(dOps[0]) == 1)
                {
                    const auto c1 = state_hold::parseConstant(graph, dOps[1]);
                    const auto c2 = state_hold::parseConstant(graph, dOps[2]);
                    if (c1 && c2)
                    {
                        if (c1->countOnes() == c1->getBitWidth() && c2->countOnes() == 0)
                            return {dOps[0], selTrue, false};
                        if (c1->countOnes() == 0 && c2->countOnes() == c2->getBitWidth())
                            return {dOps[0], !selTrue, false};
                    }
                }
                break;
            }
            return {cur, selTrue, true};
        };

        const auto evalLiveOperandsPriorAndProv = [&](std::span<const wolvrix::lib::grh::ValueId> liveOps)
            -> std::pair<double, ValProv>
        {
            double maxT = 0.0, maxC = 0.0;
            for (auto u : liveOps)
            {
                if (u.valid() && u.index < maxValIdx)
                {
                    maxT = std::max(maxT, sp.valTau[u.index]);
                    maxC = std::max(maxC, sp.coneTau[u.index]);
                }
            }
            double pr = std::clamp(0.65 * maxT + 0.35 * maxC, static_sparsity::kMinWakeupPrior, 1.0);
            ValProv pv = mergeValProvs(liveOps);
            if (pv.empty())
            {
                pv.fixedMask = 1u;
                pr = static_sparsity::kMinWakeupPrior;
            }
            return {pr, pv};
        };

        std::unordered_set<uint32_t> liveOverrideValIds;

        // Pass A: Wide (>64-bit) priority-mux & bitmask-mux chains
        struct ParsedWideStage
        {
            PeeledSel cond;
            wolvrix::lib::grh::ValueId trueVal;
            wolvrix::lib::grh::ValueId falseVal;
            std::vector<wolvrix::lib::grh::OperationId> internals;
            bool isBitmask = false;
        };
        const auto parseWideMuxStage = [&](wolvrix::lib::grh::OperationId cid, int32_t width, uint32_t reqDem)
            -> std::optional<ParsedWideStage>
        {
            const auto cRes = graph.opResults(cid);
            if (cRes.size() != 1u || !cRes[0].valid() || graph.valueWidth(cRes[0]) != width)
                return std::nullopt;
            const auto cOps = graph.opOperands(cid);
            const auto ck = graph.opKind(cid);
            if (ck == OpKind::kMux && cOps.size() == 3u &&
                cOps[0].valid() && graph.valueWidth(cOps[0]) == 1 &&
                cOps[1].valid() && graph.valueWidth(cOps[1]) == width &&
                cOps[2].valid() && graph.valueWidth(cOps[2]) == width)
            {
                return ParsedWideStage{{cOps[0], true, false}, cOps[1], cOps[2], {}, false};
            }
            if (ck != OpKind::kOr || cOps.size() != 2u || !cOps[0].valid() || !cOps[1].valid())
                return std::nullopt;
            const auto singleDefFor = [&](wolvrix::lib::grh::ValueId v, wolvrix::lib::grh::OperationId expUser)
                -> wolvrix::lib::grh::OperationId
            {
                if (!v.valid() || v.index >= maxValIdx || graph.valueWidth(v) != width ||
                    valSingleUser[v.index] != expUser || graph.valueIsInput(v))
                    return wolvrix::lib::grh::OperationId::invalid();
                const auto def = graph.valueDef(v);
                if (!def.valid() || opDemand[def.index] != reqDem ||
                    absorbedOp[def.index] != 0u || overrideOp[def.index].active)
                    return wolvrix::lib::grh::OperationId::invalid();
                return def;
            };
            const auto and0 = singleDefFor(cOps[0], cid);
            const auto and1 = singleDefFor(cOps[1], cid);
            if (!and0.valid() || !and1.valid() || and0 == and1 ||
                graph.opKind(and0) != OpKind::kAnd || graph.opKind(and1) != OpKind::kAnd)
                return std::nullopt;
            const auto a0Ops = graph.opOperands(and0);
            const auto a1Ops = graph.opOperands(and1);
            if (a0Ops.size() != 2u || a1Ops.size() != 2u) return std::nullopt;

            const auto tryMatch = [&](wolvrix::lib::grh::OperationId posId,
                                      std::span<const wolvrix::lib::grh::ValueId> posOps,
                                      wolvrix::lib::grh::OperationId negId,
                                      std::span<const wolvrix::lib::grh::ValueId> negOps)
                -> std::optional<ParsedWideStage>
            {
                for (std::size_t mi = 0; mi < 2u; ++mi)
                {
                    const auto maskV = posOps[mi];
                    const auto trueV = posOps[1u - mi];
                    if (!maskV.valid() || !trueV.valid() || maskV.index >= maxValIdx ||
                        isAllBitsEqual[maskV.index] == 0u || graph.valueWidth(trueV) != width)
                        continue;
                    for (std::size_t ni = 0; ni < 2u; ++ni)
                    {
                        const auto notMaskV = negOps[ni];
                        const auto falseV = negOps[1u - ni];
                        if (!falseV.valid() || graph.valueWidth(falseV) != width) continue;
                        const auto notId = singleDefFor(notMaskV, negId);
                        if (!notId.valid() || graph.opKind(notId) != OpKind::kNot) continue;
                        const auto nOps = graph.opOperands(notId);
                        if (nOps.size() == 1u && nOps[0] == maskV)
                        {
                            return ParsedWideStage{
                                peelBroadcastMask(maskV, reqDem), trueV, falseV, {posId, negId, notId}, true};
                        }
                    }
                }
                return std::nullopt;
            };
            if (auto m0 = tryMatch(and0, a0Ops, and1, a1Ops)) return m0;
            return tryMatch(and1, a1Ops, and0, a0Ops);
        };

        for (std::size_t ti = sp.topoOps.size(); ti-- > 0;)
        {
            const auto rootId = sp.topoOps[ti];
            const uint32_t reqDem = opDemand[rootId.index];
            if (reqDem == UINT32_MAX || absorbedOp[rootId.index] != 0u || overrideOp[rootId.index].active)
                continue;
            const auto rRes = graph.opResults(rootId);
            if (rRes.size() != 1u || !rRes[0].valid()) continue;
            const int32_t width = graph.valueWidth(rRes[0]);
            if (width <= 64 || graph.valueType(rRes[0]) != wolvrix::lib::grh::ValueType::Logic) continue;
            auto stage = parseWideMuxStage(rootId, width, reqDem);
            if (!stage) continue;

            std::vector<wolvrix::lib::grh::OperationId> members;
            std::vector<wolvrix::lib::grh::OperationId> internals;
            std::vector<wolvrix::lib::grh::ValueId> liveOps;
            bool anyBitmask = false;
            auto curId = rootId;
            while (true)
            {
                members.push_back(curId);
                anyBitmask |= stage->isBitmask;
                internals.insert(internals.end(), stage->internals.begin(), stage->internals.end());
                const std::array<wolvrix::lib::grh::ValueId, 2> arms{stage->trueVal, stage->falseVal};
                wolvrix::lib::grh::OperationId contId = wolvrix::lib::grh::OperationId::invalid();
                std::optional<ParsedWideStage> nextStage;
                std::size_t contIdx = 1u;
                for (std::size_t idxChoice : {1u, 0u})
                {
                    const auto v = arms[idxChoice];
                    if (!v.valid() || v.index >= maxValIdx || valSingleUser[v.index] != curId || graph.valueIsInput(v))
                        continue;
                    const auto def = graph.valueDef(v);
                    if (!def.valid() || opDemand[def.index] != reqDem ||
                        absorbedOp[def.index] != 0u || overrideOp[def.index].active)
                        continue;
                    if (auto ns = parseWideMuxStage(def, width, reqDem))
                    {
                        contId = def;
                        nextStage = std::move(ns);
                        contIdx = idxChoice;
                        break;
                    }
                }
                liveOps.push_back(stage->cond.value);
                liveOps.push_back(arms[1u - contIdx]);
                if (!contId.valid())
                {
                    liveOps.push_back(arms[contIdx]);
                    break;
                }
                curId = contId;
                stage = std::move(nextStage);
            }
            if (!anyBitmask && members.size() < 2u) continue;

            for (std::size_t j = 1; j < members.size(); ++j)
            {
                absorbedOp[members[j].index] = 1u;
                if (outOpTable != nullptr) absorbedRootOpIdx[members[j].index] = rootId.index;
            }
            for (auto intOp : internals)
            {
                absorbedOp[intOp.index] = 1u;
                if (outOpTable != nullptr) absorbedRootOpIdx[intOp.index] = rootId.index;
            }
            for (auto lv : liveOps) if (lv.valid()) liveOverrideValIds.insert(lv.index);

            const auto [pr, pv] = evalLiveOperandsPriorAndProv(liveOps);
            const uint64_t nArms = static_cast<uint64_t>(members.size());
            overrideOp[rootId.index] = OverrideOpCost{
                .fullWork = nArms + detail_pre::effWords(width),
                .legWork = 1ULL + nArms / 2ULL,
                .prior = pr,
                .prov = pv,
                .active = true,
            };
        }

        // Pass B: >=16-leaf Mux1H OR-trees grouped into selector families per piece demand
        using SelTuple = std::tuple<uint32_t, uint8_t, uint8_t>;
        struct FamKey
        {
            uint32_t demand = 0;
            std::vector<SelTuple> sels;
            bool operator<(const FamKey &o) const
            {
                if (demand != o.demand) return demand < o.demand;
                return sels < o.sels;
            }
        };
        std::set<FamKey> seenMux1HFamilies;
        struct CandMux1H
        {
            wolvrix::lib::grh::OperationId rootOp;
            uint32_t demand = 0;
            int32_t width = 1;
            std::vector<SelTuple> selKey;
            std::vector<wolvrix::lib::grh::ValueId> selVals;
            std::vector<wolvrix::lib::grh::ValueId> dataVals;
            std::vector<wolvrix::lib::grh::OperationId> internals;
        };
        std::vector<CandMux1H> mux1hCands;
        for (std::size_t ti = sp.topoOps.size(); ti-- > 0;)
        {
            const auto rootId = sp.topoOps[ti];
            const uint32_t reqDem = opDemand[rootId.index];
            if (reqDem == UINT32_MAX || absorbedOp[rootId.index] != 0u || overrideOp[rootId.index].active)
                continue;
            if (graph.opKind(rootId) != OpKind::kOr) continue;
            const auto rOps = graph.opOperands(rootId);
            const auto rRes = graph.opResults(rootId);
            if (rOps.size() != 2u || rRes.size() != 1u || !rRes[0].valid() ||
                graph.valueType(rRes[0]) != wolvrix::lib::grh::ValueType::Logic)
                continue;
            const int32_t width = graph.valueWidth(rRes[0]);
            if (width < 1) continue;

            namespace mh = wolvrix::lib::mux1h;
            auto read = mh::analyze(graph, rootId,
                [&](auto id, auto) {
                    return opDemand[id.index] == reqDem && !absorbedOp[id.index] && !overrideOp[id.index].active;
                },
                [&](auto v) { return state_hold::isConstantZero(graph, v); },
                [&](auto, auto lhs, auto rhs) -> std::optional<mh::Arm> {
                    const bool right = isAllBitsEqual[rhs.index] != 0u;
                    if (!right && !isAllBitsEqual[lhs.index]) return std::nullopt;
                    const auto sel = peelBroadcastMask(right ? rhs : lhs, reqDem);
                    return mh::Arm{{sel.value, sel.selectOnTrue, sel.isMaskWord0}, right ? lhs : rhs};
                });
            if (!read) continue;
            struct LeafItem
            {
                mh::Selector sel;
                wolvrix::lib::grh::ValueId data;
            };
            std::vector<LeafItem> leaves;
            leaves.reserve(read->arms.size());
            for (auto &arm : read->arms)
            {
                const bool canSwap = arm.interchangeable && (outOpTable || !arm.fromMux);
                if (canSwap && valUserCount[arm.selector.value.index] < 2u && valUserCount[arm.data.index] >= 2u)
                    std::swap(arm.selector.value, arm.data);
                leaves.push_back({arm.selector, arm.data});
            }
            auto &treeInternals = read->internals;
            std::sort(leaves.begin(), leaves.end(), [](const LeafItem &a, const LeafItem &b) {
                if (a.sel.value.index != b.sel.value.index) return a.sel.value.index < b.sel.value.index;
                if (a.sel.selectOnTrue != b.sel.selectOnTrue) return a.sel.selectOnTrue > b.sel.selectOnTrue;
                return a.sel.isMaskWord0 < b.sel.isMaskWord0;
            });
            bool uniqueSels = true;
            for (std::size_t j = 1; j < leaves.size(); ++j)
            {
                if (leaves[j].sel.value.index == leaves[j - 1].sel.value.index &&
                    leaves[j].sel.selectOnTrue == leaves[j - 1].sel.selectOnTrue &&
                    leaves[j].sel.isMaskWord0 == leaves[j - 1].sel.isMaskWord0)
                {
                    uniqueSels = false;
                    break;
                }
            }
            if (!uniqueSels) continue;

            for (auto intOp : treeInternals)
            {
                absorbedOp[intOp.index] = 1u;
                if (outOpTable != nullptr) absorbedRootOpIdx[intOp.index] = rootId.index;
            }
            CandMux1H cand;
            cand.rootOp = rootId;
            cand.demand = reqDem;
            cand.width = width;
            cand.internals = std::move(treeInternals);
            cand.selKey.reserve(leaves.size());
            cand.selVals.reserve(leaves.size());
            cand.dataVals.reserve(leaves.size());
            for (const auto &lf : leaves)
            {
                cand.selKey.emplace_back(lf.sel.value.index,
                                         static_cast<uint8_t>(lf.sel.selectOnTrue ? 1u : 0u),
                                         static_cast<uint8_t>(lf.sel.isMaskWord0 ? 1u : 0u));
                cand.selVals.push_back(lf.sel.value);
                cand.dataVals.push_back(lf.data);
            }
            overrideOp[rootId.index].active = true;
            mux1hCands.push_back(std::move(cand));
        }

        std::reverse(mux1hCands.begin(), mux1hCands.end());
        // Before slot assignment only structural facts are available. Group
        // same-word slices and the remaining packable selectors independently.
        // A family shares selector setup, but pays each result gather separately.
        using Value = wolvrix::lib::grh::ValueId;
        using Word = std::pair<uint32_t, uint32_t>;
        const auto wordBit = [&](Value v) -> std::optional<std::pair<Word, uint32_t>> {
            if (graph.valueWidth(v) != 1) return std::nullopt;
            auto def = graph.valueDef(v);
            if (!def.valid() || graph.opKind(def) != OpKind::kSliceStatic) return std::nullopt;
            const auto ops = graph.opOperands(def);
            if (ops.size() != 1 || graph.valueWidth(ops[0]) < 4) return std::nullopt;
            const auto lo = detail_pre::getOpAttr<int64_t>(graph, def, "sliceStart").value_or(0);
            const auto hi = detail_pre::getOpAttr<int64_t>(graph, def, "sliceEnd").value_or(lo);
            if (hi != lo || lo < 0 || lo >= graph.valueWidth(ops[0])) return std::nullopt;
            return std::pair{Word{ops[0].index, static_cast<uint32_t>(lo / 64)}, static_cast<uint32_t>(lo % 64)};
        };
        std::map<FamKey, std::vector<const CandMux1H *>> families;
        std::unordered_map<uint32_t, uint64_t> scanByRoot;
        if (outOpTable && !mux1hCands.empty())
        {
            tableWeights.node.assign(nodePiece.size(), UINT32_MAX);
            for (const auto &cand : mux1hCands)
                families[{cand.demand, cand.selKey}].push_back(&cand);
            for (const auto &[key, members] : families)
            {
                const auto &first = *members.front();
                std::map<Word, std::vector<std::size_t>> words;
                std::map<Word, uint64_t> bits;
                std::vector<std::size_t> packed;
                for (std::size_t i = 0; i < first.selVals.size(); ++i)
                {
                    const auto bit = wordBit(first.selVals[i]);
                    if (bit && std::get<1>(key.sels[i]) && !std::get<2>(key.sels[i]) &&
                        !(bits[bit->first] & (UINT64_C(1) << bit->second)))
                    {
                        words[bit->first].push_back(i);
                        bits[bit->first] |= UINT64_C(1) << bit->second;
                    }
                    else packed.push_back(i);
                }
                double units = 0.0;
                const auto charge = [&](const std::vector<std::size_t> &indices, bool sliced) {
                    if (indices.empty()) return;
                    wolvrix::lib::mux1h::ScanCost cost;
                    for (const auto *member : members)
                    {
                        bool constant = true;
                        bool direct = member->width == 1 && indices.size() <= 64;
                        std::set<Word> sources;
                        for (std::size_t k = 0; k < indices.size(); ++k)
                        {
                            const auto j = indices[k];
                            const auto data = member->dataVals[j];
                            const auto def = graph.valueDef(data);
                            constant &= def.valid() && graph.opKind(def) == OpKind::kConstant;
                            if (direct)
                            {
                                const auto db = wordBit(data);
                                const auto sb = wordBit(first.selVals[j]);
                                if (!db || db->second != (sliced ? sb.value().second : k)) direct = false;
                                else sources.insert(db->first);
                            }
                        }
                        if (direct) cost.directMask(sources.size());
                        else if (constant) cost.table();
                        else cost.gather(indices.size());
                    }
                    units += cost.units(sliced, indices.size());
                };
                for (const auto &[word, group] : words)
                {
                    if (group.size() >= 4) charge(group, true);
                    else packed.insert(packed.end(), group.begin(), group.end());
                }
                if (packed.size() >= 4) charge(packed, false);
                else units += packed.size();
                const auto scan = static_cast<uint64_t>(std::llround(units));
                for (std::size_t i = 0; i < members.size(); ++i)
                    scanByRoot[members[i]->rootOp.index] = scan / members.size() + (i < scan % members.size());
            }
        }
        for (const auto &cand : mux1hCands)
        {
            const bool isFirstInFamily = seenMux1HFamilies.insert(FamKey{cand.demand, cand.selKey}).second;
            uint64_t scanOps = 0;
            if (outOpTable) scanOps = scanByRoot.at(cand.rootOp.index);
            else if (isFirstInFamily)
            {
                uint64_t packedSels = 0, unpackedSels = 0;
                for (std::size_t j = 0; j < cand.selVals.size(); ++j)
                {
                    const auto sv = cand.selVals[j];
                    const bool isPlainTrue1b =
                        sv.valid() && sv.index < maxValIdx && graph.valueWidth(sv) == 1 &&
                        std::get<1>(cand.selKey[j]) != 0u && std::get<2>(cand.selKey[j]) == 0u &&
                        !graph.valueIsInput(sv);
                    bool inBoolSlot = false;
                    if (isPlainTrue1b && valUserCount[sv.index] >= 2u)
                    {
                        const auto sDef = graph.valueDef(sv);
                        if (sDef.valid() && graph.opKind(sDef) != OpKind::kRegisterReadPort &&
                            graph.opKind(sDef) != OpKind::kLatchReadPort)
                        {
                            inBoolSlot = true;
                        }
                    }
                    if (inBoolSlot) ++packedSels;
                    else ++unpackedSels;
                }
                scanOps = (packedSels + 7ULL) / 8ULL + (unpackedSels + 1ULL) / 2ULL;
            }
            std::vector<wolvrix::lib::grh::ValueId> liveOps;
            liveOps.reserve(cand.selVals.size() + cand.dataVals.size());
            liveOps.insert(liveOps.end(), cand.selVals.begin(), cand.selVals.end());
            liveOps.insert(liveOps.end(), cand.dataVals.begin(), cand.dataVals.end());
            for (auto lv : liveOps) if (lv.valid()) liveOverrideValIds.insert(lv.index);

            const auto [pr, pv] = evalLiveOperandsPriorAndProv(liveOps);
            overrideOp[cand.rootOp.index] = OverrideOpCost{
                .fullWork = scanOps + 1ULL + detail_pre::effWords(cand.width),
                .legWork = isFirstInFamily ? 2ULL : 1ULL,
                .prior = pr,
                .prov = pv,
                .active = true,
            };
            if (outOpTable)
            {
                const auto record = [&](auto id, uint32_t weight) {
                    const auto node = detail_pre::getOpAttr<int64_t>(graph, id, originAttr);
                    if (node && *node >= 0 && static_cast<std::size_t>(*node) < nodePiece.size())
                        tableWeights.node[*node] = weight;
                };
                record(cand.rootOp, static_cast<uint32_t>(overrideOp[cand.rootOp.index].fullWork));
                for (const auto op : cand.internals) record(op, 0);
                ++tableWeights.roots;
                tableWeights.absorbed += cand.internals.size();
            }
        }
        if (!tableWeights.node.empty())
        {
            // Closure weights combine computation with a communication proxy.
            // Replace just the computation, leaving the communication term intact.
            std::map<uint32_t, int64_t> delta;
            for (std::size_t n = 0; n < tableWeights.node.size(); ++n)
            {
                const auto weight = tableWeights.node[n];
                if (weight == UINT32_MAX || nodePiece[n] == UINT32_MAX) continue;
                delta[nodePiece[n]] += static_cast<int64_t>(weight) - extract.nodeWeights[n];
            }
            for (const auto &[piece, diff] : delta)
            {
                if (extract.model.pieces[piece].atoms.size() < 2) continue;
                const auto work = std::max<int64_t>(1, extract.pieceWeights[piece] + diff);
                extract.hyperWeights[piece] = static_cast<uint32_t>(
                    std::min<int64_t>(INT_MAX, work + extract.edgeWeights[piece]));
            }
            std::cout << "MUX1H_NORMALIZE roots=" << tableWeights.roots
                      << " internals=" << tableWeights.absorbed << " families=" << families.size()
                      << " pieces=" << delta.size() << std::endl;
        }

        // Dead local broadcast-mask / intermediate op cleanup (matching absorbDeadLocalChainOps)
        if (!liveOverrideValIds.empty())
        {
            std::unordered_set<uint32_t> liveValIds = liveOverrideValIds;
            for (std::size_t ti = sp.topoOps.size(); ti-- > 0;)
            {
                const auto opId = sp.topoOps[ti];
                if (absorbedOp[opId.index] != 0u || overrideOp[opId.index].active) continue;
                const auto k = graph.opKind(opId);
                const auto res = graph.opResults(opId);
                bool canDrop = (res.size() == 1u && res[0].valid() && res[0].index < maxValIdx &&
                                valNonOutput[res[0].index] != 0u && !liveValIds.contains(res[0].index) &&
                                k != OpKind::kRegisterReadPort && k != OpKind::kLatchReadPort &&
                                k != OpKind::kMemoryReadPort && k != OpKind::kDpicCall &&
                                k != OpKind::kSystemTask && k != OpKind::kConstant && !stateWrite(k));
                if (canDrop)
                {
                    const auto vObj = graph.getValue(res[0]);
                    for (const auto &u : vObj.users())
                    {
                        if (!u.operation.valid() || u.operation.index >= maxOpIdx ||
                            (absorbedOp[u.operation.index] == 0u && !overrideOp[u.operation.index].active))
                        {
                            canDrop = false;
                            break;
                        }
                    }
                }
                if (canDrop)
                {
                    absorbedOp[opId.index] = 1u;
                }
                else
                {
                    for (auto opnd : graph.opOperands(opId))
                        if (opnd.valid()) liveValIds.insert(opnd.index);
                }
            }
        }
    }

    struct DemFixedAcc
    {
        uint64_t exp0 = 0, exp1 = 0, raw0 = 0, raw1 = 0, leg0 = 0, leg1 = 0, staticFull = 0;
    };
    std::vector<DemFixedAcc> fixedAcc;
    fixedAcc.reserve(524288);

    using CondKey = std::tuple<uint32_t, uint32_t, uint32_t, uint8_t>;
    struct CondAcc
    {
        uint64_t expWork = 0, rawWork = 0, legWork = 0;
        int32_t index = -1;
    };
    std::map<CondKey, CondAcc> condMap;

    std::vector<uint32_t> opIdxToRec;
    std::vector<wolvrix::lib::grh::OperationId> recToOpId;
    struct PendingWriteLinks
    {
        uint32_t recIdx = 0;
        uint32_t dataOpIdx = UINT32_MAX;
        uint32_t enOpIdx = UINT32_MAX;
    };
    std::vector<PendingWriteLinks> pendingWriteLinks;
    // Map nodes stay valid as new conditions are inserted. Save the node
    // directly so finalizing the op table needs no second map or key lookup.
    std::vector<std::pair<uint32_t, const CondAcc *>> pendingCondRecs;
    std::unordered_map<std::string, uint32_t> firstWriteRecByStateSym;
    if (outOpTable != nullptr)
    {
        outOpTable->ops.clear();
        outOpTable->values.clear();
        outOpTable->valueReaderOpRecs.clear();
        outOpTable->ops.reserve(4194304);
        opIdxToRec.assign(maxOpIdx, UINT32_MAX);
        recToOpId.reserve(4194304);
        pendingWriteLinks.reserve(327680);
        pendingCondRecs.reserve(2097152);
        firstWriteRecByStateSym.reserve(262144);
    }

    for (auto opId : graph.operations())
    {
        if (absorbedOp[opId.index] != 0u) continue;
        const uint32_t d = opDemand[opId.index];
        if (d == UINT32_MAX) continue;

        const auto kind = graph.opKind(opId);
        if (kind == OpKind::kDpicCall)
        {
            if (outOpTable != nullptr)
            {
                uint64_t ioBits = 0;
                for (auto u : graph.opOperands(opId))
                    if (u.valid()) ioBits += static_cast<uint64_t>(graph.valueWidth(u));
                for (auto r : graph.opResults(opId))
                    if (r.valid()) ioBits += static_cast<uint64_t>(graph.valueWidth(r));
                const uint32_t recIdx = static_cast<uint32_t>(outOpTable->ops.size());
                opIdxToRec[opId.index] = recIdx;
                recToOpId.push_back(opId);
                postcut_pgo::OpTableRecord rec{};
                rec.opSymHash = postcut_pgo::fnv1a64(graph.symbolText(graph.operationSymbol(opId)));
                rec.demandId = d;
                rec.condItemIdx = -1;
                rec.bodyWork = static_cast<uint32_t>(std::min<uint64_t>(ioBits, UINT32_MAX));
                rec.staticExpWork = 0u;
                rec.dataProducerRec = UINT32_MAX;
                rec.auxLinkRec = UINT32_MAX;
                rec.fixedMask = 0u;
                rec.flags = static_cast<uint8_t>(postcut_pgo::OpPgoClass::kDpicCall);
                outOpTable->ops.push_back(rec);
            }
            continue;
        }
        const bool isWrite = stateWrite(kind);
        uint64_t fullWork = 0, legWork = 0, combRaw = 0, expWork = 0;
        double prior = 1.0;
        ValProv prov{};

        postcut_pgo::OpPgoClass pgoCls = postcut_pgo::OpPgoClass::kCompute;
        bool pgoIsMem = false;
        bool pgoIsColdDecoupled = false;
        uint32_t pgoBodyWork = 0;
        uint16_t pgoEnGroup = 1;
        float pgoStaticPrior = 1.0f;
        float pgoStaticFlip = 0.0f;
        float pgoStaticAuxTau = 0.0f;
        float pgoStaticDataTau = 0.0f;
        uint32_t pgoDataOpIdx = UINT32_MAX;
        uint32_t pgoEnOpIdx = UINT32_MAX;
        std::optional<std::string> writeStateSym;

        if (overrideOp[opId.index].active)
        {
            const auto &ov = overrideOp[opId.index];
            fullWork = ov.fullWork;
            legWork = ov.legWork;
            combRaw = fullWork;
            prior = ov.prior;
            prov = ov.prov;
            expWork = std::max<uint64_t>(
                1ULL, static_cast<uint64_t>(std::llround(static_cast<double>(static_sparsity::kFixedPointScale * fullWork) * prior)));
            pgoBodyWork = static_cast<uint32_t>(std::min<uint64_t>(fullWork, UINT32_MAX));
            pgoStaticPrior = static_cast<float>(prior);
        }
        else if (isWrite)
        {
            if (isBankedOp[opId.index] != 0u || sp.writeEnConst[opId.index] == 0) continue;
            const auto ops = graph.opOperands(opId);
            const bool isMem = (kind == OpKind::kMemoryWritePort);
            const std::size_t enIdx = (isMem && !np1bModelActive) ? 1u : 0u;
            const std::size_t dataIdx = isMem ? 2u : 1u;
            const std::size_t maskIdx = isMem ? 3u : 2u;
            const int32_t dBits = (dataIdx < ops.size() && ops[dataIdx].valid()) ? graph.valueWidth(ops[dataIdx]) : 1;
            const uint64_t wWords = detail_pre::effWords(dBits);
            fullWork = 2ULL + wWords;
            legWork = 1ULL;
            combRaw = fullWork;

            const char *key = isMem ? "memSymbol"
                            : (kind == OpKind::kLatchWritePort ? "latchSymbol" : "regSymbol");
            const auto sym = detail_pre::getOpAttr<std::string>(graph, opId, key);
            if (outOpTable != nullptr) writeStateSym = sym;

            bool maskAllOnes = !(maskIdx < ops.size() && ops[maskIdx].valid());
            if (!maskAllOnes)
            {
                if (const auto cm = state_hold::parseConstant(graph, ops[maskIdx]))
                    maskAllOnes = (cm->countOnes() == cm->getBitWidth());
            }
            const bool sparseDirtyEligible =
                sparseCommitDirtyActive && kind == OpKind::kRegisterWritePort &&
                dBits > 0 && dBits <= 64 && maskAllOnes &&
                sym && regWritePortCount[*sym] == 1u;

            uint32_t enGroup = 1u;
            wolvrix::lib::grh::ValueId effEnVal =
                (enIdx < ops.size()) ? ops[enIdx] : wolvrix::lib::grh::ValueId::invalid();
            if (foldClockGateActive && !ops.empty() &&
                (!effEnVal.valid() || detail_pre::constBit(graph, effEnVal).value_or(false)))
            {
                const auto clkOpnd = ops.back();
                if (clkOpnd.valid() && clkOpnd.index < maxValIdx && sp.cgGateByClockVal[clkOpnd.index].valid())
                    effEnVal = sp.cgGateByClockVal[clkOpnd.index];
            }
            if (effEnVal.valid() && effEnVal.index < maxValIdx)
                enGroup = std::max<uint32_t>(1u, std::min<uint32_t>(64u, globalEnWriteCount[effEnVal.index]));

            if (outOpTable != nullptr)
            {
                if (dataIdx < ops.size() && ops[dataIdx].valid() && !graph.valueIsInput(ops[dataIdx]))
                {
                    const auto dDef = graph.valueDef(ops[dataIdx]);
                    if (dDef.valid() && dDef.index < maxOpIdx) pgoDataOpIdx = dDef.index;
                }
                if (effEnVal.valid() && !graph.valueIsInput(effEnVal))
                {
                    const auto eDef = graph.valueDef(effEnVal);
                    if (eDef.valid() && eDef.index < maxOpIdx) pgoEnOpIdx = eDef.index;
                }
            }

            pgoIsMem = isMem;
            pgoBodyWork = static_cast<uint32_t>(std::min<uint64_t>(wWords, UINT32_MAX));
            pgoEnGroup = static_cast<uint16_t>(enGroup);
            pgoStaticFlip = static_cast<float>(isMem ? 0.0 : sp.writeFlipProb[opId.index]);

            double expOps = 0.0;
            if (sparseDirtyEligible)
            {
                combRaw = 1ULL;
                const double dataTau =
                    (dataIdx < ops.size() && ops[dataIdx].valid() && ops[dataIdx].index < maxValIdx)
                        ? sp.valTau[ops[dataIdx].index]
                        : 0.05;
                if (sp.writeEnConst[opId.index] == 1)
                {
                    const double pChunk = 1.0 - std::pow(1.0 - std::clamp(dataTau, 0.0, 1.0), 16);
                    expOps = (2.0 / 1024.0) + dataTau +
                             pChunk * static_cast<double>(1ULL + 2ULL * wWords) +
                             3.0 * sp.writeFlipProb[opId.index];
                    pgoCls = postcut_pgo::OpPgoClass::kWriteSparseConst;
                    pgoStaticPrior = static_cast<float>(dataTau);
                    pgoStaticDataTau = static_cast<float>(dataTau);
                }
                else
                {
                    const double enTau = sp.writeEnTau[opId.index];
                    const double execProb =
                        std::min(sp.writeEnProb[opId.index], std::max(dataTau, sp.writeFlipProb[opId.index]));
                    expOps = (3.0 / (64.0 * static_cast<double>(enGroup))) +
                             (enTau + dataTau) / static_cast<double>(enGroup) +
                             execProb * static_cast<double>(1ULL + 2ULL * wWords) +
                             3.0 * sp.writeFlipProb[opId.index];
                    pgoCls = postcut_pgo::OpPgoClass::kWriteSparseGuarded;
                    pgoStaticPrior = static_cast<float>(sp.writeEnProb[opId.index]);
                    pgoStaticAuxTau = static_cast<float>(enTau);
                    pgoStaticDataTau = static_cast<float>(dataTau);
                }
            }
            else if (sp.writeEnConst[opId.index] == 1)
            {
                expOps = isMem
                    ? static_cast<double>(2ULL + wWords)
                    : (static_cast<double>(1ULL + 2ULL * wWords) + 3.0 * sp.writeFlipProb[opId.index]);
                pgoCls = postcut_pgo::OpPgoClass::kWriteConstEn;
                pgoStaticPrior = 1.0f;
            }
            else
            {
                // GrhSIM C++ groups writes sharing the identical enable ValueId under a single outer `if (unlikely(en))`,
                // whereas distinct per-byte/per-entry enable wires (enGroup == 1) emit an independent load+branch per port.
                const double enCheckOps = 2.0 / static_cast<double>(enGroup);
                expOps = enCheckOps +
                    sp.writeEnProb[opId.index] * static_cast<double>(isMem ? (2ULL + wWords) : (1ULL + 2ULL * wWords)) +
                    (isMem ? 0.0 : 3.0 * sp.writeFlipProb[opId.index]);
                pgoCls = postcut_pgo::OpPgoClass::kWriteGuarded;
                pgoStaticPrior = static_cast<float>(sp.writeEnProb[opId.index]);
                pgoStaticAuxTau = static_cast<float>(sp.writeEnTau[opId.index]);
            }
            expWork = std::max<uint64_t>(
                1ULL, static_cast<uint64_t>(std::llround(static_cast<double>(static_sparsity::kFixedPointScale) * expOps)));

            prov.fixedMask = (kind == OpKind::kLatchWritePort || (sym && stateIsNegedge.contains(*sym))) ? 2u : 1u;
        }
        else
        {
            std::tie(fullWork, legWork) = detail_pre::estimateOpUnits(graph, opId, false);
            if (fullWork == 0) continue;
            combRaw = fullWork;

            const auto ops = graph.opOperands(opId);
            double maxT = 0.0, maxC = 0.0;
            for (auto u : ops)
            {
                if (u.valid() && u.index < maxValIdx)
                {
                    maxT = std::max(maxT, sp.valTau[u.index]);
                    maxC = std::max(maxC, sp.coneTau[u.index]);
                }
            }
            ValProv extraMemProv{};
            if (kind == OpKind::kMemoryReadPort)
            {
                if (const auto memSym = detail_pre::getOpAttr<std::string>(graph, opId, "memSymbol"))
                {
                    if (!stateIsBanked.contains(*memSym))
                    {
                        const double memT = sp.stateTau.contains(*memSym) ? sp.stateTau.at(*memSym) : 0.25;
                        maxT = std::max(maxT, memT * 0.25);
                        maxC = std::max(maxC, memT * 0.25);
                        if (const auto it = stateOwners.find(*memSym); it != stateOwners.end())
                        {
                            if (it->second < m.atomCount)
                            {
                                const uint32_t single = internOwners({it->second});
                                if (stateIsNegedge.contains(*memSym)) extraMemProv.negSet = single;
                                else extraMemProv.posSet = single;
                            }
                        }
                        else
                        {
                            extraMemProv.fixedMask = 1u;
                        }
                    }
                }
            }
            // Cluster-level wakeup blends direct operand transition (65%) and active cone ceiling (35%)
            prior = std::clamp(0.65 * maxT + 0.35 * maxC, static_sparsity::kMinWakeupPrior, 1.0);
            if (coldOnlyOp[opId.index] != 0u && maxT <= static_sparsity::kMinSignalProb)
            {
                combRaw = 0ULL;
                prior = static_sparsity::kMinWakeupPrior;
                pgoIsColdDecoupled = true;
            }
            prov = mergeValProvs(ops, extraMemProv);
            if (prov.empty())
            {
                prov.fixedMask = 1u;
                prior = static_sparsity::kMinWakeupPrior;
            }
            expWork = std::max<uint64_t>(
                1ULL, static_cast<uint64_t>(std::llround(static_cast<double>(static_sparsity::kFixedPointScale * fullWork) * prior)));
            pgoBodyWork = static_cast<uint32_t>(std::min<uint64_t>(fullWork, UINT32_MAX));
            pgoStaticPrior = static_cast<float>(prior);
        }

        if (d >= fixedAcc.size()) fixedAcc.resize(d + 1);
        auto &fa = fixedAcc[d];
        fa.staticFull += combRaw;

        const CondAcc *condition = nullptr;
        uint8_t effFixedMask = 0;
        if (prov.posSet == 0 && prov.negSet == 0)
        {
            if (prov.fixedMask & 1u) { fa.exp0 += expWork; fa.raw0 += combRaw; fa.leg0 += legWork; }
            if (prov.fixedMask & 2u) { fa.exp1 += expWork; fa.raw1 += combRaw; fa.leg1 += legWork; }
            effFixedMask = prov.fixedMask;
        }
        else if (demVecs[d].size() == 1 && prov.negSet == 0 &&
                 ownerVecs[prov.posSet].size() == 1 && ownerVecs[prov.posSet][0] == demVecs[d][0])
        {
            fa.exp0 += expWork; fa.raw0 += combRaw; fa.leg0 += legWork;
            if (prov.fixedMask & 2u) { fa.exp1 += expWork; fa.raw1 += combRaw; fa.leg1 += legWork; }
            effFixedMask = static_cast<uint8_t>(1u | (prov.fixedMask & 2u));
        }
        else
        {
            auto &ca = condMap[{d, prov.posSet, prov.negSet, prov.fixedMask}];
            condition = &ca;
            ca.expWork += expWork;
            ca.rawWork += combRaw;
            ca.legWork += legWork;
        }

        if (outOpTable != nullptr)
        {
            const uint32_t recIdx = static_cast<uint32_t>(outOpTable->ops.size());
            opIdxToRec[opId.index] = recIdx;
            recToOpId.push_back(opId);
            if (writeStateSym)
                firstWriteRecByStateSym.try_emplace(*writeStateSym, recIdx);
            if (isWrite && (pgoDataOpIdx != UINT32_MAX || pgoEnOpIdx != UINT32_MAX))
                pendingWriteLinks.push_back({recIdx, pgoDataOpIdx, pgoEnOpIdx});
            if (condition) pendingCondRecs.emplace_back(recIdx, condition);

            postcut_pgo::OpTableRecord rec{};
            rec.opSymHash = postcut_pgo::fnv1a64(graph.symbolText(graph.operationSymbol(opId)));
            rec.demandId = d;
            rec.condItemIdx = -1;
            rec.bodyWork = pgoBodyWork;
            rec.staticExpWork = static_cast<uint32_t>(std::min<uint64_t>(expWork, UINT32_MAX));
            rec.dataProducerRec = UINT32_MAX;
            rec.auxLinkRec = UINT32_MAX;
            rec.staticPrior = pgoStaticPrior;
            rec.staticFlip = pgoStaticFlip;
            rec.staticAuxTau = pgoStaticAuxTau;
            rec.staticDataTau = pgoStaticDataTau;
            rec.enGroup = pgoEnGroup;
            rec.fixedMask = effFixedMask;
            rec.flags = static_cast<uint8_t>(
                (static_cast<uint8_t>(pgoCls) & 0x07u) |
                (pgoIsMem ? 0x08u : 0x00u) |
                (pgoIsColdDecoupled ? 0x10u : 0x00u));
            outOpTable->ops.push_back(rec);
        }
    }

    // 4b. Co-locate localized state-driven non-primary eventEdge triggers (e.g., divided/derived clocks)
    //     with their triggered consumers. Matches VerilatorRepcutPackageEmitter's can_defer_negedge_step_()
    //     slice-guard condition (`!(edge == "posedge" && isZeroWhenClockLow(evVal, clock))`): if such an
    //     event signal crosses a partition cut, every toggle aborts single_eval_fused and injects an extra
    //     mid-cycle global barrier. Skip wide fanout triggers (>256 distinct consumer atoms, e.g. chip-wide
    //     async resets that span all partitions and stay quiescent in steady state).
    if (clock.valid())
    {
        using ZeroMask = std::vector<uint8_t>;
        std::unordered_map<uint32_t, ZeroMask> zeroClockLowMemo;
        std::unordered_set<uint32_t> zeroClockLowVisiting;
        auto computeZeroWhenClockLow = [&](auto &&self, wolvrix::lib::grh::ValueId v) -> ZeroMask {
            if (!v.valid() || graph.valueWidth(v) <= 0) return {};
            const int32_t w = graph.valueWidth(v);
            if (const auto it = zeroClockLowMemo.find(v.index); it != zeroClockLowMemo.end())
                return it->second;
            ZeroMask res(static_cast<std::size_t>(w), 0u);
            if (!zeroClockLowVisiting.insert(v.index).second) return res;
            if (v == clock)
            {
                std::fill(res.begin(), res.end(), 1u);
            }
            else if (!graph.valueIsInput(v))
            {
                const auto def = graph.valueDef(v);
                if (def.valid())
                {
                    const auto k = graph.opKind(def);
                    const auto args = graph.opOperands(def);
                    auto allOne = [](const ZeroMask &zm) {
                        return !zm.empty() && std::all_of(zm.begin(), zm.end(), [](uint8_t b) { return b != 0u; });
                    };
                    if (k == OpKind::kConstant)
                    {
                        if (const auto cv = state_hold::parseConstant(graph, v);
                            cv && !cv->hasUnknown() && cv->getBitWidth() == res.size())
                        {
                            for (std::size_t i = 0; i < res.size(); ++i)
                                res[i] = ((*cv)[static_cast<int32_t>(i)].value == 0) ? 1u : 0u;
                        }
                    }
                    else if (k == OpKind::kConcat)
                    {
                        ZeroMask cat;
                        cat.reserve(res.size());
                        for (std::size_t i = args.size(); i > 0; --i)
                        {
                            auto cm = self(self, args[i - 1]);
                            cat.insert(cat.end(), cm.begin(), cm.end());
                        }
                        if (cat.size() == res.size()) res = std::move(cat);
                    }
                    else if (args.size() == 1u)
                    {
                        if (k == OpKind::kAssign || k == OpKind::kSliceStatic || k == OpKind::kReplicate ||
                            k == OpKind::kReduceAnd || k == OpKind::kReduceOr || k == OpKind::kReduceXor)
                        {
                            auto cm = self(self, args[0]);
                            if (k == OpKind::kAssign && cm.size() == res.size())
                                res = std::move(cm);
                            else if (k == OpKind::kSliceStatic)
                            {
                                const auto lo = detail_pre::getOpAttr<int64_t>(graph, def, "sliceStart");
                                const auto hi = detail_pre::getOpAttr<int64_t>(graph, def, "sliceEnd");
                                if (lo && hi && *lo >= 0 && *hi >= *lo &&
                                    static_cast<uint64_t>(*hi) < cm.size() &&
                                    static_cast<uint64_t>(*hi - *lo + 1) == res.size())
                                {
                                    std::copy_n(cm.begin() + *lo, res.size(), res.begin());
                                }
                            }
                            else if (k == OpKind::kReplicate && !cm.empty())
                            {
                                for (std::size_t i = 0; i < res.size(); ++i) res[i] = cm[i % cm.size()];
                            }
                            else if (k == OpKind::kReduceAnd)
                            {
                                res[0] = (std::find(cm.begin(), cm.end(), 1u) != cm.end()) ? 1u : 0u;
                            }
                            else if (k == OpKind::kReduceOr || k == OpKind::kReduceXor)
                            {
                                res[0] = allOne(cm) ? 1u : 0u;
                            }
                        }
                    }
                    else if (args.size() == 2u &&
                             (k == OpKind::kAnd || k == OpKind::kOr || k == OpKind::kXor ||
                              k == OpKind::kLogicAnd || k == OpKind::kLogicOr))
                    {
                        auto am = self(self, args[0]);
                        auto bm = self(self, args[1]);
                        if (k == OpKind::kLogicAnd)
                            res[0] = (allOne(am) || allOne(bm)) ? 1u : 0u;
                        else if (k == OpKind::kLogicOr)
                            res[0] = (allOne(am) && allOne(bm)) ? 1u : 0u;
                        else if (am.size() == res.size() && bm.size() == res.size())
                        {
                            for (std::size_t i = 0; i < res.size(); ++i)
                                res[i] = (k == OpKind::kAnd) ? ((am[i] || bm[i]) ? 1u : 0u)
                                                             : ((am[i] && bm[i]) ? 1u : 0u);
                        }
                    }
                    else if (k == OpKind::kMux && args.size() == 3u)
                    {
                        auto sm = self(self, args[0]);
                        auto ym = self(self, args[1]);
                        auto nm = self(self, args[2]);
                        if (ym.size() == res.size() && nm.size() == res.size())
                        {
                            if (sm.size() == 1u && sm[0] != 0u)
                                res = std::move(nm);
                            else if (sm.size() == 1u && detail_pre::constBit(graph, args[0]).value_or(false))
                                res = std::move(ym);
                            else
                                for (std::size_t i = 0; i < res.size(); ++i)
                                    res[i] = (ym[i] && nm[i]) ? 1u : 0u;
                        }
                    }
                }
            }
            zeroClockLowVisiting.erase(v.index);
            zeroClockLowMemo.emplace(v.index, res);
            return res;
        };
        auto isZeroWhenClockLow = [&](wolvrix::lib::grh::ValueId v) -> bool {
            if (!v.valid() || graph.valueWidth(v) != 1) return false;
            const auto zm = computeZeroWhenClockLow(computeZeroWhenClockLow, v);
            return !zm.empty() && zm[0] != 0u;
        };

        std::unordered_map<uint32_t, std::vector<uint32_t>> eventDriverOwnersCache;
        auto collectEventDriverOwners = [&](wolvrix::lib::grh::ValueId rootVal) -> const std::vector<uint32_t> & {
            if (const auto it = eventDriverOwnersCache.find(rootVal.index); it != eventDriverOwnersCache.end())
                return it->second;
            std::vector<uint32_t> owners;
            std::vector<wolvrix::lib::grh::ValueId> wl{rootVal};
            std::unordered_set<uint32_t> seenVals;
            bool aborted = false;
            while (!wl.empty() && !aborted)
            {
                const auto v = wl.back();
                wl.pop_back();
                if (!v.valid() || !seenVals.insert(v.index).second || graph.valueIsInput(v)) continue;
                const auto def = graph.valueDef(v);
                if (!def.valid()) continue;
                const auto dk = graph.opKind(def);
                if (dk == OpKind::kConstant || dk == OpKind::kDpicCall || dk == OpKind::kSystemTask ||
                    dk == OpKind::kRegister || dk == OpKind::kLatch || dk == OpKind::kMemory ||
                    dk == OpKind::kDpicImport || stateWrite(dk))
                    continue;
                if (dk == OpKind::kRegisterReadPort || dk == OpKind::kLatchReadPort || dk == OpKind::kMemoryReadPort)
                {
                    const char *key = dk == OpKind::kMemoryReadPort ? "memSymbol"
                                    : (dk == OpKind::kLatchReadPort ? "latchSymbol" : "regSymbol");
                    if (const auto sym = detail_pre::getOpAttr<std::string>(graph, def, key);
                        sym && !stateIsBanked.contains(*sym))
                    {
                        if (const auto oIt = stateOwners.find(*sym); oIt != stateOwners.end() && oIt->second < m.atomCount)
                        {
                            owners.push_back(oIt->second);
                            if (owners.size() > 16u) aborted = true;
                        }
                    }
                    continue;
                }
                for (auto u : graph.opOperands(def)) wl.push_back(u);
            }
            sortUnique(owners);
            if (aborted || owners.size() > 8u) owners.clear();
            auto [it, _] = eventDriverOwnersCache.emplace(rootVal.index, std::move(owners));
            return it->second;
        };

        std::unordered_map<uint32_t, std::vector<uint32_t>> eventTriggerConsumers;
        std::vector<uint32_t> fallbackConsumers;
        for (auto opId : graph.operations())
        {
            if (absorbedOp[opId.index] != 0u) continue;
            const auto edges = detail_pre::getOpAttr<std::vector<std::string>>(graph, opId, "eventEdge");
            if (!edges || edges->empty()) continue;
            const auto ops = graph.opOperands(opId);
            if (ops.size() < edges->size()) continue;

            std::span<const uint32_t> consAtoms;
            const uint32_t d = opDemand[opId.index];
            if (d != UINT32_MAX && !demVecs[d].empty())
            {
                consAtoms = demVecs[d];
            }
            else if (const auto k = graph.opKind(opId); stateWrite(k))
            {
                const char *key = k == OpKind::kMemoryWritePort ? "memSymbol"
                                : (k == OpKind::kLatchWritePort ? "latchSymbol" : "regSymbol");
                fallbackConsumers.clear();
                if (const auto sym = detail_pre::getOpAttr<std::string>(graph, opId, key))
                {
                    if (const auto oIt = stateOwners.find(*sym); oIt != stateOwners.end() && oIt->second < m.atomCount)
                        fallbackConsumers.push_back(oIt->second);
                }
                consAtoms = fallbackConsumers;
            }
            if (consAtoms.empty()) continue;

            for (std::size_t ei = 0; ei < edges->size(); ++ei)
            {
                const auto evVal = ops[ops.size() - edges->size() + ei];
                if (!evVal.valid()) continue;
                if ((*edges)[ei] == "posedge" && isZeroWhenClockLow(evVal)) continue;
                const auto &drivers = collectEventDriverOwners(evVal);
                for (uint32_t oa : drivers)
                {
                    auto &dst = eventTriggerConsumers[oa];
                    for (uint32_t da : consAtoms)
                        if (da < m.atomCount && da != oa) dst.push_back(da);
                }
            }
        }

        // Also co-locate localized intrinsic-negedge-mutable cut values (negedge-written states,
        // non-replicable latches, or negedge-triggered result-producing DPI calls) with their direct
        // cut-value reader atoms. Matches VerilatorRepcutPackageEmitter::buildDeferNegedgePlan()
        // (where non-clock top inputs such as async reset and posedge-derived register clocks are
        // already accepted by collectEventSliceGuards) so cross-partition neg_u2u_edges stay at 0
        // even when a negedge read feeds a wide (>kMaxExactOwners) mux or absorbed Mux1H cone.
        auto hasNegedgeEvent = [&](wolvrix::lib::grh::OperationId id) -> bool {
            const auto edges = detail_pre::getOpAttr<std::vector<std::string>>(graph, id, "eventEdge");
            if (!edges) return false;
            for (const auto &e : *edges)
                if (e.find("negedge") != std::string::npos) return true;
            return false;
        };

        std::unordered_set<std::string> stateIntrinsicNeg;
        for (const auto &[sSym, flag] : stateIsNegedge)
        {
            if (flag != 0u && !replicableLatches.contains(sSym) && !stateIsBanked.contains(sSym))
                stateIntrinsicNeg.insert(sSym);
        }

        std::vector<wolvrix::lib::grh::ValueId> cutValByIdx(maxValIdx, wolvrix::lib::grh::ValueId::invalid());
        for (auto v : graph.values())
        {
            if (v.valid() && v.index < maxValIdx)
                cutValByIdx[v.index] = v;
        }
        for (const auto &ev : extract.model.values)
        {
            if (ev.writerAtom >= m.atomCount || ev.readerAtoms.empty() || ev.key >= maxValIdx)
                continue;
            const auto valId = cutValByIdx[ev.key];
            if (!valId.valid()) continue;
            bool isIntrinsicNegCut = (valId == clock);
            if (!isIntrinsicNegCut && !graph.valueIsInput(valId))
            {
                const auto defOp = graph.valueDef(valId);
                if (defOp.valid())
                {
                    const auto dk = graph.opKind(defOp);
                    if (dk == OpKind::kRegisterReadPort || dk == OpKind::kLatchReadPort || dk == OpKind::kMemoryReadPort)
                    {
                        const char *sKey = dk == OpKind::kMemoryReadPort ? "memSymbol"
                                         : (dk == OpKind::kLatchReadPort ? "latchSymbol" : "regSymbol");
                        if (const auto sSym = detail_pre::getOpAttr<std::string>(graph, defOp, sKey);
                            sSym && stateIntrinsicNeg.contains(*sSym))
                        {
                            isIntrinsicNegCut = true;
                        }
                    }
                    else if (dk == OpKind::kDpicCall && hasNegedgeEvent(defOp))
                    {
                        isIntrinsicNegCut = true;
                    }
                }
            }
            if (isIntrinsicNegCut)
            {
                auto &dst = eventTriggerConsumers[ev.writerAtom];
                for (uint32_t da : ev.readerAtoms)
                    if (da < m.atomCount && da != ev.writerAtom) dst.push_back(da);
            }
        }

        constexpr std::size_t kMaxLocalizedEventConsumers = 256u;
        for (auto &[oa, consumers] : eventTriggerConsumers)
        {
            sortUnique(consumers);
            if (consumers.empty() || consumers.size() > kMaxLocalizedEventConsumers) continue;
            const uint32_t negS = internOwners({oa});
            for (uint32_t da : consumers)
            {
                std::vector<uint32_t> singleAtom{da};
                auto [dIt, added] = demMap.try_emplace(singleAtom, static_cast<uint32_t>(demVecs.size()));
                if (added) demVecs.push_back(std::move(singleAtom));
                condMap.try_emplace(CondKey{dIt->second, 0u, negS, 0u}, CondAcc{});
            }
        }
    }

    // 5. Pack CSR arrays into ModelData
    const uint32_t nDem = static_cast<uint32_t>(demVecs.size());
    fixedAcc.resize(nDem);
    m.demandOffsets.resize(nDem + 1, 0u);
    std::size_t totalDemPins = 0;
    for (const auto &dv : demVecs) totalDemPins += dv.size();
    m.demandAtoms.reserve(totalDemPins);
    m.demandFixedExp0.resize(nDem);
    m.demandFixedExp1.resize(nDem);
    m.demandFixedRaw0.resize(nDem);
    m.demandFixedRaw1.resize(nDem);
    m.demandFixedLeg0.resize(nDem);
    m.demandFixedLeg1.resize(nDem);
    m.demandStaticFull.resize(nDem);
    for (uint32_t d = 0; d < nDem; ++d)
    {
        m.demandOffsets[d] = static_cast<uint32_t>(m.demandAtoms.size());
        m.demandAtoms.insert(m.demandAtoms.end(), demVecs[d].begin(), demVecs[d].end());
        m.demandFixedExp0[d] = fixedAcc[d].exp0;
        m.demandFixedExp1[d] = fixedAcc[d].exp1;
        m.demandFixedRaw0[d] = fixedAcc[d].raw0;
        m.demandFixedRaw1[d] = fixedAcc[d].raw1;
        m.demandFixedLeg0[d] = fixedAcc[d].leg0;
        m.demandFixedLeg1[d] = fixedAcc[d].leg1;
        m.demandStaticFull[d] = fixedAcc[d].staticFull;
    }
    m.demandOffsets[nDem] = static_cast<uint32_t>(m.demandAtoms.size());

    m.ownerOffsets.resize(ownerVecs.size() + 1, 0u);
    std::size_t totalOwnPins = 0;
    for (const auto &ov : ownerVecs) totalOwnPins += ov.size();
    m.ownerAtoms.reserve(totalOwnPins);
    for (std::size_t s = 0; s < ownerVecs.size(); ++s)
    {
        m.ownerOffsets[s] = static_cast<uint32_t>(m.ownerAtoms.size());
        m.ownerAtoms.insert(m.ownerAtoms.end(), ownerVecs[s].begin(), ownerVecs[s].end());
    }
    m.ownerOffsets[ownerVecs.size()] = static_cast<uint32_t>(m.ownerAtoms.size());

    m.condItems.reserve(condMap.size());
    for (auto &[key, acc] : condMap)
    {
        acc.index = static_cast<int32_t>(m.condItems.size());
        const auto [d, posS, negS, fMask] = key;
        m.condItems.push_back({.demandId = d, .posOwnerSet = posS, .negOwnerSet = negS, .fixedMask = fMask,
                               .expWork = acc.expWork, .rawWork = acc.rawWork, .legWork = acc.legWork});
    }

    m.pieceOffsets.push_back(0u);
    {
        struct PieceSpanHash {
            std::size_t operator()(std::span<const uint32_t> s) const noexcept {
                uint64_t h = 14695981039346656037ULL ^ (static_cast<uint64_t>(s.size()) * 0x9e3779b97f4a7c15ULL);
                for (uint32_t v : s)
                    h ^= static_cast<uint64_t>(v) + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
                return static_cast<std::size_t>(h);
            }
        };
        struct PieceSpanEq {
            bool operator()(std::span<const uint32_t> a, std::span<const uint32_t> b) const noexcept {
                return a.size() == b.size() &&
                       (a.empty() || std::memcmp(a.data(), b.data(), a.size() * sizeof(uint32_t)) == 0);
            }
        };
        std::unordered_map<std::span<const uint32_t>, std::size_t, PieceSpanHash, PieceSpanEq> pieceIdx;
        pieceIdx.reserve(extract.model.pieces.size() / 2u + 64u);
        std::vector<uint64_t> mergedWeights;
        mergedWeights.reserve(extract.model.pieces.size() / 2u + 64u);
        for (std::size_t p = 0; p < extract.model.pieces.size(); ++p)
        {
            const auto &pins = extract.model.pieces[p].atoms;
            if (pins.size() <= 1) continue;
            std::span<const uint32_t> sp(pins.data(), pins.size());
            auto [it, inserted] = pieceIdx.emplace(sp, mergedWeights.size());
            if (inserted)
            {
                m.pieceAtoms.insert(m.pieceAtoms.end(), pins.begin(), pins.end());
                m.pieceOffsets.push_back(static_cast<uint32_t>(m.pieceAtoms.size()));
                mergedWeights.push_back(static_cast<uint64_t>(extract.hyperWeights.at(p)));
            }
            else
            {
                mergedWeights[it->second] += static_cast<uint64_t>(extract.hyperWeights.at(p));
            }
        }
        m.pieceWeights.reserve(mergedWeights.size());
        for (uint64_t w : mergedWeights)
            m.pieceWeights.push_back(static_cast<uint32_t>(std::min<uint64_t>(w, static_cast<uint64_t>(INT_MAX))));
    }

    // Normalize value order and inferred owners directly without cloning all readerAtoms
    // into a temporary RepcutAssignmentEvaluator (avoids multi-GiB redundant copies on large fanout graphs).
    std::vector<uint32_t> valOrder(extract.model.values.size());
    std::iota(valOrder.begin(), valOrder.end(), 0u);
    std::sort(valOrder.begin(), valOrder.end(), [&](uint32_t a, uint32_t b) {
        return extract.model.values[a].key < extract.model.values[b].key;
    });

    m.values.reserve(valOrder.size());
    m.valueReaderSetId.reserve(valOrder.size());
    m.readerSetOffsets.clear();
    m.readerSetAtoms.clear();
    m.readerSetOffsets.push_back(0u);
    {
        std::unordered_map<uint64_t, uint32_t> rsHeadByHash;
        rsHeadByHash.reserve(std::min<std::size_t>(valOrder.size(), 262144u));
        std::vector<uint32_t> rsNext;
        rsNext.reserve(std::min<std::size_t>(valOrder.size(), 262144u));
        std::vector<uint32_t> sortedReadersScratch;
        for (std::size_t oi = 0; oi < valOrder.size(); ++oi)
        {
            const auto &v = extract.model.values[valOrder[oi]];
            if (oi > 0 && extract.model.values[valOrder[oi - 1]].key == v.key)
                throw std::runtime_error("duplicate repcut directed value key in postcut export");
            m.values.push_back({v.key, v.writerAtom, v.inferredOwner, v.width});
            std::span<const uint32_t> sp(v.readerAtoms.data(), v.readerAtoms.size());
            bool strictlySorted = true;
            for (std::size_t k = 1; k < sp.size(); ++k)
            {
                if (sp[k] <= sp[k - 1]) { strictlySorted = false; break; }
            }
            if (!strictlySorted)
            {
                sortedReadersScratch.assign(sp.begin(), sp.end());
                std::sort(sortedReadersScratch.begin(), sortedReadersScratch.end());
                sortedReadersScratch.erase(
                    std::unique(sortedReadersScratch.begin(), sortedReadersScratch.end()),
                    sortedReadersScratch.end());
                sp = std::span<const uint32_t>(sortedReadersScratch.data(), sortedReadersScratch.size());
            }
            const uint64_t h = postcut::ModelData::hashAtomSpan(sp);
            uint32_t found = UINT32_MAX;
            auto it = rsHeadByHash.find(h);
            if (it != rsHeadByHash.end())
            {
                for (uint32_t sid = it->second; sid != UINT32_MAX; sid = rsNext[sid])
                {
                    const uint32_t off = m.readerSetOffsets[sid];
                    const uint32_t len = m.readerSetOffsets[sid + 1] - off;
                    if (len == sp.size() &&
                        (len == 0u || std::memcmp(m.readerSetAtoms.data() + off, sp.data(), len * sizeof(uint32_t)) == 0))
                    {
                        found = sid;
                        break;
                    }
                }
            }
            if (found == UINT32_MAX)
            {
                const uint32_t sid = static_cast<uint32_t>(m.readerSetOffsets.size() - 1);
                m.readerSetAtoms.insert(m.readerSetAtoms.end(), sp.begin(), sp.end());
                m.readerSetOffsets.push_back(static_cast<uint32_t>(m.readerSetAtoms.size()));
                if (it == rsHeadByHash.end())
                {
                    rsNext.push_back(UINT32_MAX);
                    rsHeadByHash.emplace(h, sid);
                }
                else
                {
                    rsNext.push_back(it->second);
                    it->second = sid;
                }
                found = sid;
            }
            m.valueReaderSetId.push_back(found);
        }
    }
    m.inferredOwners = extract.model.inferredOwners;
    for (auto &owner : m.inferredOwners)
    {
        for (auto &user : owner.userAtoms)
        {
            std::sort(user.begin(), user.end());
            user.erase(std::unique(user.begin(), user.end()), user.end());
        }
    }

    if (outOpTable != nullptr)
    {
        outOpTable->atomCount = m.atomCount;
        outOpTable->demandCount = m.demandCount();
        outOpTable->condItemCount = static_cast<uint32_t>(m.condItems.size());
        outOpTable->valueCount = m.valueCount();

        auto resolveEffectiveRec = [&](uint32_t opIdx) -> uint32_t {
            uint32_t cur = opIdx;
            for (unsigned hop = 0; hop < 8u && cur < opIdxToRec.size(); ++hop)
            {
                if (opIdxToRec[cur] != UINT32_MAX) return opIdxToRec[cur];
                if (cur >= absorbedRootOpIdx.size() || absorbedRootOpIdx[cur] == UINT32_MAX) break;
                cur = absorbedRootOpIdx[cur];
            }
            return UINT32_MAX;
        };

        for (const auto &pw : pendingWriteLinks)
        {
            outOpTable->ops[pw.recIdx].dataProducerRec = resolveEffectiveRec(pw.dataOpIdx);
            outOpTable->ops[pw.recIdx].auxLinkRec = resolveEffectiveRec(pw.enOpIdx);
        }

        // Populate compute DAG links (dataProducerRec = primary operand producer, auxLinkRec = primary consumer)
        // so expression-inlined and pattern-packed compute ops inherit exact supernode firing rates.
        for (uint32_t rIdx = 0; rIdx < outOpTable->ops.size(); ++rIdx)
        {
            auto &rec = outOpTable->ops[rIdx];
            if ((rec.flags & 0x07u) != static_cast<uint8_t>(postcut_pgo::OpPgoClass::kCompute))
                continue;
            const wolvrix::lib::grh::OperationId opId = recToOpId[rIdx];
            if (!opId.valid()) continue;

            // 1. Primary operand producer (prefer same demandId, highest staticPrior)
            uint32_t bestProd = UINT32_MAX;
            int bestProdTier = -1;
            float bestProdPrior = -1.0f;
            for (auto uVal : graph.opOperands(opId))
            {
                if (!uVal.valid() || graph.valueIsInput(uVal)) continue;
                const auto defOp = graph.valueDef(uVal);
                if (!defOp.valid()) continue;
                const uint32_t pRec = resolveEffectiveRec(defOp.index);
                if (pRec == UINT32_MAX || pRec == rIdx) continue;
                const auto &pr = outOpTable->ops[pRec];
                if ((pr.flags & 0x07u) != static_cast<uint8_t>(postcut_pgo::OpPgoClass::kCompute)) continue;
                const int tier = (pr.demandId == rec.demandId) ? 1 : 0;
                if (tier > bestProdTier || (tier == bestProdTier && pr.staticPrior > bestProdPrior))
                {
                    bestProd = pRec;
                    bestProdTier = tier;
                    bestProdPrior = pr.staticPrior;
                }
            }
            rec.dataProducerRec = bestProd;

            // 2. Primary consumer (prefer same-demand kCompute consumer, i.e. enclosing C++ inlined statement)
            uint32_t bestCons = UINT32_MAX;
            int bestConsTier = -1;
            for (auto rVal : graph.opResults(opId))
            {
                if (!rVal.valid()) continue;
                for (const auto &use : graph.valueUsers(rVal))
                {
                    if (!use.operation.valid()) continue;
                    const uint32_t cRec = resolveEffectiveRec(use.operation.index);
                    if (cRec == UINT32_MAX || cRec == rIdx) continue;
                    const auto &cr = outOpTable->ops[cRec];
                    const bool isComp = ((cr.flags & 0x07u) == static_cast<uint8_t>(postcut_pgo::OpPgoClass::kCompute));
                    const bool sameDem = (cr.demandId == rec.demandId);
                    const int tier = (isComp && sameDem) ? 3 : (isComp ? 2 : (sameDem ? 1 : 0));
                    if (tier > bestConsTier)
                    {
                        bestCons = cRec;
                        bestConsTier = tier;
                        if (tier == 3) break;
                    }
                }
                if (bestConsTier == 3) break;
            }
            rec.auxLinkRec = bestCons;
        }

        for (const auto &[recIdx, condition] : pendingCondRecs)
            outOpTable->ops[recIdx].condItemIdx = condition->index;

        std::vector<wolvrix::lib::grh::ValueId> valIdxToId(maxValIdx, wolvrix::lib::grh::ValueId::invalid());
        for (auto v : graph.values())
        {
            if (v.valid() && v.index < maxValIdx)
                valIdxToId[v.index] = v;
        }

        outOpTable->values.resize(m.values.size());
        outOpTable->valueReaderOpRecs.reserve(m.values.size() * 4u);
        for (std::size_t vi = 0; vi < m.values.size(); ++vi)
        {
            const uint64_t vKey = m.values[vi].key;
            postcut_pgo::ValueTableRecord vrec{};
            vrec.readerOffset = static_cast<uint32_t>(outOpTable->valueReaderOpRecs.size());
            vrec.staticTau = (vKey < maxValIdx) ? static_cast<float>(sp.valTau[vKey]) : 0.05f;

            const wolvrix::lib::grh::ValueId valId =
                (vKey < maxValIdx) ? valIdxToId[vKey] : wolvrix::lib::grh::ValueId::invalid();
            if (valId.valid())
            {
                vrec.valSymHash = postcut_pgo::fnv1a64(graph.symbolText(graph.valueSymbol(valId)));
                if (!graph.valueIsInput(valId))
                {
                    const auto defOp = graph.valueDef(valId);
                    if (defOp.valid() && defOp.index < maxOpIdx)
                    {
                        const auto dk = graph.opKind(defOp);
                        if (dk == OpKind::kMemoryReadPort && opIdxToRec[defOp.index] != UINT32_MAX)
                        {
                            vrec.writerOpRec = opIdxToRec[defOp.index];
                        }
                        else
                        {
                            const char *sKey = dk == OpKind::kMemoryReadPort ? "memSymbol"
                                             : (dk == OpKind::kLatchReadPort ? "latchSymbol"
                                             : (dk == OpKind::kRegisterReadPort ? "regSymbol" : nullptr));
                            if (sKey)
                            {
                                if (const auto sSym = detail_pre::getOpAttr<std::string>(graph, defOp, sKey))
                                {
                                    if (const auto wIt = firstWriteRecByStateSym.find(*sSym); wIt != firstWriteRecByStateSym.end())
                                        vrec.writerOpRec = wIt->second;
                                }
                            }
                            else if (opIdxToRec[defOp.index] != UINT32_MAX)
                            {
                                vrec.writerOpRec = opIdxToRec[defOp.index];
                            }
                        }
                    }
                }
                for (const auto &use : graph.valueUsers(valId))
                {
                    if (!use.operation.valid() || use.operation.index >= maxOpIdx) continue;
                    const uint32_t rRec = opIdxToRec[use.operation.index];
                    if (rRec == UINT32_MAX) continue;
                    if ((outOpTable->ops[rRec].flags & 0x07u) != static_cast<uint8_t>(postcut_pgo::OpPgoClass::kCompute))
                        continue;
                    bool dup = false;
                    for (uint16_t k = 0; k < vrec.readerCount; ++k)
                    {
                        if (outOpTable->valueReaderOpRecs[vrec.readerOffset + k] == rRec)
                        {
                            dup = true;
                            break;
                        }
                    }
                    if (!dup)
                    {
                        outOpTable->valueReaderOpRecs.push_back(rRec);
                        ++vrec.readerCount;
                        if (vrec.readerCount >= 16u) break;
                    }
                }
            }
            outOpTable->values[vi] = vrec;
        }

        // Record atoms whose materialized pieces block single_eval_fused (matching
        // VerilatorRepcutPackageEmitter::buildDeferNegedgePlan() post-foldClockGates rules).
        // Pure combinational ops using `clock` as a data operand (e.g. shared `~clock` feeding 55
        // folded clock-gate latches plus 1 unfolded latch) are deleted by per-partition foldClockGates
        // in every partition EXCEPT those materializing a surviving non-folded sink; trace them
        // forward past `sp.foldedCgOps` to their surviving sinks rather than marking pre-fold shared pieces.
        auto isSideEffectFreeComb = [&](OpKind k) noexcept -> bool {
            return k != OpKind::kRegister && k != OpKind::kRegisterWritePort &&
                   k != OpKind::kLatch && k != OpKind::kLatchWritePort &&
                   k != OpKind::kMemory && k != OpKind::kMemoryWritePort && k != OpKind::kMemoryFillPort &&
                   k != OpKind::kDpicImport && k != OpKind::kDpicCall &&
                   k != OpKind::kSystemTask && k != OpKind::kBehaviorStateGroup && k != OpKind::kInstance;
        };

        auto isFoldedLatchSym = [&](const std::string &lSym) -> bool {
            return !lSym.empty() &&
                   (sp.foldedCgLatches.contains(lSym) ||
                    (foldClockGateActive && replicableLatches.contains(lSym)));
        };
        auto isFoldedLatchOp = [&](wolvrix::lib::grh::OperationId id, OpKind k) -> bool {
            if (sp.foldedCgOps[id.index] != 0u) return true;
            if (k == OpKind::kLatch || k == OpKind::kLatchReadPort || k == OpKind::kLatchWritePort)
            {
                const std::string lSym = (k == OpKind::kLatch)
                    ? std::string(graph.getOperation(id).symbolText())
                    : detail_pre::getOpAttr<std::string>(graph, id, "latchSymbol").value_or(std::string{});
                return isFoldedLatchSym(lSym);
            }
            return false;
        };

        std::vector<uint8_t> nonSingleAtomFlag(m.atomCount, 0u);
        auto markDemandNonSingle = [&](uint32_t dId) {
            if (dId == UINT32_MAX || dId >= m.demandCount()) return;
            for (uint32_t a : m.demandSpan(dId))
                if (a < m.atomCount) nonSingleAtomFlag[a] = 1u;
        };

        std::vector<uint8_t> visitedClkDataOp(maxOpIdx, 0u);
        std::vector<wolvrix::lib::grh::OperationId> clkDataQueue;
        for (auto opId : graph.operations())
        {
            if (!opId.valid() || opId.index >= maxOpIdx)
                continue;
            const auto kind = graph.opKind(opId);
            if (isFoldedLatchOp(opId, kind))
                continue;
            const uint32_t d = opDemand[opId.index];
            if (d == UINT32_MAX || d >= m.demandCount()) continue;
            if (kind == OpKind::kConstant || kind == OpKind::kRegister ||
                kind == OpKind::kMemory || kind == OpKind::kDpicImport)
            {
                continue;
            }
            bool sinkBlocksSingleEval = false;
            if (kind == OpKind::kBehaviorStateGroup || kind == OpKind::kInstance ||
                kind == OpKind::kLatch || kind == OpKind::kLatchReadPort || kind == OpKind::kLatchWritePort)
            {
                sinkBlocksSingleEval = true;
            }
            const auto edges = detail_pre::getOpAttr<std::vector<std::string>>(graph, opId, "eventEdge");
            const std::size_t evCount = edges ? edges->size() : 0u;
            const auto ops = graph.opOperands(opId);
            const std::size_t evStart = (ops.size() >= evCount) ? (ops.size() - evCount) : ops.size();
            if (!sinkBlocksSingleEval && edges)
            {
                for (const auto &e : *edges)
                {
                    if (e != "posedge")
                    {
                        sinkBlocksSingleEval = true;
                        break;
                    }
                }
            }
            if (!sinkBlocksSingleEval &&
                (kind == OpKind::kRegisterWritePort ||
                 kind == OpKind::kMemoryWritePort ||
                 kind == OpKind::kMemoryFillPort) &&
                evCount == 0u)
            {
                sinkBlocksSingleEval = true;
            }
            if (!sinkBlocksSingleEval)
            {
                const bool isSystemTask = (kind == OpKind::kSystemTask);
                const bool isVoidSideEffectDpi =
                    (kind == OpKind::kDpicCall && graph.opResults(opId).empty() &&
                     detail_pre::getOpAttr<bool>(graph, opId, "hasSideEffects").value_or(true));
                if (isSystemTask || isVoidSideEffectDpi)
                {
                    const std::string procKind =
                        detail_pre::getOpAttr<std::string>(graph, opId, "procKind").value_or(std::string{});
                    const bool hasTiming = detail_pre::getOpAttr<bool>(graph, opId, "hasTiming").value_or(false);
                    if (!(procKind == "final" || (procKind == "initial" && !hasTiming)) && evCount == 0u)
                        sinkBlocksSingleEval = true;
                }
            }
            if (sinkBlocksSingleEval)
            {
                markDemandNonSingle(d);
            }
            if (clock.valid())
            {
                bool usesClockNonPosedge = false;
                for (std::size_t oi = 0; oi < ops.size(); ++oi)
                {
                    if (ops[oi] == clock &&
                        (evCount == 0u || oi < evStart || (*edges)[oi - evStart] != "posedge"))
                    {
                        usesClockNonPosedge = true;
                        break;
                    }
                }
                if (usesClockNonPosedge)
                {
                    if (!isSideEffectFreeComb(kind))
                    {
                        markDemandNonSingle(d);
                    }
                    else if (visitedClkDataOp[opId.index] == 0u)
                    {
                        visitedClkDataOp[opId.index] = 1u;
                        clkDataQueue.push_back(opId);
                    }
                }
            }
        }
        while (!clkDataQueue.empty())
        {
            const auto curOp = clkDataQueue.back();
            clkDataQueue.pop_back();
            for (auto rv : graph.opResults(curOp))
            {
                if (!rv.valid()) continue;
                if (graph.valueIsOutput(rv) || graph.valueIsInout(rv))
                {
                    markDemandNonSingle(opDemand[curOp.index]);
                }
                for (const auto &u : graph.getValue(rv).users())
                {
                    if (!u.operation.valid() || u.operation.index >= maxOpIdx)
                        continue;
                    const auto uk = graph.opKind(u.operation);
                    if (isFoldedLatchOp(u.operation, uk))
                        continue;
                    if (foldClockGateActive)
                    {
                        const auto uEdges = detail_pre::getOpAttr<std::vector<std::string>>(graph, u.operation, "eventEdge");
                        const std::size_t uEvCnt = uEdges ? uEdges->size() : 0u;
                        const auto uOps = graph.opOperands(u.operation);
                        const std::size_t uEvStart = (uOps.size() >= uEvCnt) ? (uOps.size() - uEvCnt) : uOps.size();
                        if (uEvCnt > 0u && u.operandIndex >= uEvStart &&
                            (*uEdges)[u.operandIndex - uEvStart] == "posedge")
                        {
                            continue;
                        }
                    }
                    if (!isSideEffectFreeComb(uk))
                    {
                        markDemandNonSingle(opDemand[u.operation.index]);
                    }
                    else if (visitedClkDataOp[u.operation.index] == 0u)
                    {
                        visitedClkDataOp[u.operation.index] = 1u;
                        clkDataQueue.push_back(u.operation);
                    }
                }
            }
        }
        outOpTable->nonSingleEvalAtoms.clear();
        for (uint32_t a = 0; a < m.atomCount; ++a)
        {
            if (nonSingleAtomFlag[a] != 0u)
                outOpTable->nonSingleEvalAtoms.push_back(a);
        }
    }

    const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    std::cout << "POSTCUT_CAPTURE elapsed_s=" << sec
              << " atoms=" << m.atomCount
              << " unguarded_states=" << sp.unguardedStates.size()
              << " folded_cg_latches=" << sp.foldedCgLatches.size()
              << " non_single_eval_atoms=" << (outOpTable ? outOpTable->nonSingleEvalAtoms.size() : 0u)
              << " demands=" << m.demandCount()
              << " owner_sets=" << m.ownerSetCount()
              << " cond_items=" << m.condItems.size() << std::endl;
    return m;
}

inline std::vector<std::array<uint64_t, 6>> readHgrNodeWeights(const std::filesystem::path &hgrPath, uint32_t expectedNodes)
{
    std::ifstream is(hgrPath);
    if (!is) throw std::runtime_error("cannot open HGR for node weights: " + hgrPath.string());
    std::size_t edges = 0, nodes = 0;
    int fmt = 0, dims = 0;
    {
        std::string header;
        std::getline(is, header);
        std::istringstream hs(header);
        hs >> edges >> nodes >> fmt >> dims;
    }
    if (nodes != expectedNodes || dims != 6)
        throw std::runtime_error("HGR header mismatch in " + hgrPath.string());
    std::string line;
    for (std::size_t e = 0; e < edges; ++e)
        if (!std::getline(is, line))
            throw std::runtime_error("unexpected EOF skipping HGR edges");
    std::vector<std::array<uint64_t, 6>> weights(expectedNodes);
    for (uint32_t n = 0; n < expectedNodes; ++n)
    {
        for (int ax = 0; ax < 6; ++ax)
            if (!(is >> weights[n][ax]))
                throw std::runtime_error("unexpected EOF reading HGR node weights");
    }
    return weights;
}

} // namespace postcut
