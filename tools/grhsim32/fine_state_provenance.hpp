// Source provenance preserves writer ownership until assignment time.
#pragma once
#include "arrival_context_cost.hpp"
#include "core/grh.hpp"
#include "emit/grhsim_activity_model.hpp"
#include "trigger_context_activity.hpp"
#include "state_hold_analysis.hpp"
#include "fine_guard_classification.hpp"
#include <unordered_map>
#include <unordered_set>

namespace arrival_context {
struct VectorHash {
    std::size_t operator()(const std::vector<uint32_t> &v) const {
        std::size_t h=0xcbf29ce484222325ULL;
        for(auto x:v)h=(h^x)*0x100000001b3ULL;
        return h;
    }
};
class Provenance {
    using Graph=wolvrix::lib::grh::Graph;
    using OpId=wolvrix::lib::grh::OperationId;
    using ValueId=wolvrix::lib::grh::ValueId;
    using Kind=wolvrix::lib::grh::OperationKind;
    const Graph &graph;
    const wolvrix::lib::emit::GrhSimActivityReport &activity;
    const std::map<std::string,uint32_t> &owners;
    ValueId clock;
    const trigger_context::Analysis &causes;
    std::map<uint32_t,std::set<uint32_t>> rootCauses;
    uint32_t annotate(uint32_t sid,const std::vector<uint32_t> &ids) {
        for(auto rid:sets.at(sid))rootCauses[rid].insert(ids.begin(),ids.end());
        return sid;
    }
    std::vector<uint32_t> memo;
    std::vector<uint8_t> visiting;
    std::map<std::tuple<uint32_t,uint64_t,uint32_t,std::string>,uint32_t> rootIds;
    std::map<uint32_t,std::string> rootStates;
    std::unordered_map<std::vector<uint32_t>,uint32_t,VectorHash> setIds;
    uint32_t fallback=0;
    template<class T> static T attr(const wolvrix::lib::grh::Operation &op,const char *name) {
        const auto a=op.attr(name);return a&&std::holds_alternative<T>(*a)?std::get<T>(*a):T{};
    }
    uint32_t root(uint32_t owner,uint64_t mask,uint32_t kind,const std::string &stateName = {}) {
        if(!mask)return 0;
        auto [it,added]=rootIds.try_emplace({owner,mask,kind,stateName},roots.size());
        if(added) { roots.push_back({owner,mask,kind}); if(!stateName.empty())rootStates[it->second]=stateName; }
        return intern({it->second});
    }
    std::optional<uint32_t> fixed(OpId id) {
        const auto op=graph.getOperation(id); const auto kind=op.kind();
        if(kind==Kind::kConstant||kind==Kind::kRegister||kind==Kind::kLatch||kind==Kind::kMemory||kind==Kind::kDpicImport)
            return 0;
        if(kind==Kind::kRegisterReadPort||kind==Kind::kLatchReadPort) return state(op);
        if(kind==Kind::kRegisterWritePort||kind==Kind::kLatchWritePort||kind==Kind::kMemoryWritePort||
           kind==Kind::kMemoryFillPort||kind==Kind::kDpicCall||kind==Kind::kSystemTask)
            return annotate(root(noOwner,activity.operationMasks.at(id.index),0),
                causes.operationCauses.contains(id.index)?causes.operationCauses.at(id.index):std::vector<uint32_t>{});
        return std::nullopt;
    }
    uint32_t state(const wolvrix::lib::grh::Operation &op) {
        const auto key=op.kind()==Kind::kMemoryReadPort?"memSymbol":
                       op.kind()==Kind::kLatchReadPort?"latchSymbol":"regSymbol";
        const auto symbol=attr<std::string>(op,key);
        const auto mask=activity.stateMasks.find(symbol);
        if(mask==activity.stateMasks.end()||!mask->second)return 0;
        const auto owner=owners.find(symbol);
        if(owner==owners.end()||owner->second==noOwner){++unownedStateReferences;return root(noOwner,unknown,0);}
        return annotate(root(owner->second,mask->second,1,symbol),
                        causes.stateCauses.contains(symbol)?causes.stateCauses.at(symbol):std::vector<uint32_t>{});
    }
    uint32_t value(ValueId id) {
        if(graph.valueIsInput(id))return root(noOwner,id==clock?3:unknown,0);
        const auto op=graph.valueDef(id);
        return op.valid()?memo.at(op.index):fallback;
    }
public:
    std::vector<Root> roots;
    std::vector<std::vector<uint32_t>> sets;
    uint64_t cycleEdges=0,unownedStateReferences=0,visits=0;
    Provenance(const Graph &g,const wolvrix::lib::emit::GrhSimActivityReport &a,
               const std::map<std::string,uint32_t> &o,ValueId c,const trigger_context::Analysis &t)
        :graph(g),activity(a),owners(o),clock(c),causes(t) {
        std::size_t n=1;for(auto op:g.operations())n=std::max(n,std::size_t(op.index)+1);
        memo.assign(n,UINT32_MAX);visiting.resize(n);
        intern({});fallback=root(noOwner,unknown,0);
    }
    void writeCauseLinks(const std::filesystem::path &out) const {
        std::ofstream stateFile(out/"root_states.txtdata");
        stateFile<<"grhsim-fine-root-states-v1 "<<rootStates.size()<<'\n';
        for(const auto &[id,name]:rootStates)stateFile<<id<<' '<<std::quoted(name)<<'\n';
        std::ofstream file(out/"root_causes.txtdata");
        file<<"grhsim-trigger-root-causes-v1 "<<roots.size()<<' '<<causes.causes.size()<<'\n';
        for(uint32_t id=0;id<roots.size();++id) {
            file<<id<<' '<<(rootCauses.contains(id)?rootCauses.at(id).size():0);
            if(rootCauses.contains(id))for(auto cause:rootCauses.at(id))file<<' '<<cause;
            file<<'\n';
        }
        if(!file)throw std::runtime_error("root cause links output failed");
    }
    uint32_t intern(std::vector<uint32_t> v) {
        std::sort(v.begin(),v.end());v.erase(std::unique(v.begin(),v.end()),v.end());
        auto [it,added]=setIds.try_emplace(v,sets.size());
        if(added)sets.push_back(std::move(v));
        return it->second;
    }
    uint32_t merge(const std::vector<uint32_t> &ids) {
        if(ids.empty())return 0;
        if(std::all_of(ids.begin(),ids.end(),[&](auto x){return x==ids[0];}))return ids[0];
        std::vector<uint32_t> v;
        for(auto id:ids) v.insert(v.end(),sets.at(id).begin(),sets.at(id).end());
        return intern(std::move(v));
    }
    uint32_t operation(OpId requested) {
        if(memo.at(requested.index)!=UINT32_MAX)return memo[requested.index];
        std::vector<std::pair<OpId,std::size_t>> stack{{requested,0}};
        while(!stack.empty()) {
            auto &[id,next]=stack.back();
            if(memo[id.index]!=UINT32_MAX){visiting[id.index]=0;stack.pop_back();continue;}
            if(auto terminal=fixed(id)){memo[id.index]=*terminal;visiting[id.index]=0;stack.pop_back();++visits;continue;}
            visiting[id.index]=1;
            const auto op=graph.getOperation(id);
            bool pushed=false;
            while(next<op.operands().size()) {
                const auto operand=op.operands()[next++];
                const auto dependency=graph.valueDef(operand);
                if(!dependency.valid()||graph.valueIsInput(operand)||memo[dependency.index]!=UINT32_MAX)continue;
                if(visiting[dependency.index]){++cycleEdges;continue;}
                stack.push_back({dependency,0});pushed=true;break;
            }
            if(pushed)continue;
            std::vector<uint32_t> sources;
            for(auto operand:op.operands()) {
                auto s=value(operand);sources.push_back(s==UINT32_MAX?fallback:s);
            }
            if(op.kind()==Kind::kMemoryReadPort)sources.push_back(state(op));
            if(op.kind()==Kind::kSystemFunction)sources.push_back(fallback);
            memo[id.index]=merge(sources);
            visiting[id.index]=0;stack.pop_back();++visits;
        }
        return memo[requested.index];
    }
};

// Bit-exact 8-bit OR-homomorphic provenance propagator for static six-axis
// initial.hgr & postcut_model.bin node weight construction.
// Bit layout per op:
//   bit 0 (0x01): nonEmpty (root set S is non-empty)
//   bit 1 (0x02): effMask & 1 (phase 0)
//   bit 2 (0x04): effMask & 2 (phase 1)
//   bit 3 (0x08): effMask & unknown
//   bit 4 (0x10): effUnguardedPrimary & 1
//   bit 5 (0x20): effUnguardedPrimary & 2
//   bit 6 (0x40): effUnguardedSecondary & 1
//   bit 7 (0x80): effUnguardedSecondary & 2
class FastBitExactProvenance {
    using Graph = wolvrix::lib::grh::Graph;
    using OpId = wolvrix::lib::grh::OperationId;
    using ValueId = wolvrix::lib::grh::ValueId;
    using Kind = wolvrix::lib::grh::OperationKind;

