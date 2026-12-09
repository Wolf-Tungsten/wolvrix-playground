#pragma once
#include "core/attributes.hpp"
#include "dialect/grh/builders.hpp"
#include "dialect/grh/ops.hpp"
#include "emit/grhsim_activity_model.hpp"
#include "emit/grhsim_execution_plan.hpp"
#include "state_hold_analysis.hpp"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <map>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

namespace static_sparsity {
namespace grhOp = wolvrix::lib::dialect::grh::op;
using namespace wolvrix::lib::core;
using wolvrix::lib::emit::GrhSimAttributedWorkReport;
using wolvrix::lib::emit::GrhSimExecutionPlan;

constexpr double kMinSignalProb = 1.0 / 64.0;      // 0.015625
constexpr double kMinWakeupPrior = 1.0 / 16.0;     // 0.0625 safety floor
constexpr uint64_t kFixedPointScale = 64;          // preserves 1/64 resolution on w=1 scalar ops

struct Result {
    // Per-supernode wakeup prior in [kMinWakeupPrior, 1.0]
    std::unordered_map<uint32_t, double> supernodePrior;
    // Per-operation input transition rate in [0.0, 1.0] and write enable prob
    std::vector<double> opInputTau;
    std::vector<double> writeEnableProb;
};

class Evaluator {
    const Graph &graph;
    const GrhSimExecutionPlan &plan;
    ValueId clock;
    std::size_t maxValIdx = 0;
    std::size_t maxOpIdx = 0;

    std::vector<OperationId> topoOps;
    std::vector<double> sigProbVal;
    std::vector<double> valTau;
    std::unordered_map<std::string, double> stateOneProb;
    std::unordered_map<std::string, double> stateTau;

    template <typename T>
    std::optional<T> getOpAttr(OperationId id, std::string_view key) const {
        return readAttribute<T>(graph, id, key);
    }

    static double clamp01(double x) { return std::clamp(x, 0.0, 1.0); }
    static double clampProb(double x) { return std::clamp(x, kMinSignalProb, 1.0 - kMinSignalProb); }

    std::optional<bool> constBit(ValueId v) const {
        if (!v.valid() || graph.valueWidth(v) != 1) return std::nullopt;
        const auto c = state_hold::parseConstant(graph, v);
        if (!c) return std::nullopt;
        return c->countOnes() != 0;
    }

    bool isConstValue(ValueId v) const {
        if (!v.valid() || graph.valueIsInput(v)) return false;
        const auto def = graph.valueDef(v);
        return def.valid() && graph.opKind(def) == grhOp::constant;
    }

    double getSigProb(ValueId v) const {
        if (!v.valid() || v.index >= maxValIdx) return 0.5;
        return sigProbVal[v.index];
    }

