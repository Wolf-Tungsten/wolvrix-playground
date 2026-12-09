#pragma once

#include "transform/repcut_assignment_model.hpp"
#include "transform/repcut_boundary_bundle.hpp"
#include <algorithm>
#include <array>
#include <map>
#include <span>
#include <stdexcept>
#include <string>
#include <vector>

namespace grhsim32
{
using namespace wolvrix::lib::transform;

struct CutExposure
{
    uint64_t sources{}, deliveries{}, words{}, wideWords{}, cutValues{}, logicalBits{}, deliveredBits{};
    uint64_t sourceConcats{}, receiverSlices{}, sourceSlices{}, receiverJoins{};
    std::array<uint64_t, 32> sent{}, received{}, wideSent{}, wideReceived{};
    struct Source
    {
        uint64_t values{}, bits{}, deliveredBits{};
    };
    std::map<std::string, Source> modules;
};

// A scalar occupies one transfer slot. WideWords counts only array payloads
// (the previous update_push instrumentation's unit). Multicast pays per destination.
inline CutExposure cutExposure(const RepcutAssignmentReport &report, uint32_t cap,
                               const std::map<uint64_t, std::string> &origins)
{
    using detail::RepcutBoundaryValueDesc;
    CutExposure result;
    for (const auto &transfer : report.transfers)
    {
        std::vector<RepcutBoundaryValueDesc> values;
        for (const auto &member : transfer.members)
        {
            values.push_back(
                {member.key, transfer.ownerPart, static_cast<int64_t>(member.width), transfer.readerParts});
            auto &source = result.modules[origins.at(member.key)];
            ++source.values;
            source.bits += member.width;
            source.deliveredBits += member.width * transfer.readerParts.size();
        }
        result.cutValues += values.size();
        result.logicalBits += transfer.width;
        result.deliveredBits += transfer.width * transfer.readerParts.size();
        const auto account = [&](uint64_t width)
        {
            const auto words = width / 64 + (width % 64 != 0);
            const auto wide = width > 64 ? words : 0;
            ++result.sources;
            result.deliveries += transfer.readerParts.size();
            result.words += words * transfer.readerParts.size();
            result.wideWords += wide * transfer.readerParts.size();
            result.sent.at(transfer.ownerPart) += words * transfer.readerParts.size();
            result.wideSent.at(transfer.ownerPart) += wide * transfer.readerParts.size();
            for (const auto dst : transfer.readerParts)
            {
                result.received.at(dst) += words;
                result.wideReceived.at(dst) += wide;
            }
        };
        const auto groups = detail::buildRepcutBoundaryBundles(values, cap);
        // A single, already-small direct wire is intentionally unbundled.
        if (groups.groups.empty())
        {
            if (values.size() != 1)
                throw std::logic_error("missing transfer group");
            account(transfer.width);
        }
        else
        {
            for (const auto &group : groups.groups)
            {
                account(group.totalWidth);
                if (group.sourceLowBit >= 0)
                {
                    ++result.sourceSlices;
                    if (group.sourceLowBit == 0)
                        result.receiverJoins += transfer.readerParts.size();
                }
                else if (group.members.size() > 1)
                {
                    ++result.sourceConcats;
                    result.receiverSlices += group.members.size() * transfer.readerParts.size();
                }
            }
        }
    }
    return result;
}
} // namespace grhsim32
