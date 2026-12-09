#include "core/attributes.hpp"
#include "core/grh_binary.hpp"
#include "core/transform.hpp"
#include "dialect/grh/builders.hpp"
#include "dialect/grh/ops.hpp"
#include "emit/grhsim_cpp.hpp"
#include "slang/text/Json.h"
#include "transform/accumulate_sink.hpp"
#include "transform/activity_schedule.hpp"
#include "transform/pass_factory.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <exception>
#include <iostream>
#include <map>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace {

namespace core = wolvrix::lib::core;
namespace grh = wolvrix::lib::dialect::grh;
namespace op = grh::op;
namespace transform = wolvrix::lib::transform;
using Plan = wolvrix::lib::emit::GrhSimExecutionPlan;
using Counters = std::map<std::string_view, uint64_t>;
using Clock = std::chrono::steady_clock;

bool isStateWrite(core::OperationKind kind)
{
    return grh::isRegisterWritePortKind(kind) || kind == op::latchWritePort;
}

bool isBankedWrite(const core::Graph &graph, core::OperationId id)
{
    return core::readAttribute<bool>(graph, id, transform::kAccumulateAttr).value_or(false);
}

bool hasStateShape(const core::Graph &graph, core::OperationId id)
{
    const auto attr = graph.opAttrRange(id).find("shape");
    const auto shape = attr ? attr->value().get<std::vector<int64_t>>() : std::nullopt;
    return shape && !shape->empty();
}

Counters graphInventory(const core::Graph &graph)
{
    Counters counts{
        {"operations", graph.operations().size()}, {"values", graph.values().size()},
        {"scalar_registers", 0}, {"shaped_registers", 0}, {"latches", 0},
        {"whole_register_reads", 0}, {"indexed_register_reads", 0}, {"latch_reads", 0},
        {"whole_register_writes", 0}, {"masked_whole_register_writes", 0},
        {"indexed_register_writes", 0}, {"masked_indexed_register_writes", 0},
        {"register_fills", 0}, {"latch_writes", 0}, {"state_writes", 0}, {"banked_writes", 0},
        {"on_demand_operations", 0}, {"dpi_calls", 0}, {"dpi_imports", 0}, {"system_tasks", 0},
        {"event_sources", 0},
    };
    for (const auto id : graph.operations()) {
        const auto kind = graph.opKind(id);
        switch (kind) {
        case op::registerDecl:
            ++counts[hasStateShape(graph, id) ? "shaped_registers" : "scalar_registers"];
            break;
        case op::latch: ++counts["latches"]; break;
        case op::registerReadPort: ++counts["whole_register_reads"]; break;
        case op::registerReadArrayPort: ++counts["indexed_register_reads"]; break;
        case op::latchReadPort: ++counts["latch_reads"]; break;
        case op::registerWritePort: ++counts["whole_register_writes"]; break;
        case op::registerWriteMaskPort: ++counts["masked_whole_register_writes"]; break;
        case op::registerWriteArrayPort: ++counts["indexed_register_writes"]; break;
        case op::registerWriteArrayMaskPort: ++counts["masked_indexed_register_writes"]; break;
        case op::registerFillPort: ++counts["register_fills"]; break;
        case op::latchWritePort: ++counts["latch_writes"]; break;
        case op::dpicCall: ++counts["dpi_calls"]; break;
        case op::dpicImport: ++counts["dpi_imports"]; break;
        case op::systemTask: ++counts["system_tasks"]; break;
        default: break;
        }
        if (isStateWrite(kind)) {
            ++counts["state_writes"];
            counts["banked_writes"] += isBankedWrite(graph, id);
        } else if (core::readAttribute<bool>(graph, id, transform::kAccumulateDemandAttr).value_or(false)) {
            ++counts["on_demand_operations"];
        }
        if (grh::isRegisterWritePortKind(kind) || kind == op::dpicCall || kind == op::systemTask) {
            const auto attr = graph.opAttrRange(id).find("eventEdge");
            const auto edges = attr ? attr->value().get<std::vector<std::string>>() : std::nullopt;
            counts["event_sources"] += edges && !edges->empty();
        }
    }
    return counts;
}