    // Effective care-bit width for equality comparisons, recognizing `(x & CONST_MASK) == CONST_PAT`
    // emitted by firtool for Chisel BitPat wildcard patterns.
    uint32_t effectiveEqBits(ValueId a, ValueId b) const {
        if (!a.valid() || !b.valid()) return 1;
        const uint32_t w = static_cast<uint32_t>(std::max<int32_t>(1, graph.valueWidth(a)));
        auto checkMask = [&](ValueId side, ValueId other) -> std::optional<uint32_t> {
            if (!side.valid() || !other.valid() || !isConstValue(other) || graph.valueIsInput(side))
                return std::nullopt;
            const auto def = graph.valueDef(side);
            if (!def.valid() || graph.opKind(def) != grhOp::bitAnd) return std::nullopt;
            const auto ops = graph.opOperands(def);
            if (ops.size() != 2) return std::nullopt;
            for (int idx = 0; idx < 2; ++idx) {
                if (const auto m = state_hold::parseConstant(graph, ops[idx])) {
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

    double evalEqProb(ValueId a, ValueId b) const {
        if (!a.valid() || !b.valid()) return 0.5;
        if (graph.valueWidth(a) == 1 && graph.valueWidth(b) == 1) {
            const double pa = getSigProb(a);
            const double pb = getSigProb(b);
            return clamp01(pa * pb + (1.0 - pa) * (1.0 - pb));
        }
        if (isConstValue(a) && isConstValue(b)) {
            const auto ca = state_hold::parseConstant(graph, a);
            const auto cb = state_hold::parseConstant(graph, b);
            if (ca && cb && ca->getBitWidth() == cb->getBitWidth())
                return (*ca == *cb) ? 1.0 : 0.0;
        }
        auto checkZeroConcat = [&](ValueId vec, ValueId zeroCand) -> std::optional<double> {
            if (!vec.valid() || !zeroCand.valid() || !state_hold::isConstantZero(graph, zeroCand) ||
                graph.valueIsInput(vec))
                return std::nullopt;
            const auto def = graph.valueDef(vec);
            if (!def.valid() || graph.opKind(def) != grhOp::concat) return std::nullopt;
            const auto ops = graph.opOperands(def);
            if (ops.size() > 32) return std::nullopt;
            double allZero = 1.0;
            for (auto lane : ops) {
                if (!lane.valid()) continue;
                if (graph.valueWidth(lane) == 1) allZero *= (1.0 - getSigProb(lane));
                else allZero *= std::pow(0.5, std::min<int32_t>(6, graph.valueWidth(lane)));
            }
            return clampProb(allZero);
        };
        if (auto p = checkZeroConcat(a, b)) return *p;
        if (auto p = checkZeroConcat(b, a)) return *p;

        const uint32_t k = std::min<uint32_t>(6u, effectiveEqBits(a, b));
        return std::ldexp(1.0, -static_cast<int>(k)); // 2^-k >= 1/64
    }

    double evalUnsignedBoundProb(ValueId lhs, ValueId rhs, bool strictLt) const {
        if (!lhs.valid() || !rhs.valid()) return 0.5;
        const int32_t w = graph.valueWidth(lhs);
        if (w <= 0 || w > 20) return 0.5;
        const double denom = std::ldexp(1.0, w);
        if (const auto cRhs = state_hold::parseConstant(graph, rhs); cRhs && !isConstValue(lhs)) {
            if (auto v = cRhs->as<uint64_t>()) {
                const double num = strictLt ? static_cast<double>(*v) : static_cast<double>(*v) + 1.0;
                return clampProb(num / denom);
            }
        }
        if (const auto cLhs = state_hold::parseConstant(graph, lhs); cLhs && !isConstValue(rhs)) {
            if (auto v = cLhs->as<uint64_t>()) {
                const double num = strictLt ? (denom - 1.0 - static_cast<double>(*v))
                                            : (denom - static_cast<double>(*v));
                return clampProb(num / denom);
            }
        }
        return 0.5;
    }

    double eval1BitOpProb(OperationId def, ValueId resVal) const {
        if (const auto cb = constBit(resVal)) return *cb ? 1.0 : 0.0;
        const auto kind = graph.opKind(def);
        const auto ops = graph.opOperands(def);

        switch (kind) {
        case grhOp::registerReadPort:
        case grhOp::latchReadPort: {
            const auto sym = getOpAttr<std::string>(def, kind == grhOp::latchReadPort ? "latchSymbol" : "regSymbol");
            return (sym && stateOneProb.contains(*sym)) ? stateOneProb.at(*sym) : 0.35;
        }
        case grhOp::registerReadArrayPort:
            return 0.35;
        case grhOp::assign:
            return (ops.size() == 1) ? getSigProb(ops[0]) : 0.5;
        case grhOp::bitNot:
        case grhOp::logicNot:
            return (ops.size() == 1) ? (1.0 - getSigProb(ops[0])) : 0.5;
        case grhOp::bitAnd:
        case grhOp::logicAnd:
            return (ops.size() == 2) ? clampProb(getSigProb(ops[0]) * getSigProb(ops[1])) : 0.5;
        case grhOp::bitOr:
        case grhOp::logicOr:
            if (ops.size() == 2) {
                const double a = getSigProb(ops[0]), b = getSigProb(ops[1]);
                return clampProb(1.0 - (1.0 - a) * (1.0 - b));
            }
            return 0.5;
        case grhOp::bitXor:
            if (ops.size() == 2) {
                const double a = getSigProb(ops[0]), b = getSigProb(ops[1]);
                return clampProb(a * (1.0 - b) + (1.0 - a) * b);
            }
            return 0.5;
        case grhOp::bitXnor:
            if (ops.size() == 2) {
                const double a = getSigProb(ops[0]), b = getSigProb(ops[1]);
                return clampProb(a * b + (1.0 - a) * (1.0 - b));
            }
            return 0.5;
        case grhOp::mux:
            if (ops.size() == 3) {
                const double s = getSigProb(ops[0]);
                return clamp01(s * getSigProb(ops[1]) + (1.0 - s) * getSigProb(ops[2]));
            }
            return 0.5;
        case grhOp::eq:
        case grhOp::caseEq:
        case grhOp::wildcardEq:
            return (ops.size() == 2) ? evalEqProb(ops[0], ops[1]) : 0.5;
        case grhOp::ne:
        case grhOp::caseNe:
        case grhOp::wildcardNe:
            return (ops.size() == 2) ? (1.0 - evalEqProb(ops[0], ops[1])) : 0.5;
        case grhOp::lt:
            return (ops.size() == 2 && ops[0].valid() && !graph.valueSigned(ops[0]))
                ? evalUnsignedBoundProb(ops[0], ops[1], true) : 0.5;
        case grhOp::le:
            return (ops.size() == 2 && ops[0].valid() && !graph.valueSigned(ops[0]))
                ? evalUnsignedBoundProb(ops[0], ops[1], false) : 0.5;
        case grhOp::gt:
            return (ops.size() == 2 && ops[0].valid() && !graph.valueSigned(ops[0]))
                ? evalUnsignedBoundProb(ops[1], ops[0], true) : 0.5;
        case grhOp::ge:
            return (ops.size() == 2 && ops[0].valid() && !graph.valueSigned(ops[0]))
                ? evalUnsignedBoundProb(ops[1], ops[0], false) : 0.5;
        case grhOp::reduceAnd:
        case grhOp::reduceNand:
            if (ops.size() == 1 && ops[0].valid()) {
                const uint32_t k = std::min<uint32_t>(6u, std::max<int32_t>(1, graph.valueWidth(ops[0])));
                const double p = std::ldexp(1.0, -static_cast<int>(k));
                return (kind == grhOp::reduceNand) ? (1.0 - p) : p;
            }
            return 0.5;
        case grhOp::reduceOr:
        case grhOp::reduceNor:
            if (ops.size() == 1 && ops[0].valid()) {
                const auto srcDef = graph.valueIsInput(ops[0]) ? OperationId::invalid() : graph.valueDef(ops[0]);
                if (srcDef.valid() && graph.opKind(srcDef) == grhOp::concat) {
                    const auto lanes = graph.opOperands(srcDef);
                    if (lanes.size() <= 64) {
                        double prodZero = 1.0;
                        for (auto lane : lanes) {
                            if (!lane.valid()) continue;
                            if (graph.valueWidth(lane) == 1) prodZero *= (1.0 - getSigProb(lane));
                            else {
                                const uint32_t lw = std::min<uint32_t>(6u, std::max<int32_t>(1, graph.valueWidth(lane)));
                                prodZero *= std::ldexp(1.0, -static_cast<int>(lw));
                            }
                        }
                        const double pOr = clampProb(1.0 - prodZero);
                        return (kind == grhOp::reduceNor) ? clampProb(1.0 - pOr) : pOr;
                    }
                }
                const uint32_t k = std::min<uint32_t>(6u, std::max<int32_t>(1, graph.valueWidth(ops[0])));
                const double pOr = 1.0 - std::ldexp(1.0, -static_cast<int>(k));
                return (kind == grhOp::reduceNor) ? clampProb(1.0 - pOr) : pOr;
            }
            return 0.5;
        case grhOp::sliceStatic:
            if (ops.size() == 1 && ops[0].valid()) {
                const auto lo = getOpAttr<int64_t>(def, "sliceStart");
                const auto srcDef = graph.valueIsInput(ops[0]) ? OperationId::invalid() : graph.valueDef(ops[0]);
                if (lo && *lo >= 0 && srcDef.valid() && graph.opKind(srcDef) == grhOp::concat) {
                    const auto lanes = graph.opOperands(srcDef);
                    int64_t cur = 0;
                    for (std::size_t i = lanes.size(); i > 0; --i) {
                        if (!lanes[i - 1].valid()) break;
                        const int64_t lw = graph.valueWidth(lanes[i - 1]);
                        if (*lo >= cur && *lo < cur + lw) {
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

    // Detects 1-bit or replicated/strobed masks (`{W{cond}}`, `kReplicate(cond)`, `0 - zext(cond)`,
    // byte strobes `{{8{en1}}, {8{en0}}}`) and returns an upper bound on P(mask != 0).
    std::optional<double> extractMaskNonZeroProb(ValueId m, unsigned depth = 0) const {
        if (depth > 8 || !m.valid()) return std::nullopt;
        if (state_hold::isConstantZero(graph, m)) return 0.0;
        if (graph.valueWidth(m) == 1) return getSigProb(m);
        if (graph.valueIsInput(m)) return std::nullopt;
        const auto def = graph.valueDef(m);
        if (!def.valid()) return std::nullopt;
        const auto kind = graph.opKind(def);
        const auto ops = graph.opOperands(def);

        if ((kind == grhOp::assign || kind == grhOp::replicate) && ops.size() == 1)
            return extractMaskNonZeroProb(ops[0], depth + 1);
        if (kind == grhOp::bitNot && ops.size() == 1) {
            if (const auto allOnes = extractMaskAllOnesProb(ops[0], depth + 1))
                return clamp01(1.0 - *allOnes);
            return std::nullopt;
        }
        if (kind == grhOp::sub && ops.size() == 2 && state_hold::isConstantZero(graph, ops[0]))
            return extractMaskNonZeroProb(ops[1], depth + 1);
        if (kind == grhOp::concat && !ops.empty() && ops.size() <= 64) {
            // Deduplicate identical replicated lanes (`{c, c, ..., c}` or `{{8{e1}}, {8{e0}}}`)
            std::vector<std::pair<uint32_t, double>> distinctLanes;
            for (auto lane : ops) {
                if (!lane.valid() || state_hold::isConstantZero(graph, lane)) continue;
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

    // Dual helper: lower bound on P(mask == all_ones) for clamping OR-masks (`~{W{en}}` or `{W{dis}}`).
    std::optional<double> extractMaskAllOnesProb(ValueId m, unsigned depth = 0) const {
        if (depth > 8 || !m.valid()) return std::nullopt;
        if (graph.valueWidth(m) == 1) return getSigProb(m);
        if (graph.valueIsInput(m)) return std::nullopt;
        const auto def = graph.valueDef(m);
        if (!def.valid()) return std::nullopt;
        const auto kind = graph.opKind(def);
        const auto ops = graph.opOperands(def);

        if ((kind == grhOp::assign || kind == grhOp::replicate) && ops.size() == 1)
            return extractMaskAllOnesProb(ops[0], depth + 1);
        if (kind == grhOp::bitNot && ops.size() == 1) {
            if (const auto nz = extractMaskNonZeroProb(ops[0], depth + 1))
                return clamp01(1.0 - *nz);
            return std::nullopt;
        }
        if (kind == grhOp::concat && !ops.empty() && ops.size() <= 64) {
            const uint32_t firstIdx = ops[0].index;
            for (auto lane : ops)
                if (!lane.valid() || lane.index != firstIdx) return std::nullopt;
            return extractMaskAllOnesProb(ops[0], depth + 1);
        }
        return std::nullopt;
    }

    bool isSelfHoldSlice(const std::string &state, OperationKind readKind, uint32_t regW,
                         ValueId v, uint32_t vLo, uint32_t stLo, uint32_t spanW, unsigned depth = 0) const {
        if (depth > 16 || !v.valid() || spanW == 0 || graph.valueIsInput(v)) return false;
        const auto vw = static_cast<uint32_t>(graph.valueWidth(v));
        if (vLo + spanW > vw || stLo + spanW > regW) return false;
        const auto id = graph.valueDef(v);
        if (!id.valid()) return false;
        const auto kind = graph.opKind(id);
        const auto ops = graph.opOperands(id);

        if (kind == readKind) {
            const auto a = getOpAttr<std::string>(id, readKind == grhOp::registerReadPort ? "regSymbol" : "latchSymbol");
            return a && *a == state && vw == regW && vLo == stLo;
        }
        if (kind == grhOp::assign && ops.size() == 1)
            return isSelfHoldSlice(state, readKind, regW, ops[0], vLo, stLo, spanW, depth + 1);
        if (kind == grhOp::sliceStatic && ops.size() == 1) {
            const auto lo = getOpAttr<int64_t>(id, "sliceStart");
            const auto hi = getOpAttr<int64_t>(id, "sliceEnd");
            if (lo && hi && *lo >= 0 && *hi >= *lo && static_cast<uint32_t>(*hi - *lo + 1) == vw)
                return isSelfHoldSlice(state, readKind, regW, ops[0], static_cast<uint32_t>(*lo) + vLo,
                                       stLo, spanW, depth + 1);
        }
        return false;
    }

    // Representation-invariant expected transition probability of `state[stLo + spanW - 1 : stLo]`
    // given that the enclosing write port is enabled (`w.enable == 1`).
    // Ensures explicit enable (`w.enable = hit, data = d`), data-Mux hold (`Mux(hit, d, state)`),
    // and bitwise write-mask hold (`(state & ~{W{hit}}) | (d & {W{hit}})`) evaluate identically.
    double estimateExpectedFlipGivenEnable(const std::string &state, OperationKind readKind, uint32_t regW,
                                           ValueId v, uint32_t vLo, uint32_t stLo, uint32_t spanW,
                                           unsigned depth = 0) const {
        if (!v.valid() || spanW == 0) return 0.0;
        const auto vw = static_cast<uint32_t>(graph.valueWidth(v));
        if (vLo + spanW > vw || stLo + spanW > regW) return 0.5;
        if (isSelfHoldSlice(state, readKind, regW, v, vLo, stLo, spanW, 0))
            return 0.0;
        if (const auto cb = constBit(v); cb && regW == 1) {
            if (depth == 0) return 0.0;
            const double p1 = stateOneProb.contains(state) ? stateOneProb.at(state) : 0.35;
            return clamp01(std::abs((*cb ? 1.0 : 0.0) - p1));
        }
        if (isConstValue(v)) return (depth == 0) ? 0.0 : 0.5;
        if (depth > 16 || graph.valueIsInput(v))
            return (v.index < maxValIdx) ? std::clamp(valTau[v.index], kMinSignalProb, 1.0) : 0.35;

        const auto id = graph.valueDef(v);
        if (!id.valid()) return 0.35;
        const auto kind = graph.opKind(id);
        const auto ops = graph.opOperands(id);

        if (kind == grhOp::assign && ops.size() == 1)
            return estimateExpectedFlipGivenEnable(state, readKind, regW, ops[0], vLo, stLo, spanW, depth + 1);
        if (kind == grhOp::sliceStatic && ops.size() == 1) {
            const auto lo = getOpAttr<int64_t>(id, "sliceStart");
            const auto hi = getOpAttr<int64_t>(id, "sliceEnd");
            if (lo && hi && *lo >= 0 && *hi >= *lo && static_cast<uint32_t>(*hi - *lo + 1) == vw)
                return estimateExpectedFlipGivenEnable(state, readKind, regW, ops[0],
                                                       static_cast<uint32_t>(*lo) + vLo, stLo, spanW, depth + 1);
        }
        if (kind == grhOp::mux && ops.size() == 3) {
            const double ps = (ops[0].valid() && graph.valueWidth(ops[0]) == 1) ? getSigProb(ops[0]) : 0.5;
            const double ft = estimateExpectedFlipGivenEnable(state, readKind, regW, ops[1], vLo, stLo, spanW, depth + 1);
            const double ff = estimateExpectedFlipGivenEnable(state, readKind, regW, ops[2], vLo, stLo, spanW, depth + 1);
            return clamp01(ps * ft + (1.0 - ps) * ff);
        }
        if (kind == grhOp::concat && !ops.empty() && ops.size() <= 64) {
            uint32_t curLo = 0;
            double maxLaneFlip = 0.0;
            const uint32_t reqHi = vLo + spanW;
            for (std::size_t i = ops.size(); i > 0; --i) {
                if (!ops[i - 1].valid()) return std::clamp(valTau[v.index], kMinSignalProb, 1.0);
                const uint32_t lw = static_cast<uint32_t>(graph.valueWidth(ops[i - 1]));
                const uint32_t curHi = curLo + lw;
                const uint32_t ovLo = std::max(curLo, vLo);
                const uint32_t ovHi = std::min(curHi, reqHi);
                if (ovLo < ovHi) {
                    const double lf = estimateExpectedFlipGivenEnable(
                        state, readKind, regW, ops[i - 1],
                        ovLo - curLo, stLo + (ovLo - vLo), ovHi - ovLo, depth + 1);
                    maxLaneFlip = std::max(maxLaneFlip, lf);
                }
                curLo = curHi;
            }
            return clamp01(maxLaneFlip);
        }
        if (kind == grhOp::bitOr && ops.size() == 2) {
            auto checkMaskArm = [&](ValueId holdArm, ValueId writeArm) -> std::optional<double> {
                if (!holdArm.valid() || graph.valueIsInput(holdArm)) return std::nullopt;
                const auto hDef = graph.valueDef(holdArm);
                if (!hDef.valid() || graph.opKind(hDef) != grhOp::bitAnd) return std::nullopt;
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
                    ? std::clamp(valTau[writeArm.index], kMinSignalProb, 1.0) : 0.5;
                if (writeArm.valid() && !graph.valueIsInput(writeArm)) {
                    const auto wDef = graph.valueDef(writeArm);
                    if (wDef.valid() && graph.opKind(wDef) == grhOp::bitAnd) {
                        const auto wOps = graph.opOperands(wDef);
                        if (wOps.size() == 2) {
                            const bool m0 = extractMaskNonZeroProb(wOps[0]).has_value();
                            const bool m1 = extractMaskNonZeroProb(wOps[1]).has_value();
                            if (m0 && !m1 && wOps[1].index < maxValIdx)
                                dTau = std::clamp(valTau[wOps[1].index], kMinSignalProb, 1.0);
                            else if (m1 && !m0 && wOps[0].index < maxValIdx)
                                dTau = std::clamp(valTau[wOps[0].index], kMinSignalProb, 1.0);
                        }
                    }
                }
                return clamp01(pWrite * dTau);
            };
            if (const auto f0 = checkMaskArm(ops[0], ops[1])) return *f0;
            if (const auto f1 = checkMaskArm(ops[1], ops[0])) return *f1;
        }
        return (v.index < maxValIdx) ? std::clamp(valTau[v.index], kMinSignalProb, 1.0) : 0.35;
    }

    void buildTopoOrder() {
        topoOps.clear();
        topoOps.reserve(graph.operations().size());
        std::vector<uint8_t> state(maxOpIdx, 0);
        auto isStateCut = [](OperationKind k) {
            return k == grhOp::registerReadPort || k == grhOp::latchReadPort ||
                   k == grhOp::registerReadArrayPort || k == grhOp::constant ||
                   k == grhOp::registerDecl || k == grhOp::latch;
        };
        std::vector<std::pair<OperationId, std::size_t>> stack;
        for (auto rootOp : graph.operations()) {
            if (state[rootOp.index] != 0) continue;
            stack.emplace_back(rootOp, 0);
            while (!stack.empty()) {
                auto &[id, nextIdx] = stack.back();
                if (state[id.index] == 2) { stack.pop_back(); continue; }
                state[id.index] = 1;
                const auto kind = graph.opKind(id);
                if (!isStateCut(kind)) {
                    const auto ops = graph.opOperands(id);
                    bool pushed = false;
                    while (nextIdx < ops.size()) {
                        const ValueId u = ops[nextIdx++];
                        if (!u.valid() || graph.valueIsInput(u)) continue;
                        const OperationId def = graph.valueDef(u);
                        if (!def.valid() || state[def.index] != 0) continue;
                        stack.emplace_back(def, 0);
                        pushed = true;
                        break;
                    }
                    if (pushed) continue;
                }
                state[id.index] = 2;
                topoOps.push_back(id);
                stack.pop_back();
            }
        }
    }

    double evalOpTau(OperationId id) const {
        const auto kind = graph.opKind(id);
        const auto ops = graph.opOperands(id);

        switch (kind) {
        case grhOp::constant:
        case grhOp::registerDecl:
        case grhOp::latch:
        case grhOp::dpicImport:
            return 0.0;
        case grhOp::registerReadPort:
        case grhOp::latchReadPort:
        case grhOp::registerReadArrayPort: {
            const char *key = kind == grhOp::latchReadPort ? "latchSymbol" : "regSymbol";
            const auto sym = getOpAttr<std::string>(id, key);
            double st = (sym && stateTau.contains(*sym)) ? stateTau.at(*sym) : 0.25;
            if (kind == grhOp::registerReadArrayPort) {
                double maxAddrTau = 0.0;
                for (auto u : ops)
                    if (u.valid() && u.index < maxValIdx) maxAddrTau = std::max(maxAddrTau, valTau[u.index]);
                return clamp01(std::max(maxAddrTau, st * 0.25));
            }
            return st;
        }
        case grhOp::assign:
        case grhOp::replicate:
            return (ops.size() == 1 && ops[0].valid() && ops[0].index < maxValIdx) ? valTau[ops[0].index] : 0.0;
        case grhOp::bitAnd:
            if (ops.size() == 2 && ops[0].valid() && ops[1].valid()) {
                if (state_hold::isConstantZero(graph, ops[0]) || state_hold::isConstantZero(graph, ops[1]))
                    return 0.0;
                double raw = std::max(valTau[ops[0].index], valTau[ops[1].index]);
                // FIRRTL/CIRCT canonicalizes `Mux(cond, x, 0)` to `x & {W{cond}}`:
                // when mask == 0 (prob 1 - pm), output is held at 0 and cannot transition across disabled cycles.
                if (const auto pm0 = extractMaskNonZeroProb(ops[0])) {
                    raw = std::min({raw, 1.0 - (1.0 - *pm0) * (1.0 - *pm0),
                                    valTau[ops[0].index] + (*pm0) * valTau[ops[1].index]});
                }
                if (const auto pm1 = extractMaskNonZeroProb(ops[1])) {
                    raw = std::min({raw, 1.0 - (1.0 - *pm1) * (1.0 - *pm1),
                                    valTau[ops[1].index] + (*pm1) * valTau[ops[0].index]});
                }
                const auto res = graph.opResults(id);
                if (res.size() == 1 && res[0].valid() && graph.valueWidth(res[0]) == 1) {
                    const double p = getSigProb(res[0]);
                    raw = std::min(raw, 2.0 * std::min(p, 1.0 - p));
                }
                return clamp01(raw);
            }
            break;
        case grhOp::bitOr:
            if (ops.size() == 2 && ops[0].valid() && ops[1].valid()) {
                double raw = std::max(valTau[ops[0].index], valTau[ops[1].index]);
                if (const auto po0 = extractMaskAllOnesProb(ops[0])) {
                    raw = std::min({raw, 1.0 - (*po0) * (*po0),
                                    valTau[ops[0].index] + (1.0 - *po0) * valTau[ops[1].index]});
                }
                if (const auto po1 = extractMaskAllOnesProb(ops[1])) {
                    raw = std::min({raw, 1.0 - (*po1) * (*po1),
                                    valTau[ops[1].index] + (1.0 - *po1) * valTau[ops[0].index]});
                }
                const auto res = graph.opResults(id);
                if (res.size() == 1 && res[0].valid() && graph.valueWidth(res[0]) == 1) {
                    const double p = getSigProb(res[0]);
                    raw = std::min(raw, 2.0 * std::min(p, 1.0 - p));
                }
                return clamp01(raw);
            }
            break;
        case grhOp::mux:
            if (ops.size() == 3 && ops[0].valid() && ops[1].valid() && ops[2].valid()) {
                const double ps = (graph.valueWidth(ops[0]) == 1) ? getSigProb(ops[0]) : 0.5;
                const double ts = valTau[ops[0].index];
                const double tt = valTau[ops[1].index];
                const double tf = valTau[ops[2].index];
                double raw = clamp01(std::max(ts, ps * tt + (1.0 - ps) * tf));
                // Zero-gate / constant-arm attenuation: output cannot change on consecutive disabled cycles
                if (tf == 0.0) raw = std::min(raw, 1.0 - (1.0 - ps) * (1.0 - ps));
                if (tt == 0.0) raw = std::min(raw, 1.0 - ps * ps);
                return clamp01(raw);
            }
            break;
        case grhOp::sliceStatic:
            if (ops.size() == 1 && ops[0].valid()) {
                const auto lo = getOpAttr<int64_t>(id, "sliceStart");
                const auto hi = getOpAttr<int64_t>(id, "sliceEnd");
                const auto srcDef = graph.valueIsInput(ops[0]) ? OperationId::invalid() : graph.valueDef(ops[0]);
                if (lo && hi && *lo >= 0 && *hi >= *lo && srcDef.valid() && graph.opKind(srcDef) == grhOp::concat) {
                    const auto lanes = graph.opOperands(srcDef);
                    int64_t cur = 0;
                    double maxLaneTau = 0.0;
                    for (std::size_t i = lanes.size(); i > 0; --i) {
                        if (!lanes[i - 1].valid()) break;
                        const int64_t lw = graph.valueWidth(lanes[i - 1]);
                        if (std::max<int64_t>(cur, *lo) < std::min<int64_t>(cur + lw, *hi + 1))
                            maxLaneTau = std::max(maxLaneTau, valTau[lanes[i - 1].index]);
                        cur += lw;
                    }
                    return clamp01(maxLaneTau);
                }
                return valTau[ops[0].index];
            }
            break;
        default:
            break;
        }
        // Fréchet shared-gate bound across correlated bus/datapath operands
        double maxInTau = 0.0;
        for (auto u : ops) {
            if (u.valid() && u.index < maxValIdx) maxInTau = std::max(maxInTau, valTau[u.index]);
        }
        double tau = clamp01(maxInTau);
        const auto results = graph.opResults(id);
        if (results.size() == 1 && results[0].valid() && graph.valueWidth(results[0]) == 1) {
            const double p = getSigProb(results[0]);
            tau = std::min(tau, 2.0 * std::min(p, 1.0 - p));
        }
        return clamp01(tau);
    }

public:
    Evaluator(const Graph &g, const GrhSimExecutionPlan &p, ValueId clk)
        : graph(g), plan(p), clock(clk) {
        for (auto v : graph.values()) maxValIdx = std::max(maxValIdx, std::size_t(v.index) + 1);
        for (auto op : graph.operations()) maxOpIdx = std::max(maxOpIdx, std::size_t(op.index) + 1);
        sigProbVal.assign(maxValIdx, 0.35);
        valTau.assign(maxValIdx, 0.35);
    }

    Result compute() {
        buildTopoOrder();

        // Initialize primary inputs: clock toggles every cycle; non-clock top-level pins (reset, dump, etc.) are quasi-static.
        for (auto v : graph.values()) {
            if (graph.valueIsInput(v)) {
                sigProbVal[v.index] = (v == clock) ? 0.5 : kMinSignalProb;
                valTau[v.index] = (v == clock) ? 1.0 : kMinSignalProb;
            } else if (const auto cb = constBit(v)) {
                sigProbVal[v.index] = *cb ? 1.0 : 0.0;
                valTau[v.index] = 0.0;
            } else if (isConstValue(v)) {
                valTau[v.index] = 0.0;
            }
        }
        for (const auto &w : plan.writes) {
            stateOneProb[w.state] = 0.35;
            stateTau[w.state] = 0.35;
        }

        std::vector<double> wEnProb(plan.writes.size(), 0.35);
        std::vector<double> wFlipRate(plan.writes.size(), 0.35);

        // 5-pass joint fixed-point propagation of 1-bit truth probabilities P(v=1) and value/state transition rates tau(v)
        for (int iter = 0; iter < 5; ++iter) {
            // 1) Bottom-up topological evaluation of P(v=1) and tau(v) across the entire combinational DAG
            for (auto opId : topoOps) {
                for (auto r : graph.opResults(opId)) {
                    if (r.valid() && r.index < maxValIdx && graph.valueWidth(r) == 1)
                        sigProbVal[r.index] = eval1BitOpProb(opId, r);
                }
                const double t = evalOpTau(opId);
                for (auto r : graph.opResults(opId)) {
                    if (r.valid() && r.index < maxValIdx) valTau[r.index] = t;
                }
            }

            // 2) Re-evaluate writer enable probabilities, representation-invariant flip rates, and next-state P / tau
            std::unordered_map<std::string, double> nextTauSum;
            std::unordered_map<std::string, double> nextOneWeighted;
            std::unordered_map<std::string, double> nextEnSum;
            for (const auto &[sym, _] : stateTau) nextTauSum[sym] = 0.0;

            for (std::size_t i = 0; i < plan.writes.size(); ++i) {
                const auto &w = plan.writes[i];
                if (w.shadowed || w.enableProof == GrhSimExecutionPlan::Predicate::False ||
                    w.maskNonzeroProof == GrhSimExecutionPlan::Predicate::False) {
                    wEnProb[i] = 0.0;
                    wFlipRate[i] = 0.0;
                    continue;
                }
                if (w.enableProof == GrhSimExecutionPlan::Predicate::True) wEnProb[i] = 1.0;
                else if (w.enable.valid() && graph.valueWidth(w.enable) == 1) wEnProb[i] = getSigProb(w.enable);
                else wEnProb[i] = 0.35;

                const auto kind = graph.opKind(w.operation);
                double expectedFlipGivenEn = 0.5;
                if (!w.memory && w.data.valid()) {
                    const auto readKind = kind == grhOp::latchWritePort
                        ? grhOp::latchReadPort : grhOp::registerReadPort;
                    expectedFlipGivenEn = estimateExpectedFlipGivenEnable(
                        w.state, readKind, w.dataWidth, w.data, 0, 0, w.dataWidth, 0);
                    if (w.dataWidth == 1 && w.data.index < maxValIdx) {
                        const double pData = getSigProb(w.data);
                        nextOneWeighted[w.state] += wEnProb[i] * pData;
                        nextEnSum[w.state] += wEnProb[i];
                    }
                }

                const double flipRate = clamp01(wEnProb[i] * expectedFlipGivenEn);
                wFlipRate[i] = flipRate;
                nextTauSum[w.state] = clamp01(nextTauSum[w.state] + flipRate);
            }

            // Banked accumulate registers do not wake downstream readers
            for (auto opId : graph.operations()) {
                if (graph.opKind(opId) == grhOp::registerWritePort &&
                    getOpAttr<bool>(opId, "accumulate").value_or(false)) {
                    if (const auto sym = getOpAttr<std::string>(opId, "regSymbol")) {
                        nextTauSum[*sym] = 0.0;
                    }
                }
            }

            for (auto &[sym, st] : stateTau) {
                st = std::clamp(nextTauSum[sym], kMinSignalProb, 1.0);
            }
            for (auto &[sym, p1] : stateOneProb) {
                if (nextEnSum.contains(sym) && nextEnSum[sym] > 0.0) {
                    const double en = std::min(1.0, nextEnSum[sym]);
                    const double dAvg = clamp01(nextOneWeighted[sym] / nextEnSum[sym]);
                    const double markovStep = en * dAvg + (1.0 - en) * p1;
                    p1 = clampProb(0.15 * 0.35 + 0.85 * markovStep);
                }
            }
        }

        // Note: `plan.activeFlagBits` is bits-per-word (8), NOT total active IDs!
        // Compute the true active ID count across all groups and activation tables.
        std::size_t numActiveIds = plan.activeFlagBits;
        for (const auto &grp : plan.groups)
            if (grp.phase == GrhSimExecutionPlan::Phase::Compute)
                numActiveIds = std::max(numActiveIds, grp.activeId + 1);
        for (const auto &inAct : plan.inputs)
            for (auto tgt : inAct.targets) numActiveIds = std::max<std::size_t>(numActiveIds, tgt + 1);
        for (const auto &bdAct : plan.boundaries)
            for (auto tgt : bdAct.targets) numActiveIds = std::max<std::size_t>(numActiveIds, tgt + 1);
        for (const auto &stAct : plan.states)
            for (auto tgt : stAct.targets) numActiveIds = std::max<std::size_t>(numActiveIds, tgt + 1);

        std::vector<double> activeMaxRate(numActiveIds, kMinWakeupPrior);
        auto addAct = [&](uint32_t target, double rate) {
            if (target < activeMaxRate.size())
                activeMaxRate[target] = std::max(activeMaxRate[target], clamp01(rate));
        };
        for (const auto &inAct : plan.inputs) {
            const double r = (inAct.value == clock) ? 1.0 : kMinSignalProb;
            for (auto tgt : inAct.targets) addAct(tgt, r);
        }
        for (const auto &bdAct : plan.boundaries) {
            const double r = (bdAct.value.valid() && bdAct.value.index < maxValIdx)
                ? valTau[bdAct.value.index] : 0.25;
            for (auto tgt : bdAct.targets) addAct(tgt, r);
        }
        for (const auto &stAct : plan.states) {
            double r = stateTau.contains(stAct.symbol) ? stateTau.at(stAct.symbol) : 0.25;
            if (stAct.rowSelective) r *= 0.25;
            for (auto tgt : stAct.targets) addAct(tgt, r);
        }

        Result out;
        out.opInputTau.assign(maxOpIdx, 1.0);
        out.writeEnableProb.assign(maxOpIdx, 1.0);
        for (auto opId : graph.operations()) {
            const auto ops = graph.opOperands(opId);
            if (ops.empty()) {
                double maxResTau = 0.0;
                for (auto r : graph.opResults(opId))
                    if (r.valid() && r.index < maxValIdx) maxResTau = std::max(maxResTau, valTau[r.index]);
                out.opInputTau[opId.index] = clamp01(maxResTau);
            } else {
                double maxTau = 0.0;
                for (auto u : ops) if (u.valid() && u.index < maxValIdx) maxTau = std::max(maxTau, valTau[u.index]);
                out.opInputTau[opId.index] = clamp01(maxTau);
            }
        }
        for (std::size_t i = 0; i < plan.writes.size(); ++i) {
            const auto &w = plan.writes[i];
            const double eff = (w.enableProof == GrhSimExecutionPlan::Predicate::True)
                ? wFlipRate[i] : std::max(wFlipRate[i], 0.5 * (wEnProb[i] + wFlipRate[i]));
            out.writeEnableProb[w.operation.index] = std::clamp(eff, kMinWakeupPrior, 1.0);
        }

        double sumPrior = 0.0;
        std::size_t cntCompute = 0, cntLow = 0, cntMid = 0, cntHigh = 0;
        for (const auto &grp : plan.groups) {
            if (grp.phase == GrhSimExecutionPlan::Phase::Compute && grp.activeId < activeMaxRate.size()) {
                const double p = std::clamp(activeMaxRate[grp.activeId], kMinWakeupPrior, 1.0);
                out.supernodePrior[grp.supernode] = p;
                sumPrior += p;
                ++cntCompute;
                if (p < 0.20) ++cntLow;
                else if (p < 0.50) ++cntMid;
                else ++cntHigh;
            } else {
                out.supernodePrior[grp.supernode] = 1.0;
            }
        }
        std::cout << "STATIC SPARSITY PRIOR compute_groups=" << cntCompute
                  << " mean_wakeup_prior=" << (cntCompute ? sumPrior / cntCompute : 0.0)
                  << " buckets(low<0.2=" << cntLow << ",mid=" << cntMid << ",high>=0.5=" << cntHigh << ")"
                  << std::endl;
        return out;
    }
};

inline Result analyze(const Graph &g, const GrhSimExecutionPlan &plan, ValueId clock) {
    Evaluator ev(g, plan, clock);
    return ev.compute();
}

} // namespace static_sparsity
