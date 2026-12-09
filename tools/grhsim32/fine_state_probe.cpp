// Pre-assignment actual-lowering template; no emitted or compiled code input.
#include "repcut_grhsim_assignment_extract.hpp"
#include "core/grh_binary.hpp"
#include "transform/verify.hpp"
#include "emit/grhsim_activity_model.hpp"
#include "emit/grhsim_cpp.hpp"
#include "transform/accumulate_sink.hpp"
#include "transform/activity_schedule.hpp"
#include "transform/pass_factory.hpp"
#include "arrival_context_cost.hpp"
#include "fine_state_provenance.hpp"
#include "repcut_grhsim_context_consumers.hpp"
#include "initial_graph.hpp"
#include "communication_export.hpp"
#include "static_sparsity_prior.hpp"
#include "postcut_export.hpp"
#include <charconv>
#include <chrono>
#include <numeric>
#include <tuple>

using namespace wolvrix::lib::core;
using namespace wolvrix::lib::emit;

int main(int argc, char **argv) {
    try {
        if (argc < 4) {
            throw std::runtime_error(
                "usage: grhsim32_initial_graph checkpoint.grhb output clock_port [--state-edge-scale N] "
                "[--allow-known-compute-upper-bounds] [--pre-bank-accumulate] "
                "[--bit-hold-fix] [--full-primitive-work] [--static-sparsity-prior] "
                "[--ablation-suite DIR] [--partitions N] [--epsilon NUM/DEN] "
                "[--export-postcut-model PATH] [--export-postcut-op-table PATH]");
        }
        bool allowKnownComputeUpperBounds = false;
        bool preBankAccumulate = false;
        bool bitHoldFix = false;
        bool fullPrimitiveWork = false;
        bool staticSparsityPrior = false;
        bool exportPostcutOnly = false;
        bool exportOpTableOnly = false;
        std::optional<uint32_t> stateEdgeScale;
        uint32_t isolatePartitions = 32;
        uint64_t epsilonNum = 5;
        uint64_t epsilonDen = 100;
        std::filesystem::path ablationSuiteDir;
        std::filesystem::path exportPostcutModelPath;
        std::filesystem::path exportPostcutOpTablePath;
        std::filesystem::path existingHgrPath;
        const auto parseUnsigned = [](std::string_view text) {
            uint64_t value = 0;
            const auto parsed = std::from_chars(text.data(), text.data() + text.size(), value);
            if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size())
                throw std::runtime_error("invalid unsigned integer: " + std::string(text));
            return value;
        };
        for (int i = 4; i < argc; ++i) {
            const std::string_view arg(argv[i]);
            if (arg == "--allow-known-compute-upper-bounds") allowKnownComputeUpperBounds = true;
            else if (arg == "--pre-bank-accumulate") preBankAccumulate = true;
            else if (arg == "--bit-hold-fix") bitHoldFix = true;
            else if (arg == "--full-primitive-work") fullPrimitiveWork = true;
            else if (arg == "--static-sparsity-prior") staticSparsityPrior = true;
            else if (arg == "--export-postcut-model" && i + 1 < argc && exportPostcutModelPath.empty()) {
                exportPostcutModelPath = argv[++i];
            }
            else if (arg == "--export-postcut-op-table" && i + 1 < argc && exportPostcutOpTablePath.empty()) {
                exportPostcutOpTablePath = argv[++i];
            }
            else if (arg == "--export-op-table-only" && i + 1 < argc && exportPostcutOpTablePath.empty()) {
                exportPostcutOpTablePath = argv[++i];
                exportOpTableOnly = true;
            }
            else if (arg == "--export-postcut-only" && i + 1 < argc && exportPostcutModelPath.empty()) {
                exportPostcutModelPath = argv[++i];
                exportPostcutOnly = true;
            }
            else if (arg == "--hgr-path" && i + 1 < argc && existingHgrPath.empty()) {
                existingHgrPath = argv[++i];
            }
            else if (arg == "--ablation-suite" && i + 1 < argc && ablationSuiteDir.empty()) {
                ablationSuiteDir = argv[++i];
            } else if (arg == "--partitions" && i + 1 < argc) {
                const auto partitions = parseUnsigned(argv[++i]);
                if (partitions < 2 || partitions > UINT32_MAX)
                    throw std::runtime_error("partition count must be in 2..UINT32_MAX");
                isolatePartitions = static_cast<uint32_t>(partitions);
            } else if (arg == "--epsilon" && i + 1 < argc) {
                const std::string_view rational(argv[++i]);
                const auto slash = rational.find('/');
                if (slash == std::string_view::npos) throw std::runtime_error("expected epsilon numerator/denominator");
                epsilonNum = parseUnsigned(rational.substr(0, slash));
                epsilonDen = parseUnsigned(rational.substr(slash + 1));
            } else if (arg == "--epsilon-rational" && i + 2 < argc) {
                epsilonNum = parseUnsigned(argv[++i]);
                epsilonDen = parseUnsigned(argv[++i]);
            } else if (arg == "--state-edge-scale" && i + 1 < argc && !stateEdgeScale) {
                const std::string_view text(argv[++i]);
                uint32_t scale{};
                const auto parsed = std::from_chars(text.data(), text.data() + text.size(), scale);
                if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size())
                    throw std::runtime_error("invalid state-edge scale");
                stateEdgeScale = scale;
            } else throw std::runtime_error("unknown or incomplete initial graph option: " + std::string(arg));
        }
        if (epsilonDen == 0 || epsilonNum > UINT64_MAX - epsilonDen)
            throw std::runtime_error("invalid epsilon ratio");
        const bool runAblationSuite = !ablationSuiteDir.empty();

        const auto totalStart = std::chrono::steady_clock::now();
        const auto logTiming = [](std::string_view stage, std::chrono::steady_clock::time_point start) {
            const auto ms = std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - start).count();
            std::cerr << "[timing] initial_graph " << stage << '=' << static_cast<long long>(ms + 0.5)
                      << "ms\n" << std::flush;
        };

        const auto loadStart = std::chrono::steady_clock::now();
        auto design = wolvrix::lib::store::loadDesignBinaryFile(argv[1]);
        logTiming("load_grhb", loadStart);
        if (design.topGraphs().size() != 1) throw std::runtime_error("one raw graph required");
        auto &graph = *design.findGraph(design.topGraphs()[0]);
        auto clock = graph.inputPortValue(argv[3]);
        if (!clock.valid() || graph.valueWidth(clock) != 1) throw std::runtime_error("invalid scenario clock");
        const auto extractStart = std::chrono::steady_clock::now();
        Extractor extract(graph);
        std::optional<postcut::PreScheduleAtomFacts> preFacts;
        if (!exportPostcutModelPath.empty() || !exportPostcutOpTablePath.empty()) {
            preFacts = postcut::collectPreScheduleAtomFacts(extract);
        }
        const std::filesystem::path out(argv[2]);
        std::filesystem::create_directories(out);
        if (stateEdgeScale || runAblationSuite) writeCommunicationModel(extract, out);
        logTiming("extractor", extractStart);
        std::cout << "INITIAL MODEL atoms=" << extract.model.atomCount << std::endl;
        const auto originStart = std::chrono::steady_clock::now();
        std::vector<uint32_t> nodePiece(extract.a.nodeToOp.size(), UINT32_MAX);
        for (uint32_t p = 0; p < extract.b.pieces.size(); ++p)
            for (auto n : extract.b.pieces[p]) nodePiece[n] = p;
        constexpr std::string_view originAttr = "__grhsim_context_origin";
        for (uint32_t n = 0; n < extract.a.nodeToOp.size(); ++n) {
            if (graph.opAttrRange(extract.a.nodeToOp[n]).find(originAttr))
                throw std::runtime_error("origin attribute collision");
            graph.setAttr(extract.a.nodeToOp[n], originAttr, static_cast<int64_t>(n));
        }
        std::size_t maxValIdx = 1;
        for (const auto &v : extract.model.values) maxValIdx = std::max(maxValIdx, std::size_t(v.key) + 1);
        std::vector<uint32_t> valueOwners(maxValIdx, 0);
        std::vector<uint8_t> hasValueOwner(maxValIdx, 0);
        for (const auto &v : extract.model.values) {
            valueOwners[v.key] = v.writerAtom;
            hasValueOwner[v.key] = 1;
        }
        std::map<std::string, uint32_t> stateOwners;
        for (auto id : graph.operations()) {
            const auto k = graph.opKind(id);
            const char *key = grhDialect::isRegisterReadPortKind(k) ? "regSymbol"
                            : k == grhOp::latchReadPort ? "latchSymbol"
                            : nullptr;
            if (!key) continue;
            const auto state = readAttribute<std::string>(graph, id, key);
            if (!state) throw std::runtime_error("missing state: " + graph.operationDisplayName(id));
            for (auto value : graph.opResults(id)) {
                if (value.index < hasValueOwner.size() && hasValueOwner[value.index]) {
                    const uint32_t ownerAtom = valueOwners[value.index];
                    auto [it, inserted] = stateOwners.emplace(*state, ownerAtom);
                    if (!inserted && it->second != ownerAtom)
                        throw std::runtime_error("state owner disagreement");
                }
            }
        }

        logTiming("origin_and_owners", originStart);

        SessionStore session;
        if (graph.semanticTree()) preBankAccumulate = false;
        if (preBankAccumulate) {
            const auto bankStart = std::chrono::steady_clock::now();
            PassManager bankMgr;
            bankMgr.options().session = &session;
            bankMgr.options().keepDeclaredSymbols = false;
            wolvrix::lib::transform::AccumulateSinkOptions bankOpts;
            bankOpts.mode = wolvrix::lib::transform::AccumulateSinkOptions::Mode::Bank;
            bankOpts.path = graph.symbol();
            bankMgr.addPass(std::make_unique<wolvrix::lib::transform::AccumulateSinkPass>(bankOpts));
            PassDiagnostics bankDiag;
            if (!bankMgr.run(design, bankDiag).success) throw std::runtime_error("accumulate bank failed");
            clock = graph.inputPortValue(argv[3]);
            if (!clock.valid() || graph.valueWidth(clock) != 1)
                throw std::runtime_error("invalid post-bank scenario clock");
            logTiming("accumulate_bank", bankStart);
        }

        std::optional<postcut::ModelData> postcutSnapshot;
        if (!exportPostcutModelPath.empty() || !exportPostcutOpTablePath.empty()) {
            const auto postcutStart = std::chrono::steady_clock::now();
            if (exportPostcutOnly && !exportOpTableOnly) {
                const auto envTrue = [](const char *k) {
                    const char *v = std::getenv(k);
                    return v != nullptr &&
                           (std::string_view(v) == "1" || std::string_view(v) == "true" ||
                            std::string_view(v) == "yes" || std::string_view(v) == "on");
                };
                if (!graph.semanticTree() &&
                    (envTrue("WOLVRIX_FOLD_CLOCK_GATE") || envTrue("WOLVRIX_POSTCUT_MODEL_NP1B"))) {
                    PassManager cgMgr;
                    cgMgr.options().session = &session;
                    cgMgr.options().keepDeclaredSymbols = false;
                    std::string error;
                    auto pass = makePass("clock-gate-fold", {}, error);
                    if (!pass) throw std::runtime_error(error);
                    cgMgr.addPass(std::move(pass));
                    PassDiagnostics cgDiag;
                    if (!cgMgr.run(design, cgDiag).success || cgDiag.hasError())
                        throw std::runtime_error("clock gate fold failed in export-postcut-only");
                    for (const auto &m : cgDiag.messages())
                        std::cout << m.message << std::endl;
                    clock = graph.inputPortValue(argv[3]);
                }
            }
            postcut_pgo::OpTableData opTable;
            postcut_pgo::OpTableData *opTablePtr = exportPostcutOpTablePath.empty() ? nullptr : &opTable;
            postcutSnapshot = postcut::buildUntruncatedPostcutModel(
                extract, graph, clock, nodePiece, originAttr, stateOwners, *preFacts, opTablePtr);
            if (!exportPostcutOpTablePath.empty()) {
                postcut_pgo::writeOpTable(opTable, exportPostcutOpTablePath);
                std::cout << "POSTCUT_OP_TABLE path=" << exportPostcutOpTablePath
                          << " ops=" << opTable.ops.size()
                          << " values=" << opTable.values.size() << std::endl;
            }
            logTiming("postcut_capture", postcutStart);
            if (exportPostcutOnly || exportOpTableOnly) {
                if (!exportPostcutModelPath.empty()) {
                    const auto hgrCandidate = existingHgrPath.empty() ? (out / "initial.hgr") : existingHgrPath;
                    if (std::filesystem::exists(hgrCandidate)) {
                        postcutSnapshot->atomHgrWeights = postcut::readHgrNodeWeights(hgrCandidate, extract.model.atomCount);
                    }
                    postcut::writeBinaryModel(*postcutSnapshot, exportPostcutModelPath);
                    std::cout << "POSTCUT_MODEL_ONLY path=" << exportPostcutModelPath << std::endl;
                }
                logTiming("total", totalStart);
                return 0;
            }
        }

        const auto schedStart = std::chrono::steady_clock::now();
        PassManager manager;
        manager.options().session = &session;
        manager.options().keepDeclaredSymbols = false;
        ActivityScheduleOptions schedule;
        schedule.path = graph.symbol();
        manager.addPass(std::make_unique<ActivitySchedulePass>(schedule));
        PassDiagnostics diagnostics;
        if (!manager.run(design, diagnostics).success) {
            for (const auto &message : diagnostics.messages()) std::cerr << message.message << '\n';
            throw std::runtime_error("checkpoint schedule failed");
        }
        clock = graph.inputPortValue(argv[3]);
        if (!clock.valid() || graph.valueWidth(clock) != 1)
            throw std::runtime_error("invalid post-schedule scenario clock");
        logTiming("activity_schedule", schedStart);
        std::cout << "CONTEXT SCHEDULED pre_bank=" << preBankAccumulate << std::endl;

        // Scheduling copies origin tags onto its clones. Keep ancestry by ID
        // and remove these analysis-only attributes before GRH verification.
        const auto ancestryStart = std::chrono::steady_clock::now();
        std::size_t maxOpIdx = 1;
        for (auto opId : graph.operations()) maxOpIdx = std::max(maxOpIdx, std::size_t(opId.index) + 1);
        std::vector<uint32_t> opOrigin(maxOpIdx, UINT32_MAX);
        std::vector<uint32_t> originOpCount(nodePiece.size(), 0);
        {
            const auto operationIds = graph.operations();
            const std::vector operations(operationIds.begin(), operationIds.end());
            for (auto opId : operations) {
                if (const auto origin = readAttribute<int64_t>(graph, opId, originAttr)) {
                    if (*origin < 0 || static_cast<uint64_t>(*origin) >= nodePiece.size())
                        throw std::runtime_error("invalid raw ancestry");
                    opOrigin[opId.index] = static_cast<uint32_t>(*origin);
                    ++originOpCount[static_cast<std::size_t>(*origin)];
                    graph.eraseAttr(opId, originAttr);
                }
            }
        }
        PassManager verify;
        verify.options().keepDeclaredSymbols = false;
        verify.addPass(std::make_unique<GrhVerifyPass>());
        PassDiagnostics verification;
        if (!verify.run(design, verification).success) {
            for (const auto &message : verification.messages()) std::cerr << message.message << '\n';
            throw std::runtime_error("scheduled checkpoint verification failed");
        }
        logTiming("ancestry_and_verify", ancestryStart);

        const auto planStart = std::chrono::steady_clock::now();
        EmitOptions options;
        options.session = &session;
        options.sessionPathPrefix = graph.symbol();
        options.topOverrides = {graph.symbol()};
        options.attributes = {{"perf", "off"}, {"waveform", "off"}, {"input_dirty_tracking", "0"}};
        EmitDiagnostics emitDiagnostics;
        EmitGrhSimCpp emitter(&emitDiagnostics);
        GrhSimExecutionPlan plan;
        if (!emitter.analyzeExecutionPlan(design, options, plan).success) {
            for (const auto &message : emitDiagnostics.messages()) std::cerr << message.message << '\n';
            throw std::runtime_error("checkpoint execution plan failed");
        }
        logTiming("analyze_execution_plan", planStart);
        std::cout << "CONTEXT PLANNED groups=" << plan.groups.size() << std::endl;

        const auto triggerStart = std::chrono::steady_clock::now();
        GrhSimActivitySeeds seeds;
        seeds.events[clock] = {1, 2, 3};
        seeds.inputs[clock] = {{0, 1, 3}};
        const auto causeAnalysis = trigger_context::analyze(graph, plan, seeds, clock);
        const bool fastDirectPath = !runAblationSuite && !staticSparsityPrior;
        if (!fastDirectPath) {
            trigger_context::writeCauses(causeAnalysis, plan, out);
        }
        logTiming("trigger_context", triggerStart);
        const auto holdStart = std::chrono::steady_clock::now();
        std::vector<int> primaryHolds;
        std::vector<int> secondaryHolds;
        const bool needSecondaryHolds = !exportPostcutModelPath.empty() && !bitHoldFix;
        if (runAblationSuite) {
            state_hold::write(graph, plan, out, false, "writer_holds_legacy.csv");
            state_hold::write(graph, plan, out, true, "writer_holds.csv");
        } else if (fastDirectPath) {
            primaryHolds = state_hold::classifyAll(graph, plan, bitHoldFix);
            if (needSecondaryHolds) {
                secondaryHolds = state_hold::classifyAll(graph, plan, true);
            }
        } else {
            state_hold::write(graph, plan, out, bitHoldFix, "writer_holds.csv");
            if (needSecondaryHolds) {
                state_hold::write(graph, plan, out, true, "writer_holds_bithold.csv");
            }
        }
        logTiming("state_hold", holdStart);
        const auto &activity = causeAnalysis.projected;
        std::cout << "TRIGGER DECOMPOSITION PASS events=" << causeAnalysis.fullEventReferences
                  << " causes=" << causeAnalysis.causes.size() << std::endl;

        const auto attrStart = std::chrono::steady_clock::now();

        uint64_t clones = 0, unowned = 0, crossPieceCompute = 0, emptyZero = 0;
        std::vector<std::vector<uint32_t>> cloneDemands(maxOpIdx);
        std::vector<uint8_t> cloneDemandsReady(maxOpIdx, 0);
        std::vector<uint32_t> bfsSeenStamp(maxOpIdx, 0);
        uint32_t bfsEpoch = 0;
        std::vector<core::OperationId> bfsQueue;
        const auto isClonedOrigin = [&](core::OperationId id, uint32_t rawNode) -> bool {
            if (!preBankAccumulate) return id != extract.a.nodeToOp[rawNode];
            return originOpCount[rawNode] > 1;
        };
        const auto piecesFor = [&](core::OperationId op) -> std::vector<uint32_t> {
            const uint32_t rawNode = opOrigin[op.index];
            const bool hasNode = rawNode != UINT32_MAX;
            if (!preBankAccumulate && !hasNode) throw std::runtime_error("missing raw operation ancestry");
            if (hasNode && !isClonedOrigin(op, rawNode)) return {nodePiece[rawNode]};
            if (!hasNode && graph.opKind(op) == grhOp::constant) return {};
            ++clones;
            if (cloneDemandsReady[op.index]) return cloneDemands[op.index];
            std::vector<uint32_t> pieces;
            bfsQueue.clear();
            bfsQueue.push_back(op);
            if (++bfsEpoch == 0) {
                std::fill(bfsSeenStamp.begin(), bfsSeenStamp.end(), 0);
                bfsEpoch = 1;
            }
            bfsSeenStamp[op.index] = bfsEpoch;
            for (std::size_t q = 0; q < bfsQueue.size() && pieces.size() < 64; ++q) {
                for (auto valId : graph.opResults(bfsQueue[q])) {
                    const auto users = graph.valueUsers(valId);
                    if (!hasNode && users.size() > 64) continue;
                    for (const auto &use : users) {
                        const auto consumer = use.operation;
                        if (bfsSeenStamp[consumer.index] == bfsEpoch) continue;
                        bfsSeenStamp[consumer.index] = bfsEpoch;
                        const uint32_t cRaw = opOrigin[consumer.index];
                        if (cRaw != UINT32_MAX && !isClonedOrigin(consumer, cRaw)) {
                            pieces.push_back(nodePiece[cRaw]);
                        } else if (cloneDemandsReady[consumer.index]) {
                            const auto &cached = cloneDemands[consumer.index];
                            pieces.insert(pieces.end(), cached.begin(), cached.end());
                        } else {
                            bfsQueue.push_back(consumer);
                        }
                        if (pieces.size() >= 64) break;
                    }
                }
            }
            sortUnique(pieces);
            cloneDemands[op.index] = pieces;
            cloneDemandsReady[op.index] = 1;
            return pieces;
        };

        if (fastDirectPath) {
            if (plan.activationOverlays || plan.inputFullpass || plan.posedgeFullpass)
                throw std::invalid_argument("work summary requires ordinary dispatch/activation");

            // Coverage & conservation checks matching attributeGrhSimWork without duplicating 6.97M Site maps.
            std::map<std::string, uint64_t> reasons;
            uint64_t reasonCount = 0;
            uint64_t unmodeledCommitBodies = 0;
            uint64_t unmodeledComputeGroups = 0;
            uint64_t unattributedCount = 0;
            std::vector<const GrhSimExecutionPlan::Group *> groupsBySn;
            for (const auto &group : plan.groups) {
                if (group.supernode >= groupsBySn.size()) groupsBySn.resize(group.supernode + 1, nullptr);
                groupsBySn[group.supernode] = &group;
            }
            std::vector<const GrhSimExecutionPlan::Write *> writeByOp(maxOpIdx, nullptr);
            for (const auto &w : plan.writes) {
                if (w.operation.index < maxOpIdx) writeByOp[w.operation.index] = &w;
            }
            for (const auto &run : plan.commitWriteRuns) {
                if (!run.eventHandledByDispatch && run.eventExpression != "true") {
                    const auto &ops = groupsBySn.at(run.supernode)->operations;
                    if (run.begin >= run.end || run.end > ops.size())
                        throw std::invalid_argument("invalid commit run operation range");
                }
                for (std::size_t i = 0; i < run.enables.size(); ++i) {
                    const auto &guard = run.enables[i];
                    if (guard.blockSize) {
                        if (guard.blockSize > run.enables.size() - i)
                            throw std::invalid_argument("enable block exceeds its commit run");
                        bool anyMember = false;
                        for (std::size_t j = i; j < i + guard.blockSize && !anyMember; ++j)
                            anyMember = !run.enables[j].operations.empty();
                        if (!anyMember) ++unattributedCount;
                    }
                    if (guard.operations.empty()) throw std::invalid_argument("empty enable group");
                }
                for (const auto &body : run.bodies) {
                    if (!body.unmodeledWork.empty()) {
                        ++unmodeledCommitBodies;
                        ++reasons["commit: " + body.unmodeledWork];
                        ++reasonCount;
                    }
                    if (body.operations.empty()) {
                        if (!body.enabledWork.empty()) ++unattributedCount;
                        if (!body.changedWork.empty()) ++unattributedCount;
                    }
                }
            }
            std::vector<uint32_t> membershipStamp(maxOpIdx, 0);
            uint32_t snEpoch = 0;
            uint64_t attributedSiteCount = 0;
            for (const auto &compute : plan.computeLowering) {
                if (!compute.unmodeledWork.empty()) {
                    ++unmodeledComputeGroups;
                    ++reasons["compute: " + compute.unmodeledWork];
                    ++reasonCount;
                }
                if (compute.sites.empty()) {
                    if (!compute.features.empty()) ++unattributedCount;
                    continue;
                }
                if (++snEpoch == 0) {
                    std::fill(membershipStamp.begin(), membershipStamp.end(), 0);
                    snEpoch = 1;
                }
                std::size_t remainingCount = 0;
                for (auto op : compute.loweredOperations) {
                    if (membershipStamp[op.index] == snEpoch) throw std::invalid_argument("duplicate lowered operation");
                    membershipStamp[op.index] = snEpoch;
                    ++remainingCount;
                }
                for (auto op : compute.genericOperations) {
                    if (membershipStamp[op.index] == snEpoch) throw std::invalid_argument("duplicate generic operation");
                    membershipStamp[op.index] = snEpoch;
                    ++remainingCount;
                }
                std::map<std::string_view, uint64_t> totals;
                for (const auto &site : compute.sites) {
                    for (auto op : site.operations) {
                        if (membershipStamp[op.index] != snEpoch) throw std::invalid_argument("invalid compute site membership");
                        membershipStamp[op.index] = 0;
                        --remainingCount;
                    }
                    for (const auto &[name, count] : site.features) totals[name] += count;
                    if (!site.features.empty()) {
                        if (site.operations.empty()) ++unattributedCount;
                        else ++attributedSiteCount;
                    }
                }
                bool totalsMatch = (remainingCount == 0 && totals.size() == compute.features.size());
                if (totalsMatch) {
                    auto it1 = totals.begin();
                    auto it2 = compute.features.begin();
                    for (; it1 != totals.end(); ++it1, ++it2) {
                        if (it1->first != it2->first || it1->second != it2->second) {
                            totalsMatch = false;
                            break;
                        }
                    }
                }
                if (!totalsMatch) throw std::invalid_argument("compute site attribution does not conserve group work");
            }
            constexpr std::string_view knownUpperBound =
                "compute: shared equality decode has address-dependent sparse updates";
            const bool knownComputeUpperBound = allowKnownComputeUpperBounds &&
                unmodeledComputeGroups != 0 &&
                reasonCount == unmodeledComputeGroups && reasons.size() == 1 &&
                reasons.begin()->first == knownUpperBound;
            if (knownComputeUpperBound)
                std::cerr << "COVERAGE allowed_upper_bound_compute_groups="
                          << unmodeledComputeGroups << " reason=" << knownUpperBound << '\n';
            if (unattributedCount != 0 || unmodeledCommitBodies ||
                (unmodeledComputeGroups && !knownComputeUpperBound) ||
                !plan.unmodeledCommitWrites.empty()) {
                std::cerr << "COVERAGE unattributed_sites=" << unattributedCount
                          << " unmodeled_commit_bodies=" << unmodeledCommitBodies
                          << " unmodeled_compute_groups=" << unmodeledComputeGroups
                          << " unmodeled_commit_writes=" << plan.unmodeledCommitWrites.size() << '\n';
                for (const auto &[reason, count] : reasons)
                    std::cerr << "UNMODELED count=" << count << " reason=" << reason << '\n';
                throw std::runtime_error("uncovered backend work");
            }

            // Precompute writerUnguarded flags for commit sites (when fullPrimitiveWork is active).
            std::vector<uint8_t> writerUnguardedP(maxOpIdx, 0);
            std::vector<uint8_t> writerUnguardedS;
            if (needSecondaryHolds) writerUnguardedS.assign(maxOpIdx, 0);
            for (std::size_t i = 0; i < plan.writes.size(); ++i) {
                const auto &w = plan.writes[i];
                const uint32_t opIdx = w.operation.index;
                if (opIdx < maxOpIdx &&
                    w.enableProof == GrhSimExecutionPlan::Predicate::True &&
                    w.maskNonzeroProof == GrhSimExecutionPlan::Predicate::True) {
                    if (primaryHolds[i] == 0) writerUnguardedP[opIdx] = 1;
                    if (needSecondaryHolds && secondaryHolds[i] == 0) writerUnguardedS[opIdx] = 1;
                }
            }

            arrival_context::FastBitExactProvenance fastProv(
                graph, plan, activity, stateOwners, clock, causeAnalysis,
                primaryHolds, needSecondaryHolds ? &secondaryHolds : nullptr);

            using Load = std::array<uint64_t, 6>;
            std::vector<std::vector<uint32_t>> demands;
            std::vector<Load> demandWorkP;
            std::vector<Load> demandWorkS;
            std::vector<uint32_t> singleDemand(extract.model.pieces.size(), UINT32_MAX);
            std::map<std::vector<uint32_t>, uint32_t> mixedDemands;
            const auto internDemand = [&](std::vector<uint32_t> pieces) -> uint32_t {
                sortUnique(pieces);
                pieces.erase(std::remove_if(pieces.begin(), pieces.end(), [&](auto p) {
                    return extract.model.pieces[p].atoms.empty(); }), pieces.end());
                if (pieces.empty()) return UINT32_MAX;
                if (pieces.size() == 1) {
                    auto &id = singleDemand[pieces[0]];
                    if (id == UINT32_MAX) {
                        id = static_cast<uint32_t>(demands.size());
                        demands.push_back(std::move(pieces));
                        demandWorkP.emplace_back();
                        if (needSecondaryHolds) demandWorkS.emplace_back();
                    }
                    return id;
                }
                auto [it, inserted] = mixedDemands.try_emplace(pieces, static_cast<uint32_t>(demands.size()));
                if (inserted) {
                    demands.push_back(std::move(pieces));
                    demandWorkP.emplace_back();
                    if (needSecondaryHolds) demandWorkS.emplace_back();
                }
                return it->second;
            };

            const auto chargeWork = [](Load &work, uint64_t mask, uint64_t ug, uint64_t rawWork) {
                if (mask & 1ULL) work[0 + ((ug & 1ULL) ? 0 : 2)] += rawWork;
                if (mask & 2ULL) work[1 + ((ug & 2ULL) ? 0 : 2)] += rawWork;
                if (mask & arrival_context::unknown) work[4] += rawWork;
                work[5] += rawWork;
            };

            const auto handleCommitSite = [&](bool isEnableCheck, GrhSimActivityMask siteMask,
                                              const std::vector<core::OperationId> &ops,
                                              std::string_view prefix,
                                              const std::map<std::string, uint64_t> &features) {
                if (features.empty() || ops.empty()) return;
                ++attributedSiteCount;
                std::vector<uint32_t> allPieces;
                for (auto op : ops) {
                    const auto ps = piecesFor(op);
                    allPieces.insert(allPieces.end(), ps.begin(), ps.end());
                }
                sortUnique(allPieces);

                activity_context::Units perMember{};
                activity_context::Units commonUnits{};
                for (const auto &[name, n] : features) {
                    activity_context::Units one{};
                    activity_context::addUnprefixedCommitFeature(one, prefix, name, n);
                    if (n == ops.size() && (one[4] || one[5])) {
                        activity_context::addUnprefixedCommitFeature(perMember, prefix, name, 1);
                    } else {
                        for (std::size_t u = 0; u < 6; ++u) commonUnits[u] += one[u];
                    }
                }
                const uint64_t perMemberSum = perMember[3] + perMember[4] + perMember[5];
                if (perMember[0] || perMember[1] || perMember[2] || perMemberSum) {
                    for (auto op : ops) {
                        const uint32_t d = internDemand(piecesFor(op));
                        if (d == UINT32_MAX) { ++unowned; continue; }
                        const uint64_t wMask = activity.writeMasks[op.index];
                        if (!wMask && perMemberSum == 0) { ++emptyZero; continue; }
                        if (fullPrimitiveWork && perMemberSum) {
                            const uint64_t ugP = writerUnguardedP[op.index] ? (wMask & 3ULL) : 0ULL;
                            chargeWork(demandWorkP[d], wMask, ugP, perMemberSum);
                            if (needSecondaryHolds) {
                                const uint64_t ugS = writerUnguardedS[op.index] ? (wMask & 3ULL) : 0ULL;
                                chargeWork(demandWorkS[d], wMask, ugS, perMemberSum);
                            }
                        }
                    }
                }
                const uint32_t d = internDemand(std::move(allPieces));
                if (d == UINT32_MAX) { ++unowned; return; }
                const uint64_t commonSum = commonUnits[3] + commonUnits[4] + commonUnits[5];
                if (!siteMask && commonSum == 0) { ++emptyZero; return; }
                if (fullPrimitiveWork && commonSum) {
                    bool anyUgP = false, anyUgS = false;
                    for (auto op : ops) {
                        if (writerUnguardedP[op.index]) anyUgP = true;
                        if (needSecondaryHolds && writerUnguardedS[op.index]) anyUgS = true;
                    }
                    const uint64_t ugP = (isEnableCheck || anyUgP) ? (siteMask & 3ULL) : 0ULL;
                    chargeWork(demandWorkP[d], siteMask, ugP, commonSum);
                    if (needSecondaryHolds) {
                        const uint64_t ugS = (isEnableCheck || anyUgS) ? (siteMask & 3ULL) : 0ULL;
                        chargeWork(demandWorkS[d], siteMask, ugS, commonSum);
                    }
                }
            };

            // 1) Stream commit sites in exact summarizeWork order so internDemand IDs match bit-for-bit.
            std::vector<GrhSimActivityMask> groupEventMasks(groupsBySn.size(), 0);
            for (const auto &group : plan.groups) {
                if (group.phase == GrhSimExecutionPlan::Phase::Commit)
                    for (auto op : group.operations) groupEventMasks[group.supernode] |= activity.eventMasks[op.index];
            }
            static const std::map<std::string, uint64_t> kEventInnerMap{{"inner_check_sites", 1}};
            static const std::map<std::string, uint64_t> kBlockZeroMap{{"block_zero_tests", 1}};
            static const std::map<std::string, uint64_t> kEnDynMap{{"dynamic_predicates", 1}};
            static const std::map<std::string, uint64_t> kEnTrueMap{{"literal_true_groups", 1}};
            static const std::map<std::string, uint64_t> kEnFalseMap{{"literal_false_groups", 1}};
            for (const auto &run : plan.commitWriteRuns) {
                if (!run.eventHandledByDispatch && run.eventExpression != "true") {
                    const auto &ops = groupsBySn[run.supernode]->operations;
                    std::vector<core::OperationId> slice(ops.begin() + run.begin, ops.begin() + run.end);
                    handleCommitSite(false, groupEventMasks[run.supernode], slice, "event.", kEventInnerMap);
                }
                for (std::size_t i = 0; i < run.enables.size(); ++i) {
                    const auto &guard = run.enables[i];
                    if (guard.blockSize) {
                        GrhSimActivityMask blockMask = 0;
                        std::vector<core::OperationId> members;
                        for (std::size_t j = i; j < i + guard.blockSize; ++j)
                            for (auto op : run.enables[j].operations) {
                                blockMask |= activity.eventMasks[op.index];
                                members.push_back(op);
                            }
                        handleCommitSite(true, blockMask, members, "enable.", kBlockZeroMap);
                    }
                    GrhSimActivityMask mask = 0;
                    for (auto op : guard.operations) mask |= activity.eventMasks[op.index];
                    const auto proof = writeByOp[guard.operations.front().index]->enableProof;
                    const auto &enMap = proof == GrhSimExecutionPlan::Predicate::Unknown
                        ? kEnDynMap : (proof == GrhSimExecutionPlan::Predicate::True ? kEnTrueMap : kEnFalseMap);
                    handleCommitSite(true, mask, guard.operations, "enable.", enMap);
                }
                for (const auto &body : run.bodies) {
                    GrhSimActivityMask enabled = 0, changed = 0;
                    for (auto op : body.operations) {
                        if (writeByOp[op.index]->enableProof != GrhSimExecutionPlan::Predicate::False)
                            enabled |= activity.eventMasks[op.index];
                        changed |= activity.writeMasks[op.index];
                    }
                    handleCommitSite(false, enabled, body.operations, "enabled.", body.enabledWork);
                    handleCommitSite(false, changed, body.operations, "changed.", body.changedWork);
                }
            }

            std::cout << "CONTEXT ATTRIBUTED sites=" << attributedSiteCount << std::endl;

            // 2) Stream compute sites directly using 8-bit FastBitExactProvenance.
            for (const auto &compute : plan.computeLowering) {
                for (const auto &site : compute.sites) {
                    if (site.features.empty() || site.operations.empty()) continue;
                    std::vector<uint32_t> allPieces;
                    uint64_t ownMask = 0;
                    uint8_t srcBits = 0;
                    for (auto op : site.operations) {
                        const auto ps = piecesFor(op);
                        allPieces.insert(allPieces.end(), ps.begin(), ps.end());
                        ownMask |= activity.operationMasks[op.index];
                        srcBits |= fastProv.operation(op);
                    }
                    sortUnique(allPieces);
                    crossPieceCompute += allPieces.size() > 1;
                    const uint32_t d = internDemand(std::move(allPieces));
                    if (d == UINT32_MAX) { ++unowned; continue; }
                    const auto projUnits = activity_context::projectComputeUnprefixed(site.features);
                    const uint64_t rawWork = fullPrimitiveWork
                        ? (projUnits[0] + projUnits[1] + projUnits[2])
                        : projUnits[0];
                    if (rawWork == 0) continue;

                    uint64_t mask = 0, ugP = 0, ugS = 0;
                    if (srcBits & 0x01u) {
                        if (srcBits & 0x02u) mask |= 1ULL;
                        if (srcBits & 0x04u) mask |= 2ULL;
                        if (srcBits & 0x08u) mask |= arrival_context::unknown;
                        if (srcBits & 0x10u) ugP |= 1ULL;
                        if (srcBits & 0x20u) ugP |= 2ULL;
                        if (srcBits & 0x40u) ugS |= 1ULL;
                        if (srcBits & 0x80u) ugS |= 2ULL;
                    } else {
                        mask = ownMask;
                    }
                    chargeWork(demandWorkP[d], mask, ugP, rawWork);
                    if (needSecondaryHolds) {
                        chargeWork(demandWorkS[d], mask, ugS, rawWork);
                    }
                }
            }

            // Account for contiguous accumulate-bank row additions.
            uint64_t bankedWritePorts = 0;
            if (preBankAccumulate && (fullPrimitiveWork || !exportPostcutModelPath.empty())) {
                for (auto opId : graph.operations()) {
                    if (!stateWrite(graph.opKind(opId)) ||
                        !readAttribute<bool>(graph, opId, kAccumulateAttr).value_or(false)) continue;
                    ++bankedWritePorts;
                    if (fullPrimitiveWork) {
                        const uint32_t d = internDemand(piecesFor(opId));
                        if (d == UINT32_MAX) { ++unowned; continue; }
                        chargeWork(demandWorkP[d], 1ULL, 1ULL, 1ULL);
                        if (needSecondaryHolds) chargeWork(demandWorkS[d], 1ULL, 1ULL, 1ULL);
                    }
                }
            }

            // Distribute demandWork -> atom weights in a single pass for both primary and secondary.
            std::vector<Load> weightsP(extract.model.atomCount);
            std::vector<Load> weightsS;
            if (needSecondaryHolds) weightsS.resize(extract.model.atomCount);
            std::vector<uint32_t> atoms;
            for (std::size_t d = 0; d < demands.size(); ++d) {
                atoms.clear();
                for (const auto piece : demands[d]) {
                    const auto &pins = extract.model.pieces[piece].atoms;
                    atoms.insert(atoms.end(), pins.begin(), pins.end());
                }
                sortUnique(atoms);
                if (atoms.empty()) continue;
                const std::size_t nAtoms = atoms.size();
                for (std::size_t axis = 0; axis < 6; ++axis) {
                    const uint64_t valP = demandWorkP[d][axis];
                    if (valP) {
                        const uint64_t q = valP / nAtoms;
                        const uint64_t r = valP % nAtoms;
                        for (std::size_t i = 0; i < nAtoms; ++i)
                            weightsP[atoms[(d + i) % nAtoms]][axis] += q + (i < r);
                    }
                    if (needSecondaryHolds) {
                        const uint64_t valS = demandWorkS[d][axis];
                        if (valS) {
                            const uint64_t q = valS / nAtoms;
                            const uint64_t r = valS % nAtoms;
                            for (std::size_t i = 0; i < nAtoms; ++i)
                                weightsS[atoms[(d + i) % nAtoms]][axis] += q + (i < r);
                        }
                    }
                }
            }

            logTiming("attribution_and_provenance", attrStart);
            std::cout << "ARRIVAL_PROVENANCE fast=1 cycle_edges=" << fastProv.cycleEdges
                      << " unowned_state=" << fastProv.unownedStateReferences
                      << " banked_write_ports=" << bankedWritePorts << std::endl;

            const auto hgrStart = std::chrono::steady_clock::now();
            InitialGraphOptions igOpts;
            igOpts.stateEdgeScale = stateEdgeScale.value_or(0);
            igOpts.fullPrimitiveWork = fullPrimitiveWork;
            igOpts.staticSparsityPrior = staticSparsityPrior;
            igOpts.partitions = isolatePartitions;
            igOpts.epsilonNum = epsilonNum;
            igOpts.epsilonDen = epsilonDen;
            writeInitialGraphFromWeights(extract, weightsP, out, igOpts);
            logTiming("weights_and_hgr", hgrStart);
            if (!exportPostcutModelPath.empty() && postcutSnapshot) {
                const auto pcStart = std::chrono::steady_clock::now();
                postcutSnapshot->atomHgrWeights = needSecondaryHolds ? std::move(weightsS) : std::move(weightsP);
                postcut::writeBinaryModel(*postcutSnapshot, exportPostcutModelPath);
                logTiming("postcut_export", pcStart);
                std::cout << "POSTCUT_MODEL path=" << exportPostcutModelPath << std::endl;
            }
            logTiming("total", totalStart);
            std::cout << "INITIAL GRAPH COMPLETE items=" << attributedSiteCount
                      << " unowned=" << unowned << " cross_piece_compute=" << crossPieceCompute
                      << " source_clones=" << clones << " zero_cost=" << emptyZero << std::endl;
            return 0;
        }

        const auto attributed = attributeGrhSimWork(plan, activity);
        for (const auto &[mask, features] : attributed.unattributedFeatures)
            for (const auto &[name, count] : features)
                std::cerr << "UNATTRIBUTED mask=" << mask << " feature=" << name
                          << " count=" << count << '\n';
        std::map<std::string, uint64_t> reasons;
        uint64_t reasonCount = 0;
        for (const auto &compute : plan.computeLowering)
            if (!compute.unmodeledWork.empty()) {
                ++reasons["compute: " + compute.unmodeledWork];
                ++reasonCount;
            }
        for (const auto &run : plan.commitWriteRuns)
            for (const auto &body : run.bodies)
                if (!body.unmodeledWork.empty()) {
                    ++reasons["commit: " + body.unmodeledWork];
                    ++reasonCount;
                }
        constexpr std::string_view knownUpperBound =
            "compute: shared equality decode has address-dependent sparse updates";
        const bool knownComputeUpperBound = allowKnownComputeUpperBounds &&
            attributed.summary.unmodeledComputeGroups != 0 &&
            reasonCount == attributed.summary.unmodeledComputeGroups && reasons.size() == 1 &&
            reasons.begin()->first == knownUpperBound;
        if (knownComputeUpperBound)
            std::cerr << "COVERAGE allowed_upper_bound_compute_groups="
                      << attributed.summary.unmodeledComputeGroups << " reason=" << knownUpperBound << '\n';
        if (!attributed.unattributedFeatures.empty() || attributed.summary.unmodeledCommitBodies ||
            (attributed.summary.unmodeledComputeGroups && !knownComputeUpperBound) ||
            !plan.unmodeledCommitWrites.empty()) {
            std::cerr << "COVERAGE unattributed_masks=" << attributed.unattributedFeatures.size()
                      << " unmodeled_commit_bodies=" << attributed.summary.unmodeledCommitBodies
                      << " unmodeled_compute_groups=" << attributed.summary.unmodeledComputeGroups
                      << " unmodeled_commit_writes=" << plan.unmodeledCommitWrites.size() << '\n';
            for (const auto &[reason, count] : reasons)
                std::cerr << "UNMODELED count=" << count << " reason=" << reason << '\n';
            throw std::runtime_error("uncovered backend work");
        }
        std::cout << "CONTEXT ATTRIBUTED sites=" << attributed.sites.size() << std::endl;

        // Precompute O(1) commit writer unguarded flag (using bit-hold-fix when enabled/suite)
        std::vector<uint8_t> writerUnguarded(maxOpIdx, 0);
        {
            std::ifstream hf(out / "writer_holds.csv");
            std::string line;
            std::getline(hf, line);
            while (std::getline(hf, line)) {
                const auto r = fine_guard::split(line);
                if (r.size() == 5) {
                    const uint32_t opIdx = static_cast<uint32_t>(std::stoul(r[0]));
                    const int holdCls = std::stoi(r[2]);
                    const int enProof = std::stoi(r[3]);
                    const int mkProof = std::stoi(r[4]);
                    if (opIdx < maxOpIdx && enProof == 2 && mkProof == 2 && holdCls == 0)
                        writerUnguarded[opIdx] = 1;
                }
            }
        }

        std::optional<static_sparsity::Result> sparsity;
        if (staticSparsityPrior || runAblationSuite) {
            sparsity = static_sparsity::analyze(graph, plan, clock);
        }

        arrival_context::Provenance provenance(graph, activity, stateOwners, clock, causeAnalysis);
        arrival_context::Model result;
        result.atoms = extract.model.atomCount;
        std::map<uint32_t, uint32_t> contextIds;
        for (const auto &group : plan.groups) {
            contextIds[group.supernode] = result.compute.size();
            result.compute.push_back(group.phase == GrhSimExecutionPlan::Phase::Compute);
        }
        const uint32_t synthBankCommitCtx = result.compute.size();
        if (preBankAccumulate && (fullPrimitiveWork || runAblationSuite)) {
            result.compute.push_back(false);
        }

        std::vector<uint32_t> singleDemand(extract.model.pieces.size(), UINT32_MAX);
        std::map<std::vector<uint32_t>, uint32_t> mixedDemands;
        const auto internDemand = [&](std::vector<uint32_t> pieces) {
            sortUnique(pieces);
            pieces.erase(std::remove_if(pieces.begin(), pieces.end(), [&](auto p) {
                return extract.model.pieces.at(p).atoms.empty(); }), pieces.end());
            if (pieces.empty()) return UINT32_MAX;
            if (pieces.size() == 1) {
                auto &id = singleDemand.at(pieces[0]);
                if (id == UINT32_MAX) { id = result.demands.size(); result.demands.push_back(std::move(pieces)); }
                return id;
            }
            auto [it, inserted] = mixedDemands.try_emplace(pieces, result.demands.size());
            if (inserted) result.demands.push_back(std::move(pieces));
            return it->second;
        };

        using Key = std::tuple<uint32_t, uint32_t, uint64_t, uint32_t, uint64_t>;
        struct AggEntry {
            activity_context::Units units{};
            double weightedPriorSum = 0.0;
            uint64_t totalUnits = 0;
            uint64_t totalOps = 0;
            double weightedSnPriorSum = 0.0;
        };
        std::map<Key, AggEntry> aggregated;
        const auto add = [&](uint32_t context, uint64_t mask, const activity_context::Units &units,
                             std::vector<uint32_t> pieces, uint32_t sources,
                             double sitePrior = 1.0, uint64_t commitUnguarded = 0,
                             uint64_t opCnt = 0, double snPriorVal = -1.0) {
            const auto demand = internDemand(std::move(pieces));
            if (demand == UINT32_MAX) { ++unowned; return; }
            const uint64_t uSum = std::accumulate(units.begin(), units.end(), uint64_t{0});
            const uint64_t effOps = std::max(uSum, opCnt);
            if (!mask && effOps == 0) { ++emptyZero; return; }
            auto &target = aggregated[{context, demand, mask, sources, commitUnguarded}];
            for (std::size_t u = 0; u < units.size(); ++u) target.units[u] += units[u];
            target.weightedPriorSum += static_cast<double>(uSum) * sitePrior;
            target.totalUnits += uSum;
            target.totalOps += effOps;
            target.weightedSnPriorSum += static_cast<double>(effOps) * (snPriorVal >= 0.0 ? snPriorVal : sitePrior);
        };

        using Kind = GrhSimAttributedWorkReport::Site::Kind;
        for (const auto &site : attributed.sites) {
            const auto context = contextIds.at(site.supernode);
            std::vector<uint32_t> allPieces;
            uint64_t ownMask = 0;
            for (auto op : site.operations) {
                const auto pieces = piecesFor(op);
                allPieces.insert(allPieces.end(), pieces.begin(), pieces.end());
                ownMask |= activity.operationMasks.at(op.index);
            }
            sortUnique(allPieces);
            if (site.kind == Kind::Compute) {
                crossPieceCompute += allPieces.size() > 1;
                std::vector<uint32_t> sources;
                double maxOpTau = 0.0;
                for (auto op : site.operations) {
                    sources.push_back(provenance.operation(op));
                    if (sparsity && op.index < sparsity->opInputTau.size())
                        maxOpTau = std::max(maxOpTau, sparsity->opInputTau[op.index]);
                }
                double sitePrior = 1.0;
                double snPriorOnly = 1.0;
                if (sparsity) {
                    const double snPrior = sparsity->supernodePrior.contains(site.supernode)
                        ? sparsity->supernodePrior.at(site.supernode) : 1.0;
                    snPriorOnly = std::clamp(snPrior, static_sparsity::kMinWakeupPrior, 1.0);
                    sitePrior = std::clamp(std::min(snPrior, maxOpTau),
                                           static_sparsity::kMinWakeupPrior, 1.0);
                }
                // Count complete lowered op cost including absorbed reductions/predicates/mux arms
                uint64_t extraShapeOps = 0;
                for (const auto &[fname, fc] : site.features) {
                    if (fname == "compute.scalar.short_reduction_mask" ||
                        fname == "compute.wide.concat_reduction" ||
                        fname == "compute.wide.concat_reduced_consumer" ||
                        fname == "compute.local_predicate_set_constants" ||
                        fname == "compute.local_predicate_set_intervals" ||
                        fname == "compute.shared_equality_decode_predicates" ||
                        fname == "compute.local_equality_decode_table_entries" ||
                        fname == "compute.mux1h_families" ||
                        fname == "compute.wide.operand_words" ||
                        fname == "compute.wide.helper_operand_words") {
                        extraShapeOps += fc;
                    } else if (fname == "compute.conditional_mux_true_operations_upper" ||
                               fname == "compute.conditional_mux_false_operations_upper") {
                        extraShapeOps += (fc + 1) / 2;
                    }
                }
                const auto projUnits = activity_context::project(site.features);
                const uint64_t uSumProj = std::accumulate(projUnits.begin(), projUnits.end(), uint64_t{0});
                const uint64_t fullSiteOps = std::max<uint64_t>(site.operations.size(), uSumProj) + extraShapeOps;
                add(context, ownMask, projUnits,
                    std::move(allPieces), provenance.merge(sources), sitePrior, 0, fullSiteOps, snPriorOnly);
                continue;
            }
            // Commit phase: sources=0 (O(1)), unguarded determined directly from writerUnguarded!
            auto common = site.features;
            activity_context::Units perMember{};
            for (const auto &[name, n] : site.features) {
                const auto units = activity_context::project({{name, n}});
                if (n != site.operations.size() || (!units[4] && !units[5])) continue;
                auto unit = activity_context::project({{name, 1}});
                for (std::size_t u = 0; u < unit.size(); ++u) perMember[u] += unit[u];
                common.erase(name);
            }
            if (std::any_of(perMember.begin(), perMember.end(), [](auto v) { return v != 0; })) {
                for (auto op : site.operations) {
                    const uint64_t wMask = activity.writeMasks.at(op.index);
                    const uint64_t ug = (op.index < writerUnguarded.size() && writerUnguarded[op.index])
                        ? (wMask & 3ULL) : 0ULL;
                    const double opPrior = (sparsity && op.index < sparsity->writeEnableProb.size())
                        ? sparsity->writeEnableProb[op.index] : 1.0;
                    add(context, wMask, perMember, piecesFor(op), 0, opPrior, ug);
                }
            }
            uint64_t commonUg = 0;
            double commonPrior = 1.0;
            if (!site.operations.empty()) {
                bool anyUnguarded = false;
                double maxEn = 0.0;
                for (auto op : site.operations) {
                    if (op.index < writerUnguarded.size() && writerUnguarded[op.index]) anyUnguarded = true;
                    if (sparsity && op.index < sparsity->writeEnableProb.size())
                        maxEn = std::max(maxEn, sparsity->writeEnableProb[op.index]);
                }
                if (site.kind == Kind::EnableCheck || anyUnguarded) commonUg = site.mask & 3ULL;
                if (sparsity && site.kind != Kind::EnableCheck)
                    commonPrior = std::clamp(maxEn, static_sparsity::kMinWakeupPrior, 1.0);
            }
            add(context, site.mask, activity_context::project(common), std::move(allPieces), 0, commonPrior, commonUg);
        }

        // Account for contiguous accumulate-bank row additions (1 scalar add per banked register per rising edge)
        uint64_t bankedWritePorts = 0;
        std::vector<uint32_t> atomBankedCount(extract.model.atomCount, 0u);
        if (preBankAccumulate && (fullPrimitiveWork || runAblationSuite || !exportPostcutModelPath.empty())) {
            activity_context::Units bankRowUnit{};
            bankRowUnit[4] = 1;
            for (auto opId : graph.operations()) {
                const bool isAcc = stateWrite(graph.opKind(opId)) &&
                    readAttribute<bool>(graph, opId, kAccumulateAttr).value_or(false);
                if (isAcc) {
                    ++bankedWritePorts;
                    auto ps = piecesFor(opId);
                    if (!exportPostcutModelPath.empty()) {
                        std::vector<uint32_t> accAtoms;
                        for (uint32_t p : ps) {
                            const auto &pins = extract.model.pieces.at(p).atoms;
                            accAtoms.insert(accAtoms.end(), pins.begin(), pins.end());
                        }
                        sortUnique(accAtoms);
                        for (uint32_t a : accAtoms) ++atomBankedCount.at(a);
                    }
                    if (fullPrimitiveWork || runAblationSuite) {
                        add(synthBankCommitCtx, 1, bankRowUnit, std::move(ps), 0, 1.0, 1ULL);
                    }
                }
            }
        }

        for (const auto &[key, entry] : aggregated) {
            const auto [context, demand, mask, sources, commitUg] = key;
            const double avgPrior = entry.totalUnits > 0
                ? (entry.weightedPriorSum / static_cast<double>(entry.totalUnits)) : 1.0;
            const double avgSnPrior = entry.totalOps > 0
                ? (entry.weightedSnPriorSum / static_cast<double>(entry.totalOps)) : avgPrior;
            result.items.push_back({context, demand, sources, mask, entry.units, avgPrior, commitUg, entry.totalOps, avgSnPrior});
        }
        provenance.writeCauseLinks(out);
        result.roots = std::move(provenance.roots);
        result.sources = std::move(provenance.sets);

        logTiming("attribution_and_provenance", attrStart);
        std::cout << "ARRIVAL_PROVENANCE roots=" << result.roots.size()
                  << " source_sets=" << result.sources.size()
                  << " cycle_edges=" << provenance.cycleEdges
                  << " unowned_state=" << provenance.unownedStateReferences
                  << " banked_write_ports=" << bankedWritePorts << std::endl;

        const auto hgrStart = std::chrono::steady_clock::now();
        if (runAblationSuite) {
            arrival_context::write(result, out / "arrival_model.txtdata");
            {
                std::ofstream pf(out / "item_priors.txt");
                pf << std::setprecision(8);
                for (const auto &it : result.items) pf << it.prior << '\n';
            }
            const uint32_t scale = stateEdgeScale.value_or(0);
            writeInitialGraphWithOptions(extract, result, out,
                {scale, false, false, "writer_holds_legacy.csv", ablationSuiteDir / "F1/initial.hgr"});
            writeInitialGraphWithOptions(extract, result, out,
                {scale, false, false, "writer_holds.csv", ablationSuiteDir / "F12/initial.hgr"});
            writeInitialGraphWithOptions(extract, result, out,
                {scale, true, false, "writer_holds.csv", ablationSuiteDir / "B3F/initial.hgr"});
            writeInitialGraphWithOptions(extract, result, out,
                {scale, false, true, "writer_holds.csv", ablationSuiteDir / "F12P/initial.hgr"});
            writeInitialGraphWithOptions(extract, result, out,
                {scale, true, true, "writer_holds.csv", ablationSuiteDir / "B3FP/initial.hgr"});
            logTiming("weights_and_hgr", hgrStart);
        } else {
            InitialGraphOptions igOpts;
            igOpts.stateEdgeScale = stateEdgeScale.value_or(0);
            igOpts.fullPrimitiveWork = fullPrimitiveWork;
            igOpts.staticSparsityPrior = staticSparsityPrior;
            igOpts.partitions = isolatePartitions;
            igOpts.epsilonNum = epsilonNum;
            igOpts.epsilonDen = epsilonDen;
            const auto hgrWeights = writeInitialGraphWithOptions(extract, result, out, igOpts);
            logTiming("weights_and_hgr", hgrStart);
            if (!exportPostcutModelPath.empty() && postcutSnapshot) {
                const auto pcStart = std::chrono::steady_clock::now();
                if (bitHoldFix) {
                    postcutSnapshot->atomHgrWeights = hgrWeights;
                } else {
                    InitialGraphOptions pcIgOpts = igOpts;
                    pcIgOpts.holdsFilename = "writer_holds_bithold.csv";
                    postcutSnapshot->atomHgrWeights = computeInitialGraphNodeWeights(extract, result, out, pcIgOpts);
                }
                postcut::writeBinaryModel(*postcutSnapshot, exportPostcutModelPath);
                logTiming("postcut_export", pcStart);
                std::cout << "POSTCUT_MODEL path=" << exportPostcutModelPath << std::endl;
            }
        }

        logTiming("total", totalStart);
        std::cout << "INITIAL GRAPH COMPLETE items=" << result.items.size()
                  << " unowned=" << unowned << " cross_piece_compute=" << crossPieceCompute
                  << " source_clones=" << clones << " zero_cost=" << emptyZero << std::endl;
    } catch (const std::exception &e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
