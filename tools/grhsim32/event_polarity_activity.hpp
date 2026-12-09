#pragma once
#include "dialect/grh/ops.hpp"
#include "emit/grhsim_activity_model.hpp"
#include <functional>
#include <optional>
#include <unordered_map>
#include <unordered_set>
#include <stdexcept>
namespace event_polarity {
namespace grhOp = wolvrix::lib::dialect::grh::op;
using namespace wolvrix::lib::core;
using namespace wolvrix::lib::emit;
struct Level { uint64_t zero=0,one=0; bool operator==(const Level &) const=default; };
using Known=std::unordered_map<ValueId,Level,ValueIdHash>;
// Current levels are caller-supplied facts for symbolic scenarios. Event may
// masks alone do not imply these levels; the caller must provide the contract.
class Prover {
    const Graph &graph;const Known &known;
    std::vector<Level> memo;
    std::vector<uint8_t> memoValid;
    std::vector<uint8_t> active;
public:
    Prover(const Graph &g,const Known &k):graph(g),known(k) {
        std::size_t maxVal=1;
        for(auto v:graph.values()) if(v.valid()&&std::size_t(v.index)+1>maxVal) maxVal=std::size_t(v.index)+1;
        memo.resize(maxVal); memoValid.assign(maxVal,0); active.assign(maxVal,0);
        for(auto [v,l]:known) {
            if(graph.valueWidth(v)!=1||(l.zero&l.one))
                throw std::invalid_argument("invalid current-level scenario fact");
            if(v.valid()&&v.index<maxVal) { memo[v.index]=l; memoValid[v.index]=1; }
        }
    }
    Level get(ValueId v,unsigned depth=0) {
        if(!v.valid())return {};
        if(v.index<memoValid.size()&&memoValid[v.index])return memo[v.index];
        if(graph.valueWidth(v)!=1||depth>256||(v.index<active.size()&&active[v.index]))return {};
        if(graph.valueIsInput(v))return {};
        const auto id=graph.valueDef(v);if(!id.valid())return {};
        const auto kind=graph.opKind(id);const auto args=graph.opOperands(id);
        Level r{};
        if(v.index<active.size())active[v.index]=1;
        auto operand=[&](std::size_t i){return get(args[i],depth+1);};
        if(args.size()==1&&(kind==grhOp::assign||kind==grhOp::bitNot||kind==grhOp::logicNot)) {
            r=operand(0);if(kind!=grhOp::assign)std::swap(r.zero,r.one);
        } else if(args.size()==2&&(kind==grhOp::bitAnd||kind==grhOp::logicAnd||kind==grhOp::bitOr||kind==grhOp::logicOr||kind==grhOp::bitXor)) {
            const auto a=operand(0),b=operand(1);
            if(kind==grhOp::bitAnd||kind==grhOp::logicAnd)r={a.zero|b.zero,a.one&b.one};
            else if(kind==grhOp::bitOr||kind==grhOp::logicOr)r={a.zero&b.zero,a.one|b.one};
            else r={(a.zero&b.zero)|(a.one&b.one),(a.zero&b.one)|(a.one&b.zero)};
        } else if(args.size()==3&&kind==grhOp::mux) {
            const auto s=operand(0),t=operand(1),f=operand(2);
            r={(s.one&t.zero)|(s.zero&f.zero)|(t.zero&f.zero),
               (s.one&t.one)|(s.zero&f.one)|(t.one&f.one)};
        }
        if(v.index<active.size())active[v.index]=0;
        if(v.index<memoValid.size()) { memo[v.index]=r; memoValid[v.index]=1; }
        return r;
    }
};
inline GrhSimActivityReport analyze(const Graph &graph,const GrhSimExecutionPlan &plan,
        const GrhSimActivitySeeds &original,const Known &known,Prover *sharedProver=nullptr) {
    const auto options=GrhSimActivityOptions{};
    auto activity=analyzeGrhSimActivity(graph,plan,original,options);
    if(known.empty())return activity;
    std::optional<Prover> localProver;
    if(!sharedProver) localProver.emplace(graph,known);
    Prover &prover=sharedProver?*sharedProver:*localProver;
    std::unordered_map<ValueId,Level,ValueIdHash> derived;
    for(const auto &event:plan.events)for(auto v:event.values)if(!original.events.contains(v)) {
        if(derived.contains(v))continue;
        const auto proof=prover.get(v);if(proof.zero||proof.one)derived[v]=proof;
    }
    auto seeds=original;
    for(unsigned round=0;round<128;++round) {
        bool changed=false;
        for(auto [v,proof]:derived) {
            const auto mask=grhsimActivityInRange(activity.values.at(v.index),0,1);
            const GrhSimEventActivity next{mask&~proof.zero,mask&~proof.one,mask};
            const auto old=seeds.events.find(v);
            if(old==seeds.events.end()||old->second.posedge!=next.posedge||old->second.negedge!=next.negedge||old->second.anyedge!=next.anyedge) {
                seeds.events[v]=next;changed=true;
            }
        }
        if(!changed)return activity;
        auto next=analyzeGrhSimActivity(graph,plan,seeds,options);
        for(std::size_t i=0;i<activity.eventMasks.size();++i)
            if(next.eventMasks[i]&~activity.eventMasks[i])throw std::runtime_error("event phase refinement grew a may set");
        activity=std::move(next);
    }
    throw std::runtime_error("event phase refinement did not converge");
}
} // namespace event_polarity