void checkPlan(bool condition, std::string_view description)
{
    if (!condition) {
        throw std::runtime_error("execution plan validation failed: " + std::string(description));
    }
}

Counters validatePlan(const core::Graph &graph, const Plan &plan, const core::SessionStore &session,
                      std::string_view prefix, const Counters &inventory)
{
    const std::string base = std::string(prefix) + ".activity_schedule.";
    const auto &scheduled = core::requireSessionValue<transform::ActivityScheduleSupernodeToOps>(
        &session, base + "supernode_to_ops");
    const auto &kinds = core::requireSessionValue<transform::ActivityScheduleSupernodeKinds>(
        &session, base + "supernode_kind");
    checkPlan(plan.graph == graph.id() && plan.graphName == graph.symbol(), "graph identity mismatch");
    checkPlan(plan.groups.size() == scheduled.size() && kinds.size() == scheduled.size() &&
                  plan.activeFlagBits > 0,
              "schedule and plan group counts differ");

    Counters counts{
        {"compute_groups", 0}, {"commit_groups", 0}, {"compute_groups_in_batches", 0},
        {"commit_groups_in_batches", 0}, {"grouped_dpi_calls", 0}, {"grouped_system_tasks", 0},
        {"grouped_whole_register_reads", 0}, {"grouped_indexed_register_reads", 0}, {"grouped_latch_reads", 0},
        {"state_entries", plan.states.size()}, {"states_with_activation", 0}, {"row_selective_states", 0},
        {"ordinary_writes", plan.writes.size()}, {"events", plan.events.size()}, {"event_operands", 0},
        {"array_writes", 0}, {"masked_writes", 0},
        {"broadcast_writes", 0}, {"ordered_write_states", plan.orderedWritesByState.size()},
        {"ordered_writes", 0},
        {"inputs", plan.inputs.size()}, {"boundary_values", plan.boundaries.size()},
        {"commit_write_runs", plan.commitWriteRuns.size()},
        {"unmodeled_commit_writes", plan.unmodeledCommitWrites.size()},
        {"batches", plan.batches.size()}, {"active_flag_bits", plan.activeFlagBits},
    };
    std::vector<const Plan::Group *> groups(scheduled.size());
    std::vector<const Plan::Group *> activeGroups(scheduled.size());
    std::unordered_set<core::OperationId, core::OperationIdHash> groupedEffects;
    for (const auto &group : plan.groups) {
        checkPlan(group.supernode < groups.size() && groups[group.supernode] == nullptr,
                  "invalid or duplicate supernode");
        checkPlan(group.activeId < activeGroups.size() && activeGroups[group.activeId] == nullptr,
                  "invalid or duplicate active ID");
        const bool commit = group.phase == Plan::Phase::Commit;
        checkPlan(group.operations == scheduled[group.supernode] &&
                      commit == (kinds[group.supernode] == transform::ActivityScheduleSupernodeKind::Commit),
                  "operation membership or phase differs from the schedule");
        groups[group.supernode] = &group;
        activeGroups[group.activeId] = &group;
        ++counts[commit ? "commit_groups" : "compute_groups"];
        for (const auto id : group.operations) {
            const auto kind = graph.opKind(id);
            switch (kind) {
            case op::dpicCall:
            case op::systemTask:
                checkPlan(groupedEffects.insert(id).second, "an effect occurs in multiple groups");
                ++counts[kind == op::dpicCall ? "grouped_dpi_calls" : "grouped_system_tasks"];
                break;
            case op::registerReadPort: ++counts["grouped_whole_register_reads"]; break;
            case op::registerReadArrayPort: ++counts["grouped_indexed_register_reads"]; break;
            case op::latchReadPort: ++counts["grouped_latch_reads"]; break;
            default: break;
            }
        }
    }

    std::vector<bool> batched(scheduled.size(), false);
    for (const auto &batch : plan.batches) {
        for (const auto &word : batch.words) {
            for (const auto id : word.groups) {
                checkPlan(id < groups.size() && !batched[id], "invalid or repeated group in dispatch batches");
                checkPlan(groups[id]->activeId / plan.activeFlagBits == word.activeWord &&
                              groups[id]->phase == batch.phase,
                          "batch active word or phase disagrees with its group");
                batched[id] = true;
                ++counts[batch.phase == Plan::Phase::Commit ? "commit_groups_in_batches" : "compute_groups_in_batches"];
            }
        }
    }

    // Banked writers are emitted separately as a bank update. Every other
    // state write must retain a single plan row after schedule and lowering.
    checkPlan(plan.writes.size() == inventory.at("state_writes") - inventory.at("banked_writes"),
              "ordinary write count does not account for banked bypasses");
    std::unordered_map<core::OperationId, const Plan::Write *, core::OperationIdHash> writes;
    writes.reserve(plan.writes.size());
    std::unordered_map<std::string_view, std::size_t> writersPerState;
    std::size_t multiwriterStates = 0;
    for (const auto &write : plan.writes) {
        const auto kind = graph.opKind(write.operation);
        checkPlan(isStateWrite(kind) && !isBankedWrite(graph, write.operation) &&
                      writes.emplace(write.operation, &write).second,
                  "unexpected or repeated writer in the plan");
        const auto operands = graph.opOperands(write.operation);
        const auto eventStart = grh::firstEventOperandIndex(graph, write.operation);
        const bool masked = kind == op::registerWriteMaskPort || kind == op::registerWriteArrayMaskPort ||
                            kind == op::latchWritePort;
        const auto target = core::readAttribute<std::string>(
            graph, write.operation, kind == op::latchWritePort ? "latchSymbol" : "regSymbol");
        const auto order = core::readAttribute<int64_t>(graph, write.operation, "writerOrder");
        checkPlan(eventStart && target && *target == write.state && write.enable == operands.front(),
                  "writer target or enable differs from GRH");
        const auto dataIndex = *eventStart - (masked ? 2 : 1);
        const auto data = operands[dataIndex];
        const auto indices = operands.subspan(1, dataIndex - 1);
        const auto declaration = graph.findOperation(write.state);
        checkPlan(static_cast<bool>(declaration), "writer state is missing from GRH");
        const auto type = grh::stateLogicalType(graph, declaration);
        const bool fill = kind == op::registerFillPort;
        const auto dataWidth = graph.valueWidth(data);
        const auto selectedRows = static_cast<std::size_t>((fill ? type.width : dataWidth) / type.leafWidth());
        checkPlan(write.memory == !type.shape.empty() && write.broadcast == fill && write.rowCount == selectedRows,
                  "writer row selection or storage category differs from GRH state shape");
        checkPlan(write.data == data && write.dataWidth == static_cast<uint32_t>(dataWidth) &&
                      std::ranges::equal(write.indices, indices) && order && write.writerOrder == *order &&
                      write.mask == (masked ? operands[*eventStart - 1] : core::ValueId{}),
                  "writer data, mask, indices or order differs from GRH");
        multiwriterStates += ++writersPerState[write.state] == 2;
        counts["array_writes"] += write.memory;
        counts["masked_writes"] += masked;
        counts["broadcast_writes"] += fill;
    }
    checkPlan(plan.orderedWritesByState.size() <= multiwriterStates, "ordered write state count exceeds GRH");
    std::unordered_set<std::string_view> orderedStates;
    for (const auto &group : plan.orderedWritesByState) {
        checkPlan(group.size() > 1 && writes.contains(group.front()), "invalid ordered write group");
        const auto &state = writes.at(group.front())->state;
        checkPlan(orderedStates.insert(state).second && group.size() == writersPerState.at(state),
                  "ordered write group repeats a state or misses writers");
        int64_t priorOrder = -1;
        for (const auto id : group) {
            const auto writer = writes.find(id);
            checkPlan(writer != writes.end() && writer->second->state == state &&
                          writer->second->writerOrder > priorOrder,
                      "ordered write group contains an unexpected state or writer order");
            priorOrder = writer->second->writerOrder;
        }
        counts["ordered_writes"] += group.size();
    }
    for (const auto &write : plan.writes) {
        if (writersPerState.at(write.state) < 2 || orderedStates.contains(write.state)) {
            continue;
        }
        const auto type = grh::stateLogicalType(graph, graph.findOperation(write.state));
        const bool staticLeaf = write.memory && !write.broadcast && write.rowCount == 1 &&
            write.indices.size() == type.shape.size() && std::ranges::all_of(write.indices, [&](auto index) {
                const auto def = graph.valueDef(index);
                return def.valid() && graph.opKind(def) == op::constant;
            });
        checkPlan(staticLeaf, "multi-writer state requires an ordered group unless all writes select static leaf rows");
    }
    counts["static_row_write_states"] = multiwriterStates - orderedStates.size();

    checkPlan(plan.states.size() == inventory.at("scalar_registers") +
                  inventory.at("shaped_registers") + inventory.at("latches"),
              "state declaration count differs from the plan");
    std::unordered_set<std::string_view> stateSymbols;
    stateSymbols.reserve(plan.states.size());
    for (const auto &state : plan.states) {
        const auto declaration = graph.findOperation(state.symbol);
        checkPlan(declaration && stateSymbols.insert(state.symbol).second, "missing or duplicate state declaration");
        const auto kind = graph.opKind(declaration);
        checkPlan(kind == op::registerDecl || kind == op::latch, "state entry refers to a non-state operation");
        checkPlan(!state.rowSelective || hasStateShape(graph, declaration),
                  "row-selective activation refers to scalar state");
        for (const auto target : state.targets) {
            checkPlan(target < activeGroups.size() && activeGroups[target]->phase == Plan::Phase::Compute,
                      "state activation target is not a compute active ID");
        }
        counts["states_with_activation"] += !state.targets.empty();
        counts["row_selective_states"] += state.rowSelective;
    }
    checkPlan(plan.events.size() == inventory.at("event_sources"), "event source count differs from GRH");
    std::unordered_set<core::OperationId, core::OperationIdHash> eventSources;
    eventSources.reserve(plan.events.size());
    for (const auto &event : plan.events) {
        checkPlan(event.operation.graph == graph.id() && !event.values.empty() &&
                      event.values.size() == event.edges.size() && eventSources.insert(event.operation).second,
                  "invalid or duplicate event source");
        const auto kind = graph.opKind(event.operation);
        checkPlan(grh::isRegisterWritePortKind(kind) || kind == op::dpicCall || kind == op::systemTask,
                  "unexpected event source kind");
        const auto operands = graph.opOperands(event.operation);
        const auto edges = core::readAttribute<std::vector<std::string>>(graph, event.operation, "eventEdge");
        checkPlan(edges && *edges == event.edges && operands.size() >= event.values.size() &&
                      std::ranges::equal(operands.last(event.values.size()), event.values),
                  "event operands or edges differ from GRH");
        counts["event_operands"] += event.values.size();
    }
    return counts;
}