    static constexpr uint8_t kUnvisited = 0xFE;
    static constexpr uint8_t kUnownedState = 0xFC;

    const Graph &graph;
    const wolvrix::lib::emit::GrhSimActivityReport &activity;
    ValueId clock;
    const trigger_context::Analysis &causes;
    bool computeSecondary = false;

    std::vector<fine_guard::Cause> primaryCauses;
    std::vector<fine_guard::Cause> secondaryCauses;
    std::unordered_map<std::string_view, uint8_t> stateBits;
    std::array<uint8_t, 8> anonBits{};
    uint8_t fallbackBits = 0;
    uint8_t clockInputBits = 0;

    std::vector<uint8_t> memo;
    std::vector<uint8_t> visiting;

    static uint32_t maskBucket(uint64_t m) noexcept {
        return ((m & 1ULL) ? 1u : 0u) | ((m & 2ULL) ? 2u : 0u) | ((m & unknown) ? 4u : 0u);
    }

    static uint64_t bucketMask(uint32_t b) noexcept {
        return ((b & 1u) ? 1ULL : 0ULL) | ((b & 2u) ? 2ULL : 0ULL) | ((b & 4u) ? unknown : 0ULL);
    }

    static uint64_t classifyUnguarded(const Root &root,
                                      const std::vector<uint32_t> &causeIds,
                                      const std::vector<fine_guard::Cause> &table) noexcept {
        uint64_t eligible = 0, conditional = 0;
        for (uint32_t cid : causeIds) {
            const auto &cause = table[cid];
            const uint64_t mask = cause.clockWrite & root.mask & 3ULL;
            if (cause.direct && cause.enable == 2 && cause.mask == 2 && (root.kind != 1 || cause.hold == 0))
                eligible |= mask;
            else
                conditional |= mask;
        }
        uint64_t unguarded = eligible & ~conditional;
        if (causeIds.empty() && root.kind == 0 && root.owner == noOwner) unguarded = root.mask & 3ULL;
        return unguarded;
    }

