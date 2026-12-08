#pragma once
#include "core/grh.hpp"
#include "emit/grhsim_execution_plan.hpp"
#include <algorithm>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <map>
#include <optional>
#include <set>
#include <tuple>
#include "slang/numeric/SVInt.h"

namespace state_hold {
using namespace wolvrix::lib::grh;
// Some denotes a syntactic old-value arm, not a proved feasible path or rate.
enum class Hold { None=0, Some=1, Always=2 };

inline std::optional<slang::SVInt> parseConstant(const Graph &graph, ValueId value) {
    if (!value.valid() || graph.valueIsInput(value)) return std::nullopt;
    const auto def = graph.valueDef(value);
    if (!def.valid() || graph.opKind(def) != OperationKind::kConstant) return std::nullopt;
    const std::string *lit = nullptr;
    for (const auto &kv : graph.opAttrs(def)) {
        if (kv.key == "constValue" && std::holds_alternative<std::string>(kv.value)) {
            lit = &std::get<std::string>(kv.value);
            break;
        }
    }
    if (!lit) return std::nullopt;
    std::string compact;
    for (char ch : *lit)
        if (ch != '_' && !std::isspace(static_cast<unsigned char>(ch))) compact.push_back(ch);
    try {
        slang::SVInt parsed = slang::SVInt::fromString(compact);
        if (parsed.hasUnknown()) return std::nullopt;
        return parsed;
    } catch (...) {
        return std::nullopt;
    }
}

inline bool isConstantZero(const Graph &graph, ValueId value) {
    const auto c = parseConstant(graph, value);
    return c && c->countOnes() == 0;
}

class Analyzer {
    const Graph &graph;
    std::string state;
    OperationKind readKind;
    uint32_t regWidth;
    bool bitHoldFix = false;
    std::map<uint32_t, Hold> legacyMemo;
    std::set<uint32_t> legacyActive;
    using RangeKey = std::tuple<uint32_t, uint32_t, uint32_t>;
    std::map<RangeKey, Hold> rangeMemo;
    std::set<RangeKey> rangeActive;

    template <typename T>
    std::optional<T> getOpAttr(OperationId id, std::string_view key) const {
        for (const auto &kv : graph.opAttrs(id))
            if (kv.key == key && std::holds_alternative<T>(kv.value))
                return std::get<T>(kv.value);
        return std::nullopt;
    }

public:
    Analyzer(const Graph &g, std::string s, OperationKind k, uint32_t w, bool bitFix = false)
        : graph(g), state(std::move(s)), readKind(k), regWidth(w), bitHoldFix(bitFix) {}

    Hold getLegacy(ValueId v, unsigned depth = 0) {
        if (depth > 256 || !v.valid() || static_cast<uint32_t>(graph.valueWidth(v)) != regWidth || graph.valueIsInput(v))
            return Hold::None;
        if (legacyMemo.contains(v.index)) return legacyMemo.at(v.index);
        if (!legacyActive.insert(v.index).second) return Hold::None;
        auto result = Hold::None;
        const auto id = graph.valueDef(v);
        if (id.valid()) {
            const auto kind = graph.opKind(id);
            const auto ops = graph.opOperands(id);
            if (kind == readKind) {
                const auto a = getOpAttr<std::string>(id, readKind == OperationKind::kRegisterReadPort ? "regSymbol" : "latchSymbol");
                if (a && *a == state) result = Hold::Always;
            } else if (kind == OperationKind::kAssign && ops.size() == 1) {
                result = getLegacy(ops[0], depth + 1);
            } else if (kind == OperationKind::kMux && ops.size() == 3) {
                const auto a = getLegacy(ops[1], depth + 1);
                const auto b = getLegacy(ops[2], depth + 1);
                if (a == Hold::Always && b == Hold::Always) result = Hold::Always;
                else if (a != Hold::None || b != Hold::None) result = Hold::Some;
            }
        }
        legacyActive.erase(v.index);
        legacyMemo[v.index] = result;
        return result;
    }