template <typename CounterMap>
void writeCounters(slang::JsonWriter &out, std::string_view name, const CounterMap &counters)
{
    out.writeProperty(name);
    out.startObject();
    for (const auto &[key, count] : counters) {
        out.writeProperty(key);
        out.writeValue(count);
    }
    out.endObject();
}

void reportPlan(const core::Design &design, const core::Graph &graph, std::string_view checkpoint,
                const std::string &top, core::SessionStore &session, const Counters &before,
                std::string_view scheduleStats)
{
    core::EmitOptions options;
    options.topOverrides = {top};
    options.session = &session;
    options.sessionPathPrefix = top;
    options.attributes = {{"perf", "off"}, {"waveform", "off"}};
    core::EmitDiagnostics diagnostics;
    wolvrix::lib::emit::EmitGrhSimCpp emitter(&diagnostics);
    Plan plan;
    const auto start = Clock::now();
    const auto result = emitter.analyzeExecutionPlan(design, options, plan);
    const auto milliseconds = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start).count();
    for (const auto &diagnostic : diagnostics.messages()) {
        std::cerr << "[execution-plan] " << diagnostic.message;
        if (!diagnostic.context.empty()) {
            std::cerr << " (" << diagnostic.context << ')';
        }
        std::cerr << '\n';
    }
    checkPlan(result.success && !diagnostics.hasError() && result.artifacts.empty(),
              "the emitter did not return a read-only plan");

    const auto after = graphInventory(graph);
    const auto counts = validatePlan(graph, plan, session, top, after);
    slang::JsonWriter out;
    out.startObject();
    out.writeProperty("checkpoint");
    out.writeValue(checkpoint);
    out.writeProperty("graph");
    out.writeValue(std::string_view(plan.graphName));
    out.writeProperty("analysis_ms");
    out.writeValue(static_cast<int64_t>(milliseconds));
    writeCounters(out, "checkpoint_inventory", before);
    writeCounters(out, "scheduled_inventory", after);
    writeCounters(out, "plan_inventory", counts);
    writeCounters(out, "storage", plan.storageFeatures);
    out.endObject();
    std::cout << "{\"schedule\":" << scheduleStats << ",\"execution_plan\":" << out.view() << "}\n";
}

} // namespace