    uint8_t packRoot(const Root &root, const std::vector<uint32_t> &causeIds) const noexcept {
        if (!root.mask) return 0;
        uint64_t effM = root.mask;
        uint64_t ugP = classifyUnguarded(root, causeIds, primaryCauses);
        uint64_t ugS = computeSecondary ? classifyUnguarded(root, causeIds, secondaryCauses) : 0ULL;
        if (root.kind == 1 && root.owner != noOwner) {
            effM |= nextHalf(effM);
            ugP |= nextHalf(ugP);
            ugS |= nextHalf(ugS);
        }
        uint8_t bits = 0x01u;
        if (effM & 1ULL) bits |= 0x02u;
        if (effM & 2ULL) bits |= 0x04u;
        if (effM & unknown) bits |= 0x08u;
        if (ugP & 1ULL) bits |= 0x10u;
        if (ugP & 2ULL) bits |= 0x20u;
        if (ugS & 1ULL) bits |= 0x40u;
        if (ugS & 2ULL) bits |= 0x80u;
        return bits;
    }

    uint8_t stateBitsForOp(OpId id, Kind kind) {
        const char *key = kind == Kind::kMemoryReadPort ? "memSymbol"
                        : kind == Kind::kLatchReadPort ? "latchSymbol" : "regSymbol";
        const auto *attrVal = graph.opAttr(id, key);
        if (!attrVal || !std::holds_alternative<std::string>(*attrVal)) return 0;
        const auto it = stateBits.find(std::get<std::string>(*attrVal));
        if (it == stateBits.end()) return 0;
        if (it->second == kUnownedState) {
            ++unownedStateReferences;
            return fallbackBits;
        }
        return it->second;
    }