    // Exact bit-range self-hold check: verifies whether `v[vLo + spanWidth - 1 : vLo]`
    // syntactically holds `state[stateLo + spanWidth - 1 : stateLo]`.
    Hold getRange(ValueId v, uint32_t vLo, uint32_t stateLo, uint32_t spanWidth, unsigned depth = 0) {
        if (depth > 256 || !v.valid() || spanWidth == 0 || graph.valueIsInput(v)) return Hold::None;
        const auto vw = static_cast<uint32_t>(graph.valueWidth(v));
        if (vLo + spanWidth > vw || stateLo + spanWidth > regWidth) return Hold::None;
        const RangeKey key{v.index, vLo, stateLo * 65537u + spanWidth};
        if (const auto it = rangeMemo.find(key); it != rangeMemo.end()) return it->second;
        if (!rangeActive.insert(key).second) return Hold::None;

        auto result = Hold::None;
        const auto id = graph.valueDef(v);
        if (id.valid()) {
            const auto kind = graph.opKind(id);
            const auto ops = graph.opOperands(id);
            if (kind == readKind) {
                const auto a = getOpAttr<std::string>(id, readKind == OperationKind::kRegisterReadPort ? "regSymbol" : "latchSymbol");
                if (a && *a == state && vw == regWidth && vLo == stateLo) {
                    result = Hold::Always;
                }
            } else if (kind == OperationKind::kAssign && ops.size() == 1) {
                result = getRange(ops[0], vLo, stateLo, spanWidth, depth + 1);
            } else if (kind == OperationKind::kSliceStatic && ops.size() == 1) {
                const auto lo = getOpAttr<int64_t>(id, "sliceStart");
                const auto hi = getOpAttr<int64_t>(id, "sliceEnd");
                if (lo && hi && *lo >= 0 && *hi >= *lo &&
                    static_cast<uint32_t>(*hi - *lo + 1) == vw) {
                    result = getRange(ops[0], static_cast<uint32_t>(*lo) + vLo,
                                      stateLo, spanWidth, depth + 1);
                }
            } else if (kind == OperationKind::kMux && ops.size() == 3) {
                const auto a = getRange(ops[1], vLo, stateLo, spanWidth, depth + 1);
                const auto b = getRange(ops[2], vLo, stateLo, spanWidth, depth + 1);
                if (a == Hold::Always && b == Hold::Always) result = Hold::Always;
                else if (a != Hold::None || b != Hold::None) result = Hold::Some;
            } else if (kind == OperationKind::kConcat && !ops.empty()) {
                // In Wolvrix GRH IR, kConcat operands are MSB-first: ops.back() is at bit 0.
                uint32_t curLo = 0;
                bool allAlways = true;
                bool allCanHold = true;
                const uint32_t reqHi = vLo + spanWidth;
                for (std::size_t i = ops.size(); i > 0; --i) {
                    const ValueId lane = ops[i - 1];
                    if (!lane.valid()) { allCanHold = false; allAlways = false; break; }
                    const uint32_t lw = static_cast<uint32_t>(graph.valueWidth(lane));
                    const uint32_t curHi = curLo + lw;
                    const uint32_t ovLo = std::max(curLo, vLo);
                    const uint32_t ovHi = std::min(curHi, reqHi);
                    if (ovLo < ovHi) {
                        const Hold h = getRange(lane, ovLo - curLo, stateLo + (ovLo - vLo), ovHi - ovLo, depth + 1);
                        if (h == Hold::None) { allCanHold = false; allAlways = false; break; }
                        if (h != Hold::Always) allAlways = false;
                    }
                    curLo = curHi;
                }
                if (allCanHold) result = allAlways ? Hold::Always : Hold::Some;
            } else if (kind == OperationKind::kOr && ops.size() == 2) {
                // Bitwise masked update: `(old & keepMask) | (newVal & writeMask)`.
                auto checkMaskedOld = [&](ValueId arm) -> bool {
                    if (!arm.valid()) return false;
                    if (getRange(arm, vLo, stateLo, spanWidth, depth + 1) != Hold::None) return true;
                    if (graph.valueIsInput(arm)) return false;
                    const auto armDef = graph.valueDef(arm);
                    if (!armDef.valid() || graph.opKind(armDef) != OperationKind::kAnd) return false;
                    const auto andOps = graph.opOperands(armDef);
                    if (andOps.size() != 2) return false;
                    return (!isConstantZero(graph, andOps[1]) &&
                            getRange(andOps[0], vLo, stateLo, spanWidth, depth + 1) != Hold::None) ||
                           (!isConstantZero(graph, andOps[0]) &&
                            getRange(andOps[1], vLo, stateLo, spanWidth, depth + 1) != Hold::None);
                };
                if (checkMaskedOld(ops[0]) || checkMaskedOld(ops[1])) {
                    result = Hold::Some;
                }
            }
        }
        rangeActive.erase(key);
        rangeMemo[key] = result;
        return result;
    }

    Hold get(ValueId v) {
        return bitHoldFix ? getRange(v, 0, 0, regWidth, 0) : getLegacy(v, 0);
    }
};

inline Hold classify(const Graph &g, const wolvrix::lib::emit::GrhSimExecutionPlan::Write &w, bool bitHoldFix = false) {
    const auto kind = g.opKind(w.operation);
    const auto ops = g.opOperands(w.operation);
    if (w.memory || ops.size() < 3) return Hold::None;
    if (kind != OperationKind::kRegisterWritePort && kind != OperationKind::kLatchWritePort)
        return Hold::None;
    Analyzer a(g, w.state,
               kind == OperationKind::kRegisterWritePort ? OperationKind::kRegisterReadPort
                                                         : OperationKind::kLatchReadPort,
               w.dataWidth, bitHoldFix);
    return a.get(ops[1]);
}

inline std::vector<int> classifyAll(const Graph &g, const wolvrix::lib::emit::GrhSimExecutionPlan &plan,
                                    bool bitHoldFix = false) {
    std::vector<int> holds(plan.writes.size(), 0);
    uint64_t counts[3] = {0, 0, 0};
    for (std::size_t i = 0; i < plan.writes.size(); ++i) {
        const int h = int(classify(g, plan.writes[i], bitHoldFix));
        holds[i] = h;
        if (h >= 0 && h < 3) ++counts[h];
    }
    std::cout << "STATE HOLD (" << (bitHoldFix ? "bit-hold-fix" : "legacy") << ") writers=" << plan.writes.size()
              << " none=" << counts[0] << " conditional_path=" << counts[1]
              << " all_paths_old=" << counts[2] << std::endl;
    return holds;
}

inline void write(const Graph &g, const wolvrix::lib::emit::GrhSimExecutionPlan &plan,
                  const std::filesystem::path &out, bool bitHoldFix = false,
                  const std::string &filename = "writer_holds.csv") {
    const auto holds = classifyAll(g, plan, bitHoldFix);
    std::ofstream f(out / filename);
    f << "operation,memory,hold_class,enable_proof,mask_proof\n";
    for (std::size_t i = 0; i < plan.writes.size(); ++i) {
        const auto &w = plan.writes[i];
        f << w.operation.index << ',' << w.memory << ',' << holds[i] << ','
          << int(w.enableProof) << ',' << int(w.maskNonzeroProof) << '\n';
    }
    if (!f) throw std::runtime_error("writer hold output failed");
}
} // namespace state_hold
