#include "communication_score.hpp"
#include "state_cut.hpp"
#include <iostream>
#include <limits>

using namespace grhsim32;
int main()
{
    try
    {
        const auto require = [](bool ok, const char *message)
        {
            if (!ok)
                throw std::runtime_error(message);
        };
        require(stateCutWeight(1, 32) == 1 && stateCutWeight(64, 8) == 9 && stateCutWeight(256, 8) == 33 &&
                    stateCutWeight(512, 8) == 65 && stateCutWeight(512, 0) == 1 &&
                    stateCutWeight(UINT64_MAX, UINT32_MAX) == 65535,
                "bit weighting, cap or exact fallback");
        RepcutAssignmentModel model;
        model.adapter = "static-communication-test";
        model.featureNames = {"unused"};
        model.atomCount = 5;
        model.inferredOwners = {{{{0, 1}, {0}, {2}, {3}}}};
        model.values = {{1, 0, 1, {1, 2}},
                        {2, 0, 63, {1, 2}},
                        {3, 0, 129, {1, 2}},
                        {4, kRepcutNoAtom, 65, {2}, 0},
                        {5, kRepcutNoAtom, 64, {}, 0}};
        require(stateCutPins(model.values[3], model, 0).empty(), "legacy writer-free net");
        require(stateCutPins(model.values[3], model, 8) == std::vector<uint32_t>({0, 1, 2, 3}),
                "include all candidate owner votes");
        require(stateCutPins(model.values[4], model, 8).empty(), "dead read must add no net");
        RepcutAssignmentEvaluator eval(model);
        const std::array<uint32_t, 5> assignments{0, 1, 2, 0, 3};
        auto result = cutExposure(eval.evaluate(assignments, 4), 64,
                                  {{1, "a.sv"}, {2, "a.sv"}, {3, "b.sv"}, {4, "ro.sv"}});
        require(result.sources == 6 && result.deliveries == 10 && result.words == 10 && result.wideWords == 0,
                "64-bit chunk rounding, singleton split or multicast");
        require(result.sourceConcats == 1 && result.receiverSlices == 4 && result.sourceSlices == 5 &&
                    result.receiverJoins == 3,
                "synthetic boundary operations must match Phase E");
        require(result.sent[0] == 10 && result.received[1] == 4 && result.received[2] == 6,
                "per-direction balances or inferred owner placement");
        require(result.modules.at("a.sv").deliveredBits == 128 &&
                    result.modules.at("ro.sv").deliveredBits == 65,
                "producer attribution");
        const std::array<uint32_t, 5> tie{2, 1, 1, 2, 0};
        RepcutAssignmentModel tied;
        tied.adapter = "vote";
        tied.featureNames = {"unused"};
        tied.atomCount = 5;
        tied.inferredOwners = {{{{0, 1}, {2, 3}}}};
        tied.values = {{4, kRepcutNoAtom, 65, {0}, 0}};
        auto tieReport = RepcutAssignmentEvaluator(tied).evaluate(tie, 4);
        require(tieReport.transfers.size() == 1 && tieReport.transfers[0].ownerPart == 1,
                "lowest-part tie break");
        auto unlimited = cutExposure(tieReport, 0, {{4, "ro.sv"}});
        require(unlimited.sources == 1 && unlimited.words == 2 && unlimited.wideWords == 2,
                "unlimited single wire");
    }
    catch (const std::exception &e)
    {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