    std::optional<uint8_t> fixed(OpId id) {
        const auto kind = graph.opKind(id);
        if (kind == Kind::kConstant || kind == Kind::kRegister || kind == Kind::kLatch ||
            kind == Kind::kMemory || kind == Kind::kDpicImport)
            return uint8_t{0};
        if (kind == Kind::kRegisterReadPort || kind == Kind::kLatchReadPort)
            return stateBitsForOp(id, kind);
        if (kind == Kind::kRegisterWritePort || kind == Kind::kLatchWritePort ||
            kind == Kind::kMemoryWritePort || kind == Kind::kMemoryFillPort ||
            kind == Kind::kDpicCall || kind == Kind::kSystemTask) {
            const uint64_t m = activity.operationMasks.at(id.index);
            return m ? anonBits[maskBucket(m)] : uint8_t{0};
        }
        return std::nullopt;
    }

public:
    uint64_t cycleEdges = 0, unownedStateReferences = 0;

    FastBitExactProvenance(const Graph &g,
                           const wolvrix::lib::emit::GrhSimExecutionPlan &plan,
                           const wolvrix::lib::emit::GrhSimActivityReport &a,
                           const std::map<std::string, uint32_t> &owners,
                           ValueId c,
                           const trigger_context::Analysis &t,
                           const std::vector<int> &primaryHolds,
                           const std::vector<int> *secondaryHolds)
        : graph(g), activity(a), clock(c), causes(t), computeSecondary(secondaryHolds != nullptr) {
        std::size_t maxOp = 1;
        for (auto op : g.operations()) maxOp = std::max(maxOp, std::size_t(op.index) + 1);
        memo.assign(maxOp, kUnvisited);
        visiting.assign(maxOp, 0);

        std::vector<const wolvrix::lib::emit::GrhSimExecutionPlan::Write *> writeByOp(maxOp, nullptr);
        std::vector<int> holdPrimaryByOp(maxOp, 0);
        std::vector<int> holdSecondaryByOp;
        if (computeSecondary) holdSecondaryByOp.assign(maxOp, 0);
        for (std::size_t i = 0; i < plan.writes.size(); ++i) {
            const uint32_t opIdx = plan.writes[i].operation.index;
            if (opIdx < maxOp) {
                writeByOp[opIdx] = &plan.writes[i];
                holdPrimaryByOp[opIdx] = primaryHolds[i];
                if (computeSecondary) holdSecondaryByOp[opIdx] = (*secondaryHolds)[i];
            }
        }

        primaryCauses.resize(t.causes.size());
        if (computeSecondary) secondaryCauses.resize(t.causes.size());
        for (std::size_t cid = 0; cid < t.causes.size(); ++cid) {
            const auto &src = t.causes[cid];
            const auto *w = src.operation < maxOp ? writeByOp[src.operation] : nullptr;
            const uint64_t cw = t.clock.writeMasks.at(src.operation);
            const int en = w ? int(w->enableProof) : -1;
            const int mk = w ? int(w->maskNonzeroProof) : -1;
            primaryCauses[cid] = {cw, src.direct, en, mk, src.operation < maxOp ? holdPrimaryByOp[src.operation] : 0};
            if (computeSecondary) {
                secondaryCauses[cid] = {cw, src.direct, en, mk,
                                        src.operation < maxOp ? holdSecondaryByOp[src.operation] : 0};
            }
        }

        // Precompute packed bits for every state in activity.stateMasks.
        stateBits.reserve(a.stateMasks.size());
        static const std::vector<uint32_t> emptyCauses;
        for (const auto &[symbol, mask] : a.stateMasks) {
            if (!mask) continue;
            const auto oIt = owners.find(symbol);
            if (oIt == owners.end() || oIt->second == noOwner) {
                stateBits.emplace(std::string_view(symbol), kUnownedState);
                continue;
            }
            const auto cIt = t.stateCauses.find(symbol);
            const auto &cIds = cIt != t.stateCauses.end() ? cIt->second : emptyCauses;
            stateBits.emplace(std::string_view(symbol), packRoot(Root{oIt->second, mask, 1}, cIds));
        }

        // Pass 1: discover all ops reachable from compute sites so that any
        // anonymous kind=0 roots (side-effect / write-port ops) accumulate
        // their exact union of operationCauses before Pass 2 classifies them.
        std::vector<uint8_t> seen1(maxOp, 0);
        std::array<std::vector<uint32_t>, 8> anonCauses;
        std::vector<OpId> work;
        work.reserve(1024);
        for (const auto &compute : plan.computeLowering) {
            for (const auto &site : compute.sites) {
                if (site.features.empty() || site.operations.empty()) continue;
                for (OpId op : site.operations) {
                    if (!seen1[op.index]) {
                        seen1[op.index] = 1;
                        work.push_back(op);
                    }
                }
            }
        }
        while (!work.empty()) {
            const OpId id = work.back();
            work.pop_back();
            const auto kind = graph.opKind(id);
            if (kind == Kind::kConstant || kind == Kind::kRegister || kind == Kind::kLatch ||
                kind == Kind::kMemory || kind == Kind::kDpicImport ||
                kind == Kind::kRegisterReadPort || kind == Kind::kLatchReadPort) {
                continue;
            }
            if (kind == Kind::kRegisterWritePort || kind == Kind::kLatchWritePort ||
                kind == Kind::kMemoryWritePort || kind == Kind::kMemoryFillPort ||
                kind == Kind::kDpicCall || kind == Kind::kSystemTask) {
                const uint64_t m = activity.operationMasks.at(id.index);
                if (m) {
                    const auto cIt = causes.operationCauses.find(id.index);
                    if (cIt != causes.operationCauses.end()) {
                        auto &dst = anonCauses[maskBucket(m)];
                        dst.insert(dst.end(), cIt->second.begin(), cIt->second.end());
                    }
                }
                continue;
            }
            for (ValueId operand : graph.opOperands(id)) {
                if (graph.valueIsInput(operand)) continue;
                const OpId dep = graph.valueDef(operand);
                if (dep.valid() && !seen1[dep.index]) {
                    seen1[dep.index] = 1;
                    work.push_back(dep);
                }
            }
        }

        anonBits[0] = 0;
        for (uint32_t b = 1; b < 8; ++b) {
            anonBits[b] = packRoot(Root{noOwner, bucketMask(b), 0}, anonCauses[b]);
        }
        fallbackBits = anonBits[maskBucket(unknown)];
        clockInputBits = anonBits[maskBucket(3ULL)];
    }