int main(int argc, char **argv)
{
    const bool analyze = argc == 4 && std::string_view(argv[3]) == "--execution-plan";
    if (argc != 3 && !analyze) {
        std::cerr << "usage: grhsim32_schedule checkpoint.grhb top [--execution-plan]\n";
        return 1;
    }
    try {
        auto design = wolvrix::lib::store::loadDesignBinaryFile(argv[1]);
        const std::string top = argv[2];
        const auto *graph = design.findGraph(top);
        if (!graph) {
            throw std::runtime_error("graph not found: " + top);
        }
        const auto before = analyze ? graphInventory(*graph) : Counters{};

        core::SessionStore session;
        core::PassManager manager;
        manager.options().session = &session;
        manager.options().emitTiming = true;
        manager.options().keepDeclaredSymbols = false;
        manager.options().logLevel = core::LogLevel::Info;
        manager.options().logSink = [](core::LogLevel, std::string_view tag, std::string_view message) {
            std::cerr << '[' << tag << "] " << message << '\n';
        };

        if (!graph->semanticTree()) {
            transform::AccumulateSinkOptions sink;
            sink.mode = transform::AccumulateSinkOptions::Mode::Bank;
            sink.path = top;
            manager.addPass(std::make_unique<transform::AccumulateSinkPass>(sink));
        }

        transform::ActivityScheduleOptions schedule;
        schedule.path = top;
        schedule.maxOpInCommitSupernode = 8192;
        schedule.localSharedComputeMaxFanout = 2;
        schedule.localSharedComputeMaxWidth = 64;
        manager.addPass(std::make_unique<transform::ActivitySchedulePass>(schedule));

        std::string error;
        auto verify = transform::makePass("grh.verify", {}, error);
        if (!verify) {
            throw std::runtime_error(error);
        }
        manager.addPass(std::move(verify));

        core::PassDiagnostics diagnostics;
        const auto result = manager.run(design, diagnostics);
        for (const auto &diagnostic : diagnostics.messages()) {
            std::cerr << '[' << diagnostic.passName << "] " << diagnostic.message << '\n';
        }
        if (!result.success) {
            throw std::runtime_error("schedule verification failed");
        }
        const auto &json = core::requireSessionValue<std::string>(&session, top + ".activity_schedule.summary_stats");
        if (analyze) {
            reportPlan(design, *graph, argv[1], top, session, before, json);
        } else {
            std::cout << json << '\n';
        }
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