    uint8_t operation(OpId requested) {
        if (memo[requested.index] != kUnvisited) return memo[requested.index];
        std::vector<std::pair<OpId, std::size_t>> stack{{requested, 0}};
        while (!stack.empty()) {
            auto &[id, next] = stack.back();
            if (memo[id.index] != kUnvisited) {
                visiting[id.index] = 0;
                stack.pop_back();
                continue;
            }
            if (auto terminal = fixed(id)) {
                memo[id.index] = *terminal;
                visiting[id.index] = 0;
                stack.pop_back();
                continue;
            }
            visiting[id.index] = 1;
            const auto operands = graph.opOperands(id);
            bool pushed = false;
            while (next < operands.size()) {
                const ValueId operand = operands[next++];
                if (graph.valueIsInput(operand)) continue;
                const OpId dep = graph.valueDef(operand);
                if (!dep.valid() || memo[dep.index] != kUnvisited) continue;
                if (visiting[dep.index]) {
                    ++cycleEdges;
                    continue;
                }
                stack.push_back({dep, 0});
                pushed = true;
                break;
            }
            if (pushed) continue;
            uint8_t acc = 0;
            for (ValueId operand : operands) {
                if (graph.valueIsInput(operand)) {
                    acc |= (operand == clock) ? clockInputBits : fallbackBits;
                } else {
                    const OpId dep = graph.valueDef(operand);
                    if (!dep.valid()) {
                        acc |= fallbackBits;
                    } else {
                        const uint8_t s = memo[dep.index];
                        acc |= (s == kUnvisited) ? fallbackBits : s;
                    }
                }
            }
            const auto kind = graph.opKind(id);
            if (kind == Kind::kMemoryReadPort) acc |= stateBitsForOp(id, kind);
            if (kind == Kind::kSystemFunction) acc |= fallbackBits;
            memo[id.index] = acc;
            visiting[id.index] = 0;
            stack.pop_back();
        }
        return memo[requested.index];
    }
};
} // namespace arrival_context
