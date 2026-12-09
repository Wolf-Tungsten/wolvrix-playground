// Fast deterministic post-cut materialized seed selector and local refiner.
// Uses only static IR / post-cut materialized structure; zero runtime traces or symbol names.
#include "postcut_model.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unistd.h>
#include <unordered_set>
#include <vector>

namespace
{

using namespace postcut;

struct RefineLimits
{
    uint32_t maxPasses = 5;
    uint32_t maxSlice = 16;
    double commSlackPct = 0.0;      // strictly non-increasing unbundledTotalWords vs baseline in static mode!
    double activeCommSlackPct = 2.0;// max allowed % increase in dynamic activeTotalWordUnits under PGO
    double endCapSlackPct = 2.0;    // max allowed % increase in peak per-part sent/recv words
    double staticCapSlackPct = 2.0; // max allowed % increase in max ordinary staticFull (.text cap)
};

inline RefineLimits defaultRefineLimitsForModel(const ModelData &m)
{
    RefineLimits lim;
    if (m.pgoCalibrated)
    {
        lim.maxPasses = 8;
        lim.maxSlice = 32;
        lim.commSlackPct = 5.0;
        lim.activeCommSlackPct = 2.0;
        lim.endCapSlackPct = 5.0;
        lim.staticCapSlackPct = 2.0;
    }
    return lim;
}

inline std::vector<uint32_t> readAssignmentFile(const std::filesystem::path &path, uint32_t expectedAtoms)
{
    std::ifstream is(path);
    if (!is) throw std::runtime_error("cannot open assignment: " + path.string());
    std::vector<uint32_t> a;
    a.reserve(expectedAtoms);
    uint32_t label{};
    while (is >> label)
    {
        if (label >= kMaxParts) throw std::runtime_error("invalid partition label in " + path.string());
        a.push_back(label);
    }
    if (!is.eof() || a.size() != expectedAtoms)
        throw std::runtime_error("assignment atom count mismatch in " + path.string());
    return a;
}

inline void writeAssignmentFile(const std::filesystem::path &path, std::span<const uint32_t> assign)
{
    std::filesystem::create_directories(path.parent_path());
    std::ofstream os(path, std::ios::trunc);
    for (uint32_t p : assign) os << p << '\n';
    if (!os) throw std::runtime_error("failed writing assignment: " + path.string());
}

class IncrementalRefiner
{
public:
    IncrementalRefiner(const ModelData &m, std::vector<uint32_t> initAssign, uint32_t isolatedCount)
        : m_(m), assign_(std::move(initAssign)), isolated_(isolatedCount)
    {
        if (assign_.size() != m_.atomCount)
            throw std::runtime_error("IncrementalRefiner assignment size mismatch");

        const uint32_t nAtoms = m_.atomCount;
        const uint32_t nDem = m_.demandCount();
        const uint32_t nOwn = m_.ownerSetCount();
        const uint32_t nCond = static_cast<uint32_t>(m_.condItems.size());
        const uint32_t nVal = m_.valueCount();
        nBuck_ = (m_.pgoCalibrated && m_.pgoBucketCount >= 2 && m_.pgoBucketCount <= kMaxPgoBuckets &&
                  m_.demandBucketExp0.size() == static_cast<std::size_t>(nDem) * m_.pgoBucketCount)
                     ? m_.pgoBucketCount
                     : 0u;
        hasValBuckets_ = (nBuck_ >= 2 &&
                          m_.valueBucketFlipQ.size() == static_cast<std::size_t>(nVal) * nBuck_);

        // Pin atoms belonging to isolated partitions OR participating in inferred read-only storage
        pinnedAtom_.assign(nAtoms, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a)
            if (assign_[a] < isolated_) pinnedAtom_[a] = 1u;
        for (const auto &inf : m_.inferredOwners)
            for (const auto &ua : inf.userAtoms)
                for (uint32_t a : ua) pinnedAtom_[a] = 1u;
        // Pin negedge/latch writer & reader atoms so local refinement never creates a cross-partition negedge update
        // that would defeat WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE on negedge half-cycles!
        for (const auto &ci : m_.condItems)
        {
            if (ci.negOwnerSet != 0)
            {
                for (uint32_t a : m_.ownerSpan(ci.negOwnerSet)) pinnedAtom_[a] = 1u;
                for (uint32_t a : m_.demandSpan(ci.demandId)) pinnedAtom_[a] = 1u;
            }
        }

        // Build reverse CSR maps
        std::vector<uint32_t> degDem(nAtoms, 0u);
        for (uint32_t d = 0; d < nDem; ++d)
            for (uint32_t a : m_.demandSpan(d)) ++degDem[a];
        atomDemOffsets_.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a) atomDemOffsets_[a + 1] = atomDemOffsets_[a] + degDem[a];
        atomDemIds_.resize(atomDemOffsets_[nAtoms]);
        std::fill(degDem.begin(), degDem.end(), 0u);
        for (uint32_t d = 0; d < nDem; ++d)
            for (uint32_t a : m_.demandSpan(d))
                atomDemIds_[atomDemOffsets_[a] + degDem[a]++] = d;

        std::vector<uint32_t> degOwn(nAtoms, 0u);
        ownSize_.assign(nOwn, 0u);
        for (uint32_t s = 1; s < nOwn; ++s)
        {
            const auto sp = m_.ownerSpan(s);
            ownSize_[s] = static_cast<uint32_t>(sp.size());
            for (uint32_t a : sp) ++degOwn[a];
        }
        atomOwnOffsets_.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a) atomOwnOffsets_[a + 1] = atomOwnOffsets_[a] + degOwn[a];
        atomOwnIds_.resize(atomOwnOffsets_[nAtoms]);
        std::fill(degOwn.begin(), degOwn.end(), 0u);
        for (uint32_t s = 1; s < nOwn; ++s)
            for (uint32_t a : m_.ownerSpan(s))
                atomOwnIds_[atomOwnOffsets_[a] + degOwn[a]++] = s;

        // Demand -> condItems and OwnerSet -> condItems
        std::vector<uint32_t> demCondDeg(nDem, 0u), ownCondDeg(nOwn, 0u);
        demandTotalExp_.assign(nDem, 0ULL);
        for (uint32_t d = 0; d < nDem; ++d)
            demandTotalExp_[d] = m_.demandFixedExp0[d] + m_.demandFixedExp1[d];
        for (uint32_t ci = 0; ci < nCond; ++ci)
        {
            const auto &item = m_.condItems[ci];
            ++demCondDeg[item.demandId];
            demandTotalExp_[item.demandId] += item.expWork;
            if (item.posOwnerSet != 0) ++ownCondDeg[item.posOwnerSet];
            if (item.negOwnerSet != 0 && item.negOwnerSet != item.posOwnerSet) ++ownCondDeg[item.negOwnerSet];
        }
        demCondOffsets_.resize(nDem + 1, 0u);
        for (uint32_t d = 0; d < nDem; ++d) demCondOffsets_[d + 1] = demCondOffsets_[d] + demCondDeg[d];
        demCondIds_.resize(demCondOffsets_[nDem]);
        std::fill(demCondDeg.begin(), demCondDeg.end(), 0u);

        ownCondOffsets_.resize(nOwn + 1, 0u);
        for (uint32_t s = 0; s < nOwn; ++s) ownCondOffsets_[s + 1] = ownCondOffsets_[s] + ownCondDeg[s];
        ownCondIds_.resize(ownCondOffsets_[nOwn]);
        std::fill(ownCondDeg.begin(), ownCondDeg.end(), 0u);

        for (uint32_t ci = 0; ci < nCond; ++ci)
        {
            const auto &item = m_.condItems[ci];
            demCondIds_[demCondOffsets_[item.demandId] + demCondDeg[item.demandId]++] = ci;
            if (item.posOwnerSet != 0)
                ownCondIds_[ownCondOffsets_[item.posOwnerSet] + ownCondDeg[item.posOwnerSet]++] = ci;
            if (item.negOwnerSet != 0 && item.negOwnerSet != item.posOwnerSet)
                ownCondIds_[ownCondOffsets_[item.negOwnerSet] + ownCondDeg[item.negOwnerSet]++] = ci;
        }

        // Atom -> incident values (writer or reader)
        std::vector<uint32_t> degVal(nAtoms, 0u);
        for (uint32_t v = 0; v < nVal; ++v)
        {
            const auto &ve = m_.values[v];
            if (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom) ++degVal[ve.writerAtom];
            for (uint32_t r : m_.valueReaders(v))
                if (r != ve.writerAtom) ++degVal[r];
        }
        atomValOffsets_.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a) atomValOffsets_[a + 1] = atomValOffsets_[a] + degVal[a];
        atomValIds_.resize(atomValOffsets_[nAtoms]);
        std::fill(degVal.begin(), degVal.end(), 0u);
        for (uint32_t v = 0; v < nVal; ++v)
        {
            const auto &ve = m_.values[v];
            if (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                atomValIds_[atomValOffsets_[ve.writerAtom] + degVal[ve.writerAtom]++] = v;
            for (uint32_t r : m_.valueReaders(v))
                if (r != ve.writerAtom)
                    atomValIds_[atomValOffsets_[r] + degVal[r]++] = v;
        }

        // Initialize occupancy tables
        demOcc_.assign(static_cast<std::size_t>(nDem) * kMaxParts, 0u);
        for (uint32_t d = 0; d < nDem; ++d)
            for (uint32_t a : m_.demandSpan(d))
                ++demOcc_[static_cast<std::size_t>(d) * kMaxParts + assign_[a]];

        ownOcc_.assign(static_cast<std::size_t>(nOwn) * kMaxParts, 0u);
        for (uint32_t s = 1; s < nOwn; ++s)
            for (uint32_t a : m_.ownerSpan(s))
                ++ownOcc_[static_cast<std::size_t>(s) * kMaxParts + assign_[a]];

        infPart_.assign(m_.inferredOwners.size(), 0u);
        for (std::size_t idx = 0; idx < m_.inferredOwners.size(); ++idx)
        {
            std::array<uint32_t, kMaxParts> votes{};
            for (const auto &ua : m_.inferredOwners[idx].userAtoms)
            {
                uint32_t mask = 0u;
                for (uint32_t a : ua) mask |= (1u << assign_[a]);
                while (mask)
                {
                    const uint32_t p = static_cast<uint32_t>(__builtin_ctz(mask));
                    mask &= (mask - 1u);
                    ++votes[p];
                }
            }
            uint32_t best = 0;
            for (uint32_t p = 1; p < kMaxParts; ++p)
                if (votes[p] > votes[best]) best = p;
            infPart_[idx] = best;
        }

        valReaderOcc_.assign(static_cast<std::size_t>(nVal) * kMaxParts, 0u);
        valActiveMask_.assign(nVal, 0u);
        for (uint32_t v = 0; v < nVal; ++v)
        {
            uint32_t mask = 0u;
            for (uint32_t r : m_.valueReaders(v))
            {
                const uint32_t rp = assign_[r];
                ++valReaderOcc_[static_cast<std::size_t>(v) * kMaxParts + rp];
                mask |= (1u << rp);
            }
            valActiveMask_[v] = mask;
        }

        transferBits_.reserve(16384);
        for (uint32_t v = 0; v < nVal; ++v)
        {
            const auto &ve = m_.values[v];
            const uint32_t ownerPart = (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                           ? assign_[ve.writerAtom]
                                           : infPart_[ve.inferredOwner];
            const uint32_t rmask = valActiveMask_[v] & ~(1u << ownerPart);
            if (rmask)
                transferBits_[(static_cast<uint64_t>(ownerPart) << 32) | static_cast<uint64_t>(rmask)] += ve.width;
        }

        summary_ = evaluateFull(m_, assign_, isolated_);

        negPairs_ = collectNegOwnerConsumerPairs(m_);
        std::vector<uint32_t> degNeg(nAtoms, 0u);
        for (const auto &[na, da] : negPairs_)
        {
            ++degNeg[na];
            ++degNeg[da];
        }
        atomNegPairOffsets_.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a)
            atomNegPairOffsets_[a + 1] = atomNegPairOffsets_[a] + degNeg[a];
        atomNegPairIds_.resize(atomNegPairOffsets_[nAtoms]);
        std::fill(degNeg.begin(), degNeg.end(), 0u);
        for (uint32_t pi = 0; pi < static_cast<uint32_t>(negPairs_.size()); ++pi)
        {
            const auto [na, da] = negPairs_[pi];
            atomNegPairIds_[atomNegPairOffsets_[na] + degNeg[na]++] = pi;
            atomNegPairIds_[atomNegPairOffsets_[da] + degNeg[da]++] = pi;
        }

        seenDem_.assign(nDem, 0u);
        seenOwn_.assign(nOwn, 0u);
        seenCond_.assign(nCond, 0u);
        seenVal_.assign(nVal, 0u);
        seenNegPair_.assign(negPairs_.size(), 0u);
    }

    const std::vector<uint32_t> &assignment() const { return assign_; }
    const AssignmentSummary &summary() const { return summary_; }
    const std::vector<std::pair<uint32_t, uint32_t>> &negPairs() const { return negPairs_; }
    bool isPinned(uint32_t a) const { return pinnedAtom_[a] != 0; }
    uint32_t demOcc(uint32_t d, uint32_t p) const { return demOcc_[static_cast<std::size_t>(d) * kMaxParts + p]; }
    uint64_t demandTotalExp(uint32_t d) const { return demandTotalExp_[d]; }
    std::span<const uint32_t> atomValues(uint32_t a) const
    {
        return {atomValIds_.data() + atomValOffsets_[a], atomValOffsets_[a + 1] - atomValOffsets_[a]};
    }

    // Exact reversible transition moving `atoms` (all currently in `src`) to `dst`.
    void moveAtoms(std::span<const uint32_t> atoms, uint32_t src, uint32_t dst)
    {
        if (src == dst || atoms.empty()) return;
        ++stamp_;
        if (stamp_ == 0)
        {
            std::fill(seenDem_.begin(), seenDem_.end(), 0u);
            std::fill(seenOwn_.begin(), seenOwn_.end(), 0u);
            std::fill(seenCond_.begin(), seenCond_.end(), 0u);
            std::fill(seenVal_.begin(), seenVal_.end(), 0u);
            std::fill(seenNegPair_.begin(), seenNegPair_.end(), 0u);
            stamp_ = 1u;
        }

        tmpDems_.clear();
        tmpOwns_.clear();
        tmpConds_.clear();
        tmpVals_.clear();
        tmpNegPairs_.clear();

        for (uint32_t a : atoms)
        {
            if (assign_[a] != src) throw std::logic_error("moveAtoms source mismatch");
            for (uint32_t i = atomNegPairOffsets_[a]; i < atomNegPairOffsets_[a + 1]; ++i)
            {
                const uint32_t pi = atomNegPairIds_[i];
                if (seenNegPair_[pi] != stamp_)
                {
                    seenNegPair_[pi] = stamp_;
                    tmpNegPairs_.push_back(pi);
                }
            }
            for (uint32_t i = atomDemOffsets_[a]; i < atomDemOffsets_[a + 1]; ++i)
            {
                const uint32_t d = atomDemIds_[i];
                if (seenDem_[d] != stamp_)
                {
                    seenDem_[d] = stamp_;
                    tmpDems_.push_back(d);
                    for (uint32_t j = demCondOffsets_[d]; j < demCondOffsets_[d + 1]; ++j)
                    {
                        const uint32_t ci = demCondIds_[j];
                        if (seenCond_[ci] != stamp_) { seenCond_[ci] = stamp_; tmpConds_.push_back(ci); }
                    }
                }
            }
            for (uint32_t i = atomOwnOffsets_[a]; i < atomOwnOffsets_[a + 1]; ++i)
            {
                const uint32_t s = atomOwnIds_[i];
                if (seenOwn_[s] != stamp_)
                {
                    seenOwn_[s] = stamp_;
                    tmpOwns_.push_back(s);
                    for (uint32_t j = ownCondOffsets_[s]; j < ownCondOffsets_[s + 1]; ++j)
                    {
                        const uint32_t ci = ownCondIds_[j];
                        if (seenCond_[ci] != stamp_) { seenCond_[ci] = stamp_; tmpConds_.push_back(ci); }
                    }
                }
            }
            for (uint32_t i = atomValOffsets_[a]; i < atomValOffsets_[a + 1]; ++i)
            {
                const uint32_t v = atomValIds_[i];
                if (seenVal_[v] != stamp_) { seenVal_[v] = stamp_; tmpVals_.push_back(v); }
            }
        }

        // 1. Subtract old contributions on src and dst
        applyDemandsFixed(-1, src, dst);
        applyCondItems(-1, src, dst);
        applyValues(-1);
        for (uint32_t pi : tmpNegPairs_)
        {
            const auto [na, da] = negPairs_[pi];
            if (assign_[na] != assign_[da]) --summary_.negCutPairs;
        }

        // 2. Update atom labels & occupancy counts
        auto &pSrc = summary_.parts[src];
        auto &pDst = summary_.parts[dst];
        for (uint32_t a : atoms)
        {
            assign_[a] = dst;
            pSrc.sinks -= m_.atomSinkCount[a];
            pDst.sinks += m_.atomSinkCount[a];
            pSrc.banked -= m_.atomBankedCount[a];
            pDst.banked += m_.atomBankedCount[a];
            pSrc.dpicCalls -= m_.atomDpicCalls[a];
            pDst.dpicCalls += m_.atomDpicCalls[a];
            pSrc.dpicOperandBits -= m_.atomDpicOperandBits[a];
            pDst.dpicOperandBits += m_.atomDpicOperandBits[a];
            pSrc.dpicResultBits -= m_.atomDpicResultBits[a];
            pDst.dpicResultBits += m_.atomDpicResultBits[a];
            for (std::size_t ax = 0; ax < 6; ++ax)
            {
                const uint64_t w = m_.atomHgrWeights[a][ax];
                pSrc.dilutedHgr[ax] -= w;
                pDst.dilutedHgr[ax] += w;
            }

            for (uint32_t i = atomDemOffsets_[a]; i < atomDemOffsets_[a + 1]; ++i)
            {
                const std::size_t base = static_cast<std::size_t>(atomDemIds_[i]) * kMaxParts;
                --demOcc_[base + src];
                ++demOcc_[base + dst];
            }
            for (uint32_t i = atomOwnOffsets_[a]; i < atomOwnOffsets_[a + 1]; ++i)
            {
                const std::size_t base = static_cast<std::size_t>(atomOwnIds_[i]) * kMaxParts;
                --ownOcc_[base + src];
                ++ownOcc_[base + dst];
            }
        }

        // Update reader masks for affected values (only atoms in `atoms` changed partition)
        // Recomputing src & dst bits from valReaderOcc_ after updating moved reader atoms:
        for (uint32_t a : atoms)
        {
            // An atom may appear in atomValIds_[a] either as writer only or as reader (or both).
            // Check binary search on sorted valueReaders(v) — valueReaders(v) is sorted unique!
            for (uint32_t i = atomValOffsets_[a]; i < atomValOffsets_[a + 1]; ++i)
            {
                const uint32_t v = atomValIds_[i];
                const auto rspan = m_.valueReaders(v);
                if (std::binary_search(rspan.begin(), rspan.end(), a))
                {
                    const std::size_t base = static_cast<std::size_t>(v) * kMaxParts;
                    if (--valReaderOcc_[base + src] == 0u)
                        valActiveMask_[v] &= ~(1u << src);
                    if (++valReaderOcc_[base + dst] == 1u)
                        valActiveMask_[v] |= (1u << dst);
                }
            }
        }

        // 3. Add new contributions on src and dst
        applyDemandsFixed(+1, src, dst);
        applyCondItems(+1, src, dst);
        applyValues(+1);
        for (uint32_t pi : tmpNegPairs_)
        {
            const auto [na, da] = negPairs_[pi];
            if (assign_[na] != assign_[da]) ++summary_.negCutPairs;
        }
    }

private:
    void applyDemandsFixed(int sign, uint32_t p0, uint32_t p1)
    {
        const uint32_t ps[2] = {p0, p1};
        for (uint32_t d : tmpDems_)
        {
            const std::size_t base = static_cast<std::size_t>(d) * kMaxParts;
            const uint64_t fe0 = m_.demandFixedExp0[d], fe1 = m_.demandFixedExp1[d];
            const uint64_t fr0 = m_.demandFixedRaw0[d], fr1 = m_.demandFixedRaw1[d];
            const uint64_t fl0 = m_.demandFixedLeg0[d], fl1 = m_.demandFixedLeg1[d];
            const uint64_t sf = m_.demandStaticFull[d];
            const uint32_t *bExp = (nBuck_ >= 2)
                                       ? (m_.demandBucketExp0.data() + static_cast<std::size_t>(d) * nBuck_)
                                       : nullptr;
            for (uint32_t p : ps)
            {
                if (demOcc_[base + p] == 0u) continue;
                auto &pm = summary_.parts[p];
                if (sign > 0)
                {
                    pm.exp0 += fe0; pm.exp1 += fe1;
                    pm.raw0 += fr0; pm.raw1 += fr1;
                    pm.leg0 += fl0; pm.leg1 += fl1;
                    pm.staticFull += sf;
                    if (bExp != nullptr)
                    {
                        for (uint32_t b = 0; b < nBuck_; ++b)
                            pm.bucketExp0[b] += bExp[b];
                    }
                }
                else
                {
                    pm.exp0 -= fe0; pm.exp1 -= fe1;
                    pm.raw0 -= fr0; pm.raw1 -= fr1;
                    pm.leg0 -= fl0; pm.leg1 -= fl1;
                    pm.staticFull -= sf;
                    if (bExp != nullptr)
                    {
                        for (uint32_t b = 0; b < nBuck_; ++b)
                            pm.bucketExp0[b] -= bExp[b];
                    }
                }
            }
        }
    }

    void applyCondItems(int sign, uint32_t p0, uint32_t p1)
    {
        const uint32_t ps[2] = {p0, p1};
        for (uint32_t ciIdx : tmpConds_)
        {
            const auto &ci = m_.condItems[ciIdx];
            const std::size_t dBase = static_cast<std::size_t>(ci.demandId) * kMaxParts;
            const uint32_t posSz = ownSize_[ci.posOwnerSet];
            const uint32_t negSz = ownSize_[ci.negOwnerSet];
            const std::size_t posBase = static_cast<std::size_t>(ci.posOwnerSet) * kMaxParts;
            const std::size_t negBase = static_cast<std::size_t>(ci.negOwnerSet) * kMaxParts;

            for (uint32_t p : ps)
            {
                if (demOcc_[dBase + p] == 0u) continue;
                const uint32_t posC = posSz ? ownOcc_[posBase + p] : 0u;
                const uint32_t negC = negSz ? ownOcc_[negBase + p] : 0u;
                const bool fire0 = (ci.fixedMask & 1u) || (posSz > 0 && posC > 0) || (negSz > 0 && negC < negSz);
                const bool fire1 = (ci.fixedMask & 2u) || (posSz > 0 && posC < posSz) || (negSz > 0 && negC > 0);
                auto &pm = summary_.parts[p];
                if (fire0)
                {
                    if (sign > 0)
                    {
                        pm.exp0 += ci.expWork; pm.raw0 += ci.rawWork; pm.leg0 += ci.legWork;
                        if (nBuck_ >= 2 && ci.expWork > 0)
                            for (uint32_t b = 0; b < nBuck_; ++b) pm.bucketExp0[b] += ci.expWork;
                    }
                    else
                    {
                        pm.exp0 -= ci.expWork; pm.raw0 -= ci.rawWork; pm.leg0 -= ci.legWork;
                        if (nBuck_ >= 2 && ci.expWork > 0)
                            for (uint32_t b = 0; b < nBuck_; ++b) pm.bucketExp0[b] -= ci.expWork;
                    }
                }
                if (fire1)
                {
                    if (sign > 0)
                    {
                        pm.exp1 += ci.expWork; pm.raw1 += ci.rawWork; pm.leg1 += ci.legWork;
                        if (nBuck_ >= 2 && ci.expWork > 0)
                            for (uint32_t b = 0; b < nBuck_; ++b) pm.bucketExp0[b] += ci.expWork;
                    }
                    else
                    {
                        pm.exp1 -= ci.expWork; pm.raw1 -= ci.rawWork; pm.leg1 -= ci.legWork;
                        if (nBuck_ >= 2 && ci.expWork > 0)
                            for (uint32_t b = 0; b < nBuck_; ++b) pm.bucketExp0[b] -= ci.expWork;
                    }
                }
            }
        }
    }

    void applyValues(int sign)
    {
        for (uint32_t v : tmpVals_)
        {
            const auto &ve = m_.values[v];
            const uint32_t ownerPart = (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                           ? assign_[ve.writerAtom]
                                           : infPart_[ve.inferredOwner];
            uint32_t rmask = valActiveMask_[v] & ~(1u << ownerPart);
            if (!rmask) continue;
            const uint64_t words = (ve.width + 63u) / 64u;
            const uint64_t deg = static_cast<uint64_t>(__builtin_popcount(rmask));
            const uint64_t tot = words * deg;
            const uint64_t flipQ = (v < m_.valueFlipRateQ.size()) ? static_cast<uint64_t>(m_.valueFlipRateQ[v]) : 256ULL;
            const uint64_t actUnits = words * flipQ;
            const uint64_t actTot = actUnits * (1ULL + deg);
            const uint16_t *bFlip = hasValBuckets_
                                        ? (m_.valueBucketFlipQ.data() + static_cast<std::size_t>(v) * nBuck_)
                                        : nullptr;
            const uint64_t tKey = (static_cast<uint64_t>(ownerPart) << 32) | static_cast<uint64_t>(rmask);
            uint64_t &tBits = transferBits_[tKey];
            const uint64_t oldBW = (tBits + 63ULL) / 64ULL;
            if (sign > 0) tBits += ve.width;
            else          tBits -= ve.width;
            const uint64_t newBW = (tBits + 63ULL) / 64ULL;
            if (newBW != oldBW)
            {
                const int64_t dBW = static_cast<int64_t>(newBW) - static_cast<int64_t>(oldBW);
                summary_.bundledTotalWords = static_cast<uint64_t>(
                    static_cast<int64_t>(summary_.bundledTotalWords) + dBW * static_cast<int64_t>(deg));
                summary_.parts[ownerPart].bundledSentWords = static_cast<uint64_t>(
                    static_cast<int64_t>(summary_.parts[ownerPart].bundledSentWords) + dBW * static_cast<int64_t>(deg));
                uint32_t bmask = rmask;
                while (bmask)
                {
                    const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(bmask));
                    bmask &= (bmask - 1u);
                    summary_.parts[rp].bundledRecvWords = static_cast<uint64_t>(
                        static_cast<int64_t>(summary_.parts[rp].bundledRecvWords) + dBW);
                }
            }
            if (sign > 0)
            {
                summary_.unbundledTotalWords += tot;
                summary_.activeTotalWordUnits += actTot;
                summary_.parts[ownerPart].unbundledSentWords += tot;
                summary_.parts[ownerPart].uniqueSentWords += words;
                summary_.parts[ownerPart].activeSentWordUnits += actUnits;
                if (bFlip != nullptr)
                {
                    for (uint32_t b = 0; b < nBuck_; ++b)
                        summary_.parts[ownerPart].bucketActSentUnits[b] += words * static_cast<uint64_t>(bFlip[b]);
                }
                while (rmask)
                {
                    const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(rmask));
                    rmask &= (rmask - 1u);
                    summary_.parts[rp].unbundledRecvWords += words;
                    summary_.parts[rp].activeRecvWordUnits += actUnits;
                    if (bFlip != nullptr)
                    {
                        for (uint32_t b = 0; b < nBuck_; ++b)
                            summary_.parts[rp].bucketActRecvUnits[b] += words * static_cast<uint64_t>(bFlip[b]);
                    }
                }
            }
            else
            {
                summary_.unbundledTotalWords -= tot;
                summary_.activeTotalWordUnits -= actTot;
                summary_.parts[ownerPart].unbundledSentWords -= tot;
                summary_.parts[ownerPart].uniqueSentWords -= words;
                summary_.parts[ownerPart].activeSentWordUnits -= actUnits;
                if (bFlip != nullptr)
                {
                    for (uint32_t b = 0; b < nBuck_; ++b)
                        summary_.parts[ownerPart].bucketActSentUnits[b] -= words * static_cast<uint64_t>(bFlip[b]);
                }
                while (rmask)
                {
                    const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(rmask));
                    rmask &= (rmask - 1u);
                    summary_.parts[rp].unbundledRecvWords -= words;
                    summary_.parts[rp].activeRecvWordUnits -= actUnits;
                    if (bFlip != nullptr)
                    {
                        for (uint32_t b = 0; b < nBuck_; ++b)
                            summary_.parts[rp].bucketActRecvUnits[b] -= words * static_cast<uint64_t>(bFlip[b]);
                    }
                }
            }
        }
    }

    const ModelData &m_;
    std::vector<uint32_t> assign_;
    uint32_t isolated_ = 0;
    uint32_t nBuck_ = 0;
    bool hasValBuckets_ = false;
    std::vector<uint8_t> pinnedAtom_;

    std::vector<uint32_t> atomDemOffsets_, atomDemIds_;
    std::vector<uint32_t> ownSize_;
    std::vector<uint32_t> atomOwnOffsets_, atomOwnIds_;
    std::vector<uint64_t> demandTotalExp_;
    std::vector<uint32_t> demCondOffsets_, demCondIds_;
    std::vector<uint32_t> ownCondOffsets_, ownCondIds_;
    std::vector<uint32_t> atomValOffsets_, atomValIds_;
    std::vector<std::pair<uint32_t, uint32_t>> negPairs_;
    std::vector<uint32_t> atomNegPairOffsets_, atomNegPairIds_;

    std::vector<uint32_t> demOcc_;
    std::vector<uint32_t> ownOcc_;
    std::vector<uint32_t> infPart_;
    std::vector<uint32_t> valReaderOcc_;
    std::vector<uint32_t> valActiveMask_;
    std::unordered_map<uint64_t, uint64_t> transferBits_;

    AssignmentSummary summary_;

    uint32_t stamp_ = 0;
    std::vector<uint32_t> seenDem_, seenOwn_, seenCond_, seenVal_, seenNegPair_;
    std::vector<uint32_t> tmpDems_, tmpOwns_, tmpConds_, tmpVals_, tmpNegPairs_;
};

inline grhsim32::CutExposure computeBundledExposure(
    const wolvrix::lib::transform::RepcutAssignmentEvaluator &commEval,
    std::span<const uint32_t> assign,
    uint32_t maxBundleBits)
{
    std::map<uint64_t, std::string> dummyOrigins;
    for (const auto &v : commEval.model().values)
        dummyOrigins.emplace(v.key, "all");
    return grhsim32::cutExposure(commEval.evaluate(assign, kMaxParts), maxBundleBits, dummyOrigins);
}

inline void writeSummaryJson(std::ostream &os,
                             const AssignmentSummary &sum,
                             const PhaseScores &ps,
                             const grhsim32::CutExposure &bundled,
                             uint32_t isolatedCount)
{
    os << std::fixed << std::setprecision(4);
    os << "{\n";
    os << "  \"isolated_count\": " << isolatedCount << ",\n";
    os << "  \"hgr_capacity_feasible\": " << (sum.hgrCapacityFeasible ? "true" : "false") << ",\n";
    os << "  \"piece_km1\": " << sum.pieceKm1 << ",\n";
    os << "  \"neg_cut_pairs\": " << sum.negCutPairs << ",\n";
    os << "  \"unbundled_total_words\": " << sum.unbundledTotalWords << ",\n";
    os << "  \"bundled_total_words\": " << bundled.words << ",\n";
    os << "  \"bundled_max_sent_words\": " << *std::max_element(bundled.sent.begin(), bundled.sent.end()) << ",\n";
    os << "  \"bundled_max_recv_words\": " << *std::max_element(bundled.received.begin(), bundled.received.end()) << ",\n";
    os << "  \"bundled_wide_words\": " << bundled.wideWords << ",\n";
    os << "  \"max_load0\": " << ps.max0 << ",\n";
    os << "  \"max_part0\": " << ps.maxPart0 << ",\n";
    os << "  \"max_load1\": " << ps.max1 << ",\n";
    os << "  \"max_part1\": " << ps.maxPart1 << ",\n";
    os << "  \"max_combined\": " << ps.maxCombined << ",\n";
    os << "  \"max_part_combined\": " << ps.maxPartCombined << ",\n";
    os << "  \"env0\": " << ps.env0 << ",\n";
    os << "  \"env1\": " << ps.env1 << ",\n";
    os << "  \"env_combined\": " << ps.envCombined << ",\n";
    os << "  \"scalar_env_combined\": " << ps.scalarEnvCombined << ",\n";
    os << "  \"bucket_env_mean\": " << ps.bucketEnvMean << ",\n";
    os << "  \"workload_worst_norm_env\": " << ps.workloadWorstNormEnv << ",\n";
    os << "  \"predicted_jensen_slack\": " << (ps.bucketEnvMean - ps.scalarEnvCombined) << ",\n";
    os << "  \"sum_all\": " << ps.sumAll << ",\n";
    os << "  \"objective\": " << ps.objective << ",\n";
    os << "  \"parts\": [\n";
    for (uint32_t p = 0; p < kMaxParts; ++p)
    {
        const auto &pm = sum.parts[p];
        os << "    {\"part\": " << p
           << ", \"load0\": " << ps.load0[p]
           << ", \"load1\": " << ps.load1[p]
           << ", \"combined\": " << (ps.load0[p] + ps.load1[p])
           << ", \"exp0\": " << (static_cast<double>(pm.exp0) / 64.0)
           << ", \"exp1\": " << (static_cast<double>(pm.exp1) / 64.0)
           << ", \"raw0\": " << pm.raw0
           << ", \"raw1\": " << pm.raw1
           << ", \"leg0\": " << pm.leg0
           << ", \"leg1\": " << pm.leg1
           << ", \"static_full\": " << pm.staticFull
           << ", \"sinks\": " << pm.sinks
           << ", \"banked\": " << pm.banked
           << ", \"dpic_calls\": " << pm.dpicCalls
           << ", \"dpic_operand_bits\": " << pm.dpicOperandBits
           << ", \"dpic_result_bits\": " << pm.dpicResultBits
           << ", \"unbundled_sent_words\": " << pm.unbundledSentWords
           << ", \"unbundled_recv_words\": " << pm.unbundledRecvWords
            << ", \"bundled_sent_words\": " << bundled.sent[p]
           << ", \"bundled_recv_words\": " << bundled.received[p]
           << ", \"active_sent_words\": " << (static_cast<double>(pm.activeSentWordUnits) / static_cast<double>(kFlipRateScale))
           << ", \"active_recv_words\": " << (static_cast<double>(pm.activeRecvWordUnits) / static_cast<double>(kFlipRateScale))
           << ", \"hgr_axis0\": " << pm.dilutedHgr[0]
           << ", \"hgr_axis5\": " << pm.dilutedHgr[5]
           << "}" << (p + 1 < kMaxParts ? "," : "") << "\n";
    }
    os << "  ]\n";
    os << "}";
}

int runSelfTest()
{
    ModelData m;
    m.atomCount = 10;
    m.atomSinkCount = {50, 1, 2, 1, 1, 2, 1, 1, 1, 1};
    m.atomBankedCount = {0, 0, 10, 0, 0, 5, 0, 0, 0, 0};
    m.atomDpicCalls = {0, 1, 0, 0, 0, 0, 0, 0, 0, 0};
    m.atomDpicOperandBits = {0, 1024, 0, 0, 0, 0, 0, 0, 0, 0};
    m.atomDpicResultBits = {0, 512, 0, 0, 0, 0, 0, 0, 0, 0};
    m.atomHgrWeights.assign(10, {10, 10, 10, 10, 10, 10});

    // 4 demands:
    // d0: {0} (isolated P0)
    // d1: {1, 2, 3, 4} (shared cone across hot part & cool part!)
    // d2: {2, 3} (2-atom slice in hot part that shares d1 with {4}!)
    // d3: {5, 6, 7, 8, 9}
    m.demandOffsets = {0, 1, 5, 7, 12};
    m.demandAtoms = {0, 1, 2, 3, 4, 2, 3, 5, 6, 7, 8, 9};
    m.demandFixedExp0 = {640, 64000, 32000, 6400};
    m.demandFixedExp1 = {0, 12800, 6400, 1280};
    m.demandFixedRaw0 = {10, 1000, 500, 100};
    m.demandFixedRaw1 = {0, 200, 100, 20};
    m.demandFixedLeg0 = {10, 800, 400, 80};
    m.demandFixedLeg1 = {0, 160, 80, 16};
    m.demandStaticFull = {10, 1200, 600, 120};

    // Owner sets: 0={}, 1={2, 5}, 2={6}
    m.ownerOffsets = {0, 0, 2, 3};
    m.ownerAtoms = {2, 5, 6};

    m.condItems.push_back({.demandId = 1, .posOwnerSet = 1, .negOwnerSet = 0, .fixedMask = 0, .expWork = 19200, .rawWork = 300, .legWork = 200});
    m.condItems.push_back({.demandId = 2, .posOwnerSet = 1, .negOwnerSet = 2, .fixedMask = 0, .expWork = 12800, .rawWork = 200, .legWork = 150});
    m.condItems.push_back({.demandId = 3, .posOwnerSet = 2, .negOwnerSet = 0, .fixedMask = 1, .expWork = 6400, .rawWork = 100, .legWork = 80});

    m.pieceOffsets = {0, 4, 6};
    m.pieceAtoms = {1, 2, 3, 4, 2, 3};
    m.pieceWeights = {100, 50};

    m.values = {
        {101, 2, wolvrix::lib::transform::kRepcutNoAtom, 128},
        {102, 5, wolvrix::lib::transform::kRepcutNoAtom, 64},
        {103, wolvrix::lib::transform::kRepcutNoAtom, 0, 32},
    };
    m.valueReaderOffsets = {0, 2, 5, 7};
    m.valueReaderAtoms = {3, 4, 2, 6, 7, 8, 9};
    wolvrix::lib::transform::RepcutInferredOwner inf;
    inf.userAtoms = {{8}, {9}};
    m.inferredOwners.push_back(inf);

    for (int pgoMode = 0; pgoMode < 4; ++pgoMode)
    {
        ModelData mTest = m;
        if (pgoMode >= 1)
        {
            mTest.pgoCalibrated = true;
            mTest.pgoGammaDpic = 2.0;
            mTest.pgoBankedRowOps = 0.5;
            mTest.valueFlipRateQ = {512, 64, 16};
        }
        if (pgoMode >= 2)
        {
            mTest.pgoRecvCommScale = 0.22;
            mTest.pgoSendCommScale = 0.28;
        }
        if (pgoMode == 3)
        {
            mTest.pgoWorkloadCount = 2;
            mTest.pgoBucketCount = 4;
            mTest.pgoBucketWorkload = {0, 0, 1, 1};
            mTest.pgoBucketWeights = {0.25, 0.25, 0.25, 0.25};
            mTest.demandBucketExp0 = {
                640, 640, 640, 640,
                120000, 20000, 100000, 16000,
                8000, 60000, 12000, 48000,
                2000, 10000, 10000, 3600,
            };
            mTest.valueBucketFlipQ = {
                900, 200, 700, 248,
                32, 96, 96, 32,
                16, 16, 16, 16,
            };
            for (auto &ci : mTest.condItems) ci.expWork = 0;
            mTest.demandFixedExp1 = {0, 0, 0, 0};
            for (uint32_t d = 0; d < 4; ++d)
            {
                uint64_t s = 0;
                for (uint32_t b = 0; b < 4; ++b) s += mTest.demandBucketExp0[d * 4 + b];
                mTest.demandFixedExp0[d] = s / 4;
            }
        }
        const auto tmpFile = std::filesystem::temp_directory_path() /
            ("postcut_selftest_" + std::to_string(::getpid()) + "_" + std::to_string(pgoMode) + ".bin");
        writeBinaryModel(mTest, tmpFile);
        const ModelData m2 = readBinaryModel(tmpFile);
        std::filesystem::remove(tmpFile);
        if (m2.pgoCalibrated != (pgoMode >= 1))
            throw std::runtime_error("self-test pgoCalibrated flag mismatch");
        if (std::abs(m2.pgoRecvCommScale - mTest.pgoRecvCommScale) > 1e-9 ||
            std::abs(m2.pgoSendCommScale - mTest.pgoSendCommScale) > 1e-9)
            throw std::runtime_error("self-test POSTCUT3 comm scale round-trip mismatch");

        std::vector<uint32_t> assign = {0, 2, 3, 3, 4, 5, 6, 7, 8, 8};
        IncrementalRefiner ref(m2, assign, 1);

        const std::vector<std::pair<std::vector<uint32_t>, uint32_t>> testMoves = {
            {{2, 3}, 4},
            {{2}, 5},
            {{3}, 2},
            {{4}, 2},
            {{5, 6}, 7},
            {{7}, 31},
            {{2, 3}, 4},
        };
        for (const auto &[grp, dst] : testMoves)
        {
            const uint32_t src = ref.assignment()[grp[0]];
            bool sameSrc = true;
            for (uint32_t a : grp) sameSrc &= (ref.assignment()[a] == src && !ref.isPinned(a));
            if (!sameSrc || src == dst) continue;
            ref.moveAtoms(grp, src, dst);
            const auto exact = evaluateFull(m2, ref.assignment(), 1);
            if (exact.unbundledTotalWords != ref.summary().unbundledTotalWords ||
                exact.bundledTotalWords != ref.summary().bundledTotalWords ||
                exact.activeTotalWordUnits != ref.summary().activeTotalWordUnits)
                throw std::runtime_error("self-test total words mismatch");
            if (exact.negCutPairs != ref.summary().negCutPairs)
                throw std::runtime_error("self-test negCutPairs mismatch");
            for (uint32_t p = 0; p < kMaxParts; ++p)
            {
                const auto &a = exact.parts[p];
                const auto &b = ref.summary().parts[p];
                if (a.exp0 != b.exp0 || a.exp1 != b.exp1 || a.raw0 != b.raw0 || a.raw1 != b.raw1 ||
                    a.staticFull != b.staticFull || a.banked != b.banked || a.dpicOperandBits != b.dpicOperandBits ||
                    a.unbundledSentWords != b.unbundledSentWords || a.unbundledRecvWords != b.unbundledRecvWords ||
                    a.bundledSentWords != b.bundledSentWords || a.bundledRecvWords != b.bundledRecvWords ||
                    a.uniqueSentWords != b.uniqueSentWords ||
                    a.activeSentWordUnits != b.activeSentWordUnits || a.activeRecvWordUnits != b.activeRecvWordUnits ||
                    a.bucketExp0 != b.bucketExp0 ||
                    a.bucketActSentUnits != b.bucketActSentUnits ||
                    a.bucketActRecvUnits != b.bucketActRecvUnits)
                {
                    throw std::runtime_error("self-test partition metrics mismatch on part " + std::to_string(p));
                }
            }
            // Also test revert
            ref.moveAtoms(grp, dst, src);
            ref.moveAtoms(grp, src, dst);
        }
        ObjectiveParams dualP = defaultObjectiveParamsForModel(m2);
        ObjectiveParams fusedP = dualP;
        fusedP.fusedBarrier = true;
        const auto psDual = computePhaseScores(
            ref.summary().parts, ref.summary().bundledTotalWords, 1, dualP, ref.summary().activeTotalWordUnits);
        const auto psFused = computePhaseScores(
            ref.summary().parts, ref.summary().bundledTotalWords, 1, fusedP, ref.summary().activeTotalWordUnits);
        if (pgoMode < 3 && !(psFused.envCombined > 0.0 && psFused.envCombined <= psDual.env0 + psDual.env1 + 1e-6))
            throw std::runtime_error("self-test fusedBarrier envelope invariant failed");
        if (pgoMode == 3 && !(psFused.bucketEnvMean + 1e-6 >= psFused.scalarEnvCombined))
            throw std::runtime_error("self-test POSTCUT4 Jensen inequality invariant failed");
    }

    // Phase-complementary barrier-slack test:
    // P0 isolated (atom 0); P1..P31 ordinary.
    // P1 holds two Bucket-0 bursting cones (atoms 1, 2: (10000, 400) each -> scalar 5200 each -> 10400 total),
    // P2 holds two Bucket-1 bursting cones (atoms 3, 4: (400, 10000) each -> scalar 5200 each -> 10400 total),
    // P3..P31 each hold one steady cone (atoms 5..33: (10400, 10400) -> scalar 10400 total).
    // Notice ALL 31 ordinary partitions start with IDENTICAL scalar mean load (10400), yet P1 spikes to 20000 in B0
    // and P2 spikes to 20000 in B1! Phase-complementary POSTCUT4 refinement must swap one cone from P1 with one from P2,
    // collapsing predicted_jensen_slack to ~0!
    {
        ModelData mc;
        mc.atomCount = 34;
        mc.atomSinkCount.assign(34, 1);
        mc.atomBankedCount.assign(34, 0);
        mc.atomDpicCalls.assign(34, 0);
        mc.atomDpicOperandBits.assign(34, 0);
        mc.atomDpicResultBits.assign(34, 0);
        mc.atomHgrWeights.assign(34, {10, 10, 10, 10, 10, 10});
        mc.ownerOffsets = {0};
        mc.pieceOffsets = {0};
        mc.valueReaderOffsets = {0};
        mc.demandOffsets.push_back(0);
        mc.pgoCalibrated = true;
        mc.pgoGammaDpic = 0.0;
        mc.pgoBankedRowOps = 0.0;
        mc.pgoRecvCommScale = 1.0;
        mc.pgoSendCommScale = 1.0;
        mc.pgoWorkloadCount = 1;
        mc.pgoBucketCount = 2;
        mc.pgoBucketWorkload = {0, 0};
        mc.pgoBucketWeights = {0.5, 0.5};

        auto addCone = [&](uint32_t atom, uint32_t sf, uint32_t b0Units, uint32_t b1Units) {
            mc.demandAtoms.push_back(atom);
            mc.demandOffsets.push_back(static_cast<uint32_t>(mc.demandAtoms.size()));
            mc.demandStaticFull.push_back(sf);
            mc.demandFixedRaw0.push_back(sf);
            mc.demandFixedRaw1.push_back(0);
            mc.demandFixedLeg0.push_back(sf);
            mc.demandFixedLeg1.push_back(0);
            const uint32_t e0 = 64u * b0Units;
            const uint32_t e1 = 64u * b1Units;
            mc.demandBucketExp0.push_back(e0);
            mc.demandBucketExp0.push_back(e1);
            mc.demandFixedExp0.push_back((e0 + e1) / 2u);
            mc.demandFixedExp1.push_back(0);
        };
        addCone(0, 100, 100, 100);     // isolated P0
        addCone(1, 500, 10000, 400);   // P1 cone A (bursts in B0)
        addCone(2, 500, 10000, 400);   // P1 cone B (bursts in B0)
        addCone(3, 500, 400, 10000);   // P2 cone C (bursts in B1)
        addCone(4, 500, 400, 10000);   // P2 cone D (bursts in B1)
        for (uint32_t a = 5; a < 34; ++a)
            addCone(a, 1000, 10400, 10400); // P3..P31 steady cones (identical scalar load 10400 + sf 1000!)

        std::vector<uint32_t> initA(34, 0);
        initA[0] = 0;
        initA[1] = 1;
        initA[2] = 1;
        initA[3] = 2;
        initA[4] = 2;
        for (uint32_t a = 5; a < 34; ++a) initA[a] = a - 2; // 3..31

        ObjectiveParams objC = defaultObjectiveParamsForModel(mc);
        objC.fusedBarrier = true;
        const auto sumBefore = evaluateFull(mc, initA, 1);
        const auto psBefore = computePhaseScores(sumBefore.parts, 0, 1, objC, 0, 0);
        const double slackBefore = psBefore.bucketEnvMean - psBefore.scalarEnvCombined;
        if (!(slackBefore > 2000.0))
            throw std::runtime_error("self-test anti-correlated fixture failed to produce positive initial Jensen slack");

        // Swap cone 2 (P1 -> P2) and cone 4 (P2 -> P1) via IncrementalRefiner
        IncrementalRefiner refC(mc, initA, 1);
        const std::vector<uint32_t> move2{2}, move4{4};
        refC.moveAtoms(move2, 1, 2);
        const auto psMid = computePhaseScores(refC.summary().parts, 0, 1, objC, 0, 0);
        if (!(psMid.objective < psBefore.objective))
            throw std::runtime_error("self-test first complementary move did not strictly improve POSTCUT4 objective");
        refC.moveAtoms(move4, 2, 1);
        const auto psAfter = computePhaseScores(refC.summary().parts, 0, 1, objC, 0, 0);
        const double slackAfter = psAfter.bucketEnvMean - psAfter.scalarEnvCombined;
        if (!(psAfter.objective < psMid.objective && slackAfter < 1e-6))
            throw std::runtime_error("self-test complementary swap did not collapse Jensen barrier slack to zero");
    }
    std::cout << "PASS postcut_refine self-test" << std::endl;
    return 0;
}

} // namespace

int main(int argc, char **argv)
{
    try
    {
        if (argc >= 2 && std::string_view(argv[1]) == "self-test")
            return runSelfTest();

        if (argc < 6)
        {
            throw std::runtime_error(
                "usage:\n"
                "  postcut_refine self-test\n"
                "  postcut_refine audit <model.bin> <isolated> <max_bundle_bits> <assign.txt> <out.json>\n"
                "  postcut_refine select-seed <model.bin> <isolated> <max_bundle_bits> <out.json> <seed0.txt> [...]\n"
                "  postcut_refine refine <model.bin> <isolated> <max_bundle_bits> <in.txt> <out.txt> <report.json> [options]");
        }

        const std::string_view mode(argv[1]);
        const auto tStart = std::chrono::steady_clock::now();
        const ModelData m = readBinaryModel(argv[2]);
        const uint32_t isolated = static_cast<uint32_t>(std::stoul(argv[3]));
        const uint32_t maxBundleBits = static_cast<uint32_t>(std::stoul(argv[4]));
        const auto commEval = buildCommunicationEvaluator(m);
        ObjectiveParams objParams = defaultObjectiveParamsForModel(m);

        if (mode == "audit")
        {
            if (argc != 7 && !(argc == 8 && std::string_view(argv[7]) == "--fused-barrier"))
                throw std::runtime_error("audit requires 5 arguments [--fused-barrier]");
            if (argc == 8) objParams.fusedBarrier = true;
            const auto assign = readAssignmentFile(argv[5], m.atomCount);
            const auto sum = evaluateFull(m, assign, isolated);
            const auto bundled = computeBundledExposure(commEval, assign, maxBundleBits);
            const auto ps = computePhaseScores(sum.parts, bundled.words, isolated, objParams, sum.activeTotalWordUnits, sum.negCutPairs);

            // Print stateful DPI atoms for inspection
            for (uint32_t a = 0; a < m.atomCount; ++a)
            {
                if (m.atomDpicCalls[a] > 0)
                {
                    std::cout << "DPIC_ATOM atom=" << a << " part=" << assign[a]
                              << " calls=" << m.atomDpicCalls[a]
                              << " op_bits=" << m.atomDpicOperandBits[a]
                              << " res_bits=" << m.atomDpicResultBits[a]
                              << " sinks=" << m.atomSinkCount[a] << "\n";
                }
            }
            std::filesystem::create_directories(std::filesystem::path(argv[6]).parent_path());
            std::ofstream os(argv[6], std::ios::trunc);
            writeSummaryJson(os, sum, ps, bundled, isolated);
            os << "\n";
            const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - tStart).count();
            std::cout << "AUDIT_DONE elapsed_s=" << sec << " out=" << argv[6] << std::endl;
            return 0;
        }

        if (mode == "select-seed")
        {
            if (argc < 7) throw std::runtime_error("select-seed requires at least one assignment");
            const std::filesystem::path outJson(argv[5]);
            std::filesystem::create_directories(outJson.parent_path());

            std::vector<std::string> assignPaths;
            for (int i = 6; i < argc; ++i)
            {
                const std::string_view arg(argv[i]);
                if (arg == "--fused-barrier") objParams.fusedBarrier = true;
                else if (arg == "--alpha-raw" && i + 1 < argc) objParams.alphaRaw = std::stod(argv[++i]);
                else if (arg == "--gamma-dpic" && i + 1 < argc) objParams.gammaDpic = std::stod(argv[++i]);
                else if (arg == "--theta" && i + 1 < argc) objParams.theta = std::stod(argv[++i]);
                else if (arg == "--eta-sum" && i + 1 < argc) objParams.etaSum = std::stod(argv[++i]);
                else if (arg == "--comm-weight" && i + 1 < argc) objParams.commWeight = std::stod(argv[++i]);
                else if (arg.starts_with("--"))
                    throw std::runtime_error("unknown select-seed option: " + std::string(arg));
                else
                    assignPaths.emplace_back(argv[i]);
            }
            if (assignPaths.empty())
                throw std::runtime_error("select-seed requires at least one assignment");

            struct SeedEval
            {
                int index = 0;
                std::string path;
                AssignmentSummary sum;
                grhsim32::CutExposure bundled;
                PhaseScores ps;
            };
            std::vector<SeedEval> seeds;
            seeds.reserve(assignPaths.size());
            for (std::size_t idx = 0; idx < assignPaths.size(); ++idx)
            {
                const auto assign = readAssignmentFile(assignPaths[idx], m.atomCount);
                auto sum = evaluateFull(m, assign, isolated);
                auto bundled = computeBundledExposure(commEval, assign, maxBundleBits);
                auto ps = computePhaseScores(sum.parts, bundled.words, isolated, objParams, sum.activeTotalWordUnits, sum.negCutPairs);
                seeds.push_back({static_cast<int>(idx), assignPaths[idx], std::move(sum), std::move(bundled), ps});
            }

            int bestMaterialized = -1, bestKm1 = -1;
            const bool anyFeasible = std::any_of(seeds.begin(), seeds.end(), [](const SeedEval &se) {
                return se.sum.hgrCapacityFeasible;
            });
            for (std::size_t i = 0; i < seeds.size(); ++i)
            {
                if (anyFeasible && !seeds[i].sum.hgrCapacityFeasible) continue;
                if (bestMaterialized < 0 || seeds[i].ps.objective < seeds[bestMaterialized].ps.objective)
                    bestMaterialized = static_cast<int>(i);
                if (bestKm1 < 0 || seeds[i].sum.pieceKm1 < seeds[bestKm1].sum.pieceKm1)
                    bestKm1 = static_cast<int>(i);
            }
            if (bestMaterialized < 0)
                throw std::runtime_error("no capacity-feasible seed found");

            std::ofstream os(outJson, std::ios::trunc);
            os << std::fixed << std::setprecision(4);
            os << "{\n";
            os << "  \"fused_barrier\": " << (objParams.fusedBarrier ? "true" : "false") << ",\n";
            os << "  \"selected_materialized_index\": " << bestMaterialized << ",\n";
            os << "  \"selected_materialized_path\": \"" << seeds[bestMaterialized].path << "\",\n";
            os << "  \"selected_km1_index\": " << bestKm1 << ",\n";
            os << "  \"selected_km1_path\": \"" << seeds[bestKm1].path << "\",\n";
            os << "  \"seeds\": [\n";
            for (std::size_t i = 0; i < seeds.size(); ++i)
            {
                os << "    {\"index\": " << seeds[i].index
                   << ", \"path\": \"" << seeds[i].path << "\", \"summary\": ";
                writeSummaryJson(os, seeds[i].sum, seeds[i].ps, seeds[i].bundled, isolated);
                os << "}" << (i + 1 < seeds.size() ? "," : "") << "\n";
            }
            os << "  ]\n}\n";
            const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - tStart).count();
            std::cout << "SELECT_SEED_DONE elapsed_s=" << sec
                      << " materialized_winner=" << bestMaterialized
                      << " km1_winner=" << bestKm1 << std::endl;
            return 0;
        }

        if (mode == "refine")
        {
            if (argc < 8) throw std::runtime_error("refine requires <in.txt> <out.txt> <report.json>");
            const std::filesystem::path inPath(argv[5]);
            const std::filesystem::path outPath(argv[6]);
            const std::filesystem::path repPath(argv[7]);
            RefineLimits lim = defaultRefineLimitsForModel(m);

            for (int i = 8; i < argc; ++i)
            {
                const std::string_view arg(argv[i]);
                if (arg == "--max-passes" && i + 1 < argc) lim.maxPasses = static_cast<uint32_t>(std::stoul(argv[++i]));
                else if (arg == "--max-slice" && i + 1 < argc) lim.maxSlice = static_cast<uint32_t>(std::stoul(argv[++i]));
                else if (arg == "--comm-slack-pct" && i + 1 < argc) lim.commSlackPct = std::stod(argv[++i]);
                else if (arg == "--active-comm-slack-pct" && i + 1 < argc) lim.activeCommSlackPct = std::stod(argv[++i]);
                else if (arg == "--end-cap-slack-pct" && i + 1 < argc) lim.endCapSlackPct = std::stod(argv[++i]);
                else if (arg == "--static-cap-slack-pct" && i + 1 < argc) lim.staticCapSlackPct = std::stod(argv[++i]);
                else if (arg == "--alpha-raw" && i + 1 < argc) objParams.alphaRaw = std::stod(argv[++i]);
                else if (arg == "--gamma-dpic" && i + 1 < argc) objParams.gammaDpic = std::stod(argv[++i]);
                else if (arg == "--theta" && i + 1 < argc) objParams.theta = std::stod(argv[++i]);
                else if (arg == "--eta-sum" && i + 1 < argc) objParams.etaSum = std::stod(argv[++i]);
                else if (arg == "--comm-weight" && i + 1 < argc) objParams.commWeight = std::stod(argv[++i]);
                else if (arg == "--fused-barrier") objParams.fusedBarrier = true;
                else throw std::runtime_error("unknown refine option: " + std::string(arg));
            }

            const auto initAssign = readAssignmentFile(inPath, m.atomCount);
            IncrementalRefiner ref(m, initAssign, isolated);
            const auto beforeSum = ref.summary();
            const auto beforeBundled = computeBundledExposure(commEval, initAssign, maxBundleBits);
            const auto beforePs = computePhaseScores(
                beforeSum.parts, beforeSum.bundledTotalWords, isolated, objParams, beforeSum.activeTotalWordUnits, beforeSum.negCutPairs);

            const uint64_t maxTotalCommWords = static_cast<uint64_t>(
                std::llround(static_cast<double>(beforeSum.unbundledTotalWords) * (1.0 + lim.commSlackPct / 100.0)));
            const uint64_t maxBundledCommWords = static_cast<uint64_t>(
                std::llround(static_cast<double>(beforeSum.bundledTotalWords) * (1.0 + lim.commSlackPct / 100.0)));
            const uint64_t maxActiveCommWordUnits = static_cast<uint64_t>(
                std::llround(static_cast<double>(beforeSum.activeTotalWordUnits) * (1.0 + lim.activeCommSlackPct / 100.0)));
            uint64_t baseMaxSent = 0, baseMaxRecv = 0, baseMaxStatic = 0;
            std::vector<uint64_t> ordInitStatic, ordInitBundledPort;
            for (uint32_t p = isolated; p < kMaxParts; ++p)
            {
                baseMaxSent = std::max(baseMaxSent, beforeSum.parts[p].unbundledSentWords);
                baseMaxRecv = std::max(baseMaxRecv, beforeSum.parts[p].unbundledRecvWords);
                baseMaxStatic = std::max(baseMaxStatic, beforeSum.parts[p].staticFull);
                ordInitStatic.push_back(beforeSum.parts[p].staticFull);
                ordInitBundledPort.push_back(beforeSum.parts[p].bundledSentWords + beforeSum.parts[p].bundledRecvWords);
            }
            std::sort(ordInitStatic.begin(), ordInitStatic.end());
            std::sort(ordInitBundledPort.begin(), ordInitBundledPort.end());
            const uint64_t initQ3Static = ordInitStatic.empty() ? baseMaxStatic : ordInitStatic[(3 * ordInitStatic.size()) / 4];
            const uint64_t initMedianBundledPort = ordInitBundledPort.empty() ? UINT64_MAX : ordInitBundledPort[ordInitBundledPort.size() / 2];
            const uint64_t capSent = static_cast<uint64_t>(
                std::llround(static_cast<double>(baseMaxSent) * (1.0 + lim.endCapSlackPct / 100.0)));
            const uint64_t capRecv = static_cast<uint64_t>(
                std::llround(static_cast<double>(baseMaxRecv) * (1.0 + lim.endCapSlackPct / 100.0)));
            const uint64_t capStatic = static_cast<uint64_t>(
                std::llround(static_cast<double>(baseMaxStatic) * (1.0 + lim.staticCapSlackPct / 100.0)));

            // Compute endogenous baseline distribution statistics across ordinary partitions (mean + 1*sigma ceiling)
            const uint32_t ordCount = kMaxParts - isolated;
            const double initMean = beforePs.sumAll / std::max<uint32_t>(1u, ordCount);
            double initVarAcc = 0.0;
            for (uint32_t p = isolated; p < kMaxParts; ++p)
            {
                const double d = (beforePs.load0[p] + beforePs.load1[p]) - initMean;
                initVarAcc += d * d;
            }
            const double initStd = std::sqrt(initVarAcc / std::max<uint32_t>(1u, ordCount));
            const double dstCeiling = initMean + initStd;

            // Pre-pass (fused-barrier PGO): repair any cut (non-replicable negedge latch -> consumer)
            // atom pairs so single_eval_fused is never broken by a cross-partition mid-cycle spin-wait.
            uint64_t totalAcceptedMoves = 0;
            uint64_t totalMovedAtoms = 0;
            if (objParams.pgoLedger && objParams.fusedBarrier && ref.summary().negCutPairs > 0)
            {
                std::unordered_map<uint32_t, std::vector<uint32_t>> negConsumers;
                for (const auto &[na, da] : ref.negPairs())
                    negConsumers[na].push_back(da);
                for (const auto &[na, consumers] : negConsumers)
                {
                    if (ref.isPinned(na)) continue;
                    const uint32_t srcP = ref.assignment()[na];
                    if (srcP < isolated) continue;
                    uint32_t targetP = UINT32_MAX;
                    bool uniqueTarget = true;
                    for (uint32_t da : consumers)
                    {
                        const uint32_t cp = ref.assignment()[da];
                        if (targetP == UINT32_MAX) targetP = cp;
                        else if (targetP != cp) { uniqueTarget = false; break; }
                    }
                    if (uniqueTarget && targetP != UINT32_MAX && targetP >= isolated && targetP != srcP)
                    {
                        const std::vector<uint32_t> one{na};
                        ref.moveAtoms(one, srcP, targetP);
                        ++totalAcceptedMoves;
                        ++totalMovedAtoms;
                    }
                }
            }

            PhaseScores curPs = computePhaseScores(
                ref.summary().parts, ref.summary().bundledTotalWords, isolated, objParams,
                ref.summary().activeTotalWordUnits, ref.summary().negCutPairs);
            uint64_t coalescedMoves = 0;
            uint64_t valleyMoves = 0;
            uint64_t probedMoves = 0;

            const uint32_t nDem = m.demandCount();
            const bool bucketMode = (objParams.pgoLedger && objParams.fusedBarrier &&
                                     objParams.pgoBucketCount >= 2 && objParams.pgoBucketCount <= kMaxPgoBuckets &&
                                     m.demandBucketExp0.size() == static_cast<std::size_t>(nDem) * objParams.pgoBucketCount);
            const uint32_t nBuck = bucketMode ? objParams.pgoBucketCount : 0u;

            // Compute exact per-partition, per-bucket Schur-convex barrier sensitivity g[p][b] = d(envCombined)/d(L[p,b])
            std::array<std::array<double, kMaxPgoBuckets>, kMaxParts> bucketGrad{};
            std::array<double, kMaxParts> partGradSum{};
            std::array<uint8_t, kMaxParts> partTopInAnyBucket{};
            auto refreshBucketGradients = [&]() {
                if (!bucketMode) return;
                for (auto &row : bucketGrad) row.fill(0.0);
                partGradSum.fill(0.0);
                partTopInAnyBucket.fill(0u);
                const uint32_t ordN = kMaxParts - isolated;
                if (ordN == 0) return;

                double thetaWeightSum = 0.0;
                std::array<double, kMaxParts> thetaPow{};
                double tw = 1.0;
                for (uint32_t r = 0; r < ordN; ++r)
                {
                    thetaPow[r] = tw;
                    thetaWeightSum += tw;
                    tw *= objParams.theta;
                }
                if (thetaWeightSum <= 0.0) return;

                constexpr double kExpScale = 64.0;
                constexpr double kFlipScale = static_cast<double>(kFlipRateScale);
                const auto &parts = ref.summary().parts;
                std::array<double, kMaxParts> staticFloor{};
                for (uint32_t p = isolated; p < kMaxParts; ++p)
                {
                    const auto &pm = parts[p];
                    const double dpicBits = static_cast<double>(pm.dpicOperandBits + pm.dpicResultBits);
                    staticFloor[p] = objParams.alphaRaw * static_cast<double>(pm.staticFull)
                                   + objParams.bankedRowOps * static_cast<double>(pm.banked)
                                   + objParams.gammaDpic * dpicBits
                                   + objParams.pgoSendCommScale * (0.20 * static_cast<double>(pm.uniqueSentWords))
                                   + objParams.pgoRecvCommScale * (1.8 * static_cast<double>(pm.bundledRecvWords)
                                                                   + 0.20 * static_cast<double>(pm.unbundledRecvWords));
                }

                const uint32_t nWl = std::min<uint32_t>(kMaxPgoBuckets, std::max<uint32_t>(1u, objParams.pgoWorkloadCount));
                std::array<std::array<uint32_t, kMaxParts>, kMaxPgoBuckets> ranks{};
                std::array<double, kMaxPgoBuckets> wlW{}, wlEnv{}, wlMu{};
                double muAll = 0.0;
                std::array<std::pair<double, uint32_t>, kMaxParts> ordLoads{};
                for (uint32_t b = 0; b < nBuck; ++b)
                {
                    const double wb = objParams.pgoBucketWeights[b];
                    if (wb <= 0.0) continue;
                    double bSum = 0.0;
                    uint32_t k = 0;
                    for (uint32_t p = isolated; p < kMaxParts; ++p)
                    {
                        const auto &pm = parts[p];
                        const double lB = staticFloor[p]
                                        + (1.0 - objParams.alphaRaw) * (static_cast<double>(pm.bucketExp0[b]) / kExpScale)
                                        + objParams.pgoSendCommScale * (4.0 * static_cast<double>(pm.bucketActSentUnits[b]) / kFlipScale)
                                        + objParams.pgoRecvCommScale * (10.0 * static_cast<double>(pm.bucketActRecvUnits[b]) / kFlipScale);
                        ordLoads[k++] = {lB, p};
                        bSum += lB;
                    }
                    std::sort(ordLoads.begin(), ordLoads.begin() + ordN, [](const auto &x, const auto &y) {
                        if (x.first != y.first) return x.first > y.first;
                        return x.second < y.second;
                    });
                    double envB = 0.0;
                    for (uint32_t r = 0; r < ordN; ++r)
                    {
                        const uint32_t p = ordLoads[r].second;
                        ranks[b][p] = r;
                        envB += thetaPow[r] * ordLoads[r].first;
                        if (r < 3 && wb >= (0.25 / static_cast<double>(nBuck)))
                            partTopInAnyBucket[p] = 1u;
                    }
                    envB /= thetaWeightSum;
                    const double muB = bSum / static_cast<double>(ordN);
                    muAll += wb * muB;
                    const uint32_t wl = std::min<uint32_t>(nWl - 1u, objParams.pgoBucketWorkload[b]);
                    wlW[wl] += wb;
                    wlEnv[wl] += wb * envB;
                    wlMu[wl] += wb * muB;
                }

                uint32_t activeWls = 0;
                uint32_t worstWl = 0;
                double worstRatio = -1.0;
                for (uint32_t wl = 0; wl < nWl; ++wl)
                {
                    if (wlW[wl] > 1e-9 && wlMu[wl] > 1e-6)
                    {
                        ++activeWls;
                        const double ratio = (wlEnv[wl] / wlW[wl]) / (wlMu[wl] / wlW[wl]);
                        if (ratio > worstRatio)
                        {
                            worstRatio = ratio;
                            worstWl = wl;
                        }
                    }
                }
                const double mix = (activeWls >= 2) ? std::clamp(objParams.pgoWorkloadMinimaxMix, 0.0, 1.0) : 0.0;
                for (uint32_t b = 0; b < nBuck; ++b)
                {
                    const double wb = objParams.pgoBucketWeights[b];
                    if (wb <= 0.0) continue;
                    const uint32_t wl = std::min<uint32_t>(nWl - 1u, objParams.pgoBucketWorkload[b]);
                    double effWb = (1.0 - mix) * wb;
                    if (mix > 0.0 && wl == worstWl && wlW[wl] > 1e-9 && wlMu[wl] > 1e-6)
                    {
                        const double wMu = wlMu[wl] / wlW[wl];
                        effWb += mix * (muAll / wMu) * (wb / wlW[wl]);
                    }
                    for (uint32_t p = isolated; p < kMaxParts; ++p)
                    {
                        const double g = effWb * (thetaPow[ranks[b][p]] / thetaWeightSum);
                        bucketGrad[p][b] = g;
                        partGradSum[p] += g;
                    }
                }
            };

            for (uint32_t pass = 0; pass < lim.maxPasses; ++pass)
            {
                uint64_t passAccepted = 0;
                refreshBucketGradients();

                // Identify above-mean hot sources (> mu) and lower-quartile cool valleys (<= Q1)
                std::vector<uint32_t> ordParts;
                for (uint32_t p = isolated; p < kMaxParts; ++p) ordParts.push_back(p);
                std::sort(ordParts.begin(), ordParts.end(), [&](uint32_t a, uint32_t b) {
                    const double la = curPs.load0[a] + curPs.load1[a];
                    const double lb = curPs.load0[b] + curPs.load1[b];
                    return la > lb;
                });
                std::array<uint32_t, kMaxParts> rankCombined{};
                for (std::size_t r = 0; r < ordParts.size(); ++r)
                    rankCombined[ordParts[r]] = static_cast<uint32_t>(r);
                const double curMean = curPs.sumAll / std::max<std::size_t>(1, ordParts.size());
                const std::size_t quartileCount = std::max<std::size_t>(1, (ordParts.size() + 3) / 4);
                const std::size_t octileCount = std::max<std::size_t>(1, (ordParts.size() + 7) / 8);
                std::vector<uint8_t> isHot(kMaxParts, 0u);
                if (bucketMode)
                {
                    const double avgGrad = 1.0 / std::max<std::size_t>(1, ordParts.size());
                    for (uint32_t p : ordParts)
                    {
                        if (partGradSum[p] >= 0.80 * avgGrad || partTopInAnyBucket[p] != 0 ||
                            (curPs.load0[p] + curPs.load1[p]) > curMean)
                        {
                            isHot[p] = 1u;
                        }
                    }
                }
                else
                {
                    for (uint32_t p : ordParts)
                        if (curPs.load0[p] + curPs.load1[p] > curMean) isHot[p] = 1u;
                    if (objParams.fusedBarrier)
                    {
                        for (std::size_t i = 0; i < octileCount; ++i)
                            isHot[ordParts[i]] = 1u;
                    }
                    else
                    {
                        // Also ensure top octile on Phase 0 and Phase 1 individually are marked hot
                        auto by0 = ordParts, by1 = ordParts;
                        std::sort(by0.begin(), by0.end(), [&](uint32_t a, uint32_t b) { return curPs.load0[a] > curPs.load0[b]; });
                        std::sort(by1.begin(), by1.end(), [&](uint32_t a, uint32_t b) { return curPs.load1[a] > curPs.load1[b]; });
                        for (std::size_t i = 0; i < octileCount; ++i)
                        {
                            isHot[by0[i]] = 1u;
                            isHot[by1[i]] = 1u;
                        }
                    }
                }
                std::vector<uint8_t> isValley(kMaxParts, 0u);
                if (!m.pgoCalibrated)
                {
                    for (std::size_t i = 0; i < quartileCount; ++i)
                    {
                        const uint32_t vp = ordParts[ordParts.size() - 1 - i];
                        if (ref.summary().parts[vp].staticFull <= initQ3Static)
                            isValley[vp] = 1u;
                    }
                }
                else if (bucketMode)
                {
                    // In POSTCUT4 bucketed barrier mode, any ordinary partition within the .text hugepage
                    // ceiling (capStatic) and scalar ceiling can absorb phase-complementary bursts!
                    const double bucketScalarCap = std::max(dstCeiling, 1.12 * curMean);
                    for (uint32_t vp : ordParts)
                    {
                        if (ref.summary().parts[vp].staticFull <= capStatic &&
                            (curPs.load0[vp] + curPs.load1[vp]) <= bucketScalarCap)
                        {
                            isValley[vp] = 1u;
                        }
                    }
                }
                else
                {
                    // With PGO-calibrated dynamic load (rho > 0.90), any below-mean partition within
                    // the .text 2 MiB hugepage ceiling (capStatic) has genuine dynamic headroom.
                    for (uint32_t vp : ordParts)
                    {
                        if ((curPs.load0[vp] + curPs.load1[vp]) < 0.96 * curMean &&
                            ref.summary().parts[vp].staticFull <= capStatic)
                        {
                            isValley[vp] = 1u;
                        }
                    }
                }

                struct SliceCand
                {
                    uint32_t demand = 0;
                    uint32_t src = 0;
                    bool sharedElsewhere = false;
                    uint64_t sliceDpicBits = 0;
                    double priority = 0.0;
                    std::vector<uint32_t> atoms;
                };
                std::vector<SliceCand> cands;
                cands.reserve(8192);

                for (uint32_t d = 0; d < nDem; ++d)
                {
                    const uint64_t totExp = ref.demandTotalExp(d);
                    const auto dspan = m.demandSpan(d);
                    bool hasDpic = false;
                    for (uint32_t a : dspan)
                        if (m.atomDpicCalls[a] > 0) { hasDpic = true; break; }
                    if (!hasDpic && totExp < 64 * 16) continue; // skip tiny trivial demands (< 16 ops)
                    const uint32_t *dBuckExp = bucketMode
                                                   ? (m.demandBucketExp0.data() + static_cast<std::size_t>(d) * nBuck)
                                                   : nullptr;
                    for (uint32_t p = isolated; p < kMaxParts; ++p)
                    {
                        if (!isHot[p]) continue;
                        const uint32_t occ = ref.demOcc(d, p);
                        if (occ == 0 || occ > lim.maxSlice) continue;
                        const bool isShared = (occ < dspan.size());
                        std::vector<uint32_t> slice;
                        slice.reserve(occ);
                        bool anyPinned = false;
                        uint64_t sliceDpicBits = 0;
                        for (uint32_t a : dspan)
                        {
                            if (ref.assignment()[a] == p)
                            {
                                if (ref.isPinned(a)) { anyPinned = true; break; }
                                slice.push_back(a);
                                sliceDpicBits += m.atomDpicOperandBits[a] + m.atomDpicResultBits[a];
                            }
                        }
                        if (anyPinned || slice.empty()) continue;
                        double prio = 0.0;
                        if (bucketMode && dBuckExp != nullptr)
                        {
                            const double dpicConst = 64.0 * objParams.gammaDpic * static_cast<double>(sliceDpicBits);
                            double gradDot = 0.0;
                            for (uint32_t b = 0; b < nBuck; ++b)
                                gradDot += bucketGrad[p][b] * (static_cast<double>(dBuckExp[b]) + dpicConst);
                            prio = (gradDot / static_cast<double>(slice.size())) * (isShared ? 3.0 : 1.0);
                        }
                        else
                        {
                            const double effExp = static_cast<double>(totExp)
                                                + 64.0 * objParams.gammaDpic * static_cast<double>(sliceDpicBits);
                            const double srcRankWeight = objParams.fusedBarrier
                                ? std::pow(objParams.theta, static_cast<double>(rankCombined[p]))
                                : 1.0;
                            prio = (effExp / static_cast<double>(slice.size()))
                                 * (isShared ? 3.0 : 1.0)
                                 * srcRankWeight;
                        }
                        if (prio <= 0.0) continue;
                        cands.push_back({d, p, isShared, sliceDpicBits, prio, std::move(slice)});
                    }
                }

                std::sort(cands.begin(), cands.end(), [](const SliceCand &a, const SliceCand &b) {
                    if (a.priority != b.priority) return a.priority > b.priority;
                    return a.demand < b.demand;
                });

                // Deduplicate identical (src, atoms) slices while keeping top 3600 candidates per pass
                struct SliceHash
                {
                    std::size_t operator()(const std::vector<uint32_t> &v) const noexcept
                    {
                        std::size_t h = v.size();
                        for (uint32_t x : v) h ^= std::size_t(x) + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
                        return h;
                    }
                };
                std::unordered_set<std::vector<uint32_t>, SliceHash> seenSlices;
                seenSlices.reserve(4096);

                uint32_t evaluatedGroups = 0;
                for (const auto &c : cands)
                {
                    if (evaluatedGroups >= 3600) break;
                    // Verify all atoms in slice still reside in c.src
                    bool stillInSrc = true;
                    for (uint32_t a : c.atoms)
                        if (ref.assignment()[a] != c.src) { stillInSrc = false; break; }
                    if (!stillInSrc) continue;
                    if (!seenSlices.insert(c.atoms).second) continue;
                    ++evaluatedGroups;

                    const double srcLoad = curPs.load0[c.src] + curPs.load1[c.src];

                    // Build candidate destinations (up to 7)
                    std::array<uint32_t, 8> dstList{};
                    uint32_t nDst = 0;
                    if (bucketMode)
                    {
                        const uint32_t *dBuckExp = m.demandBucketExp0.data() + static_cast<std::size_t>(c.demand) * nBuck;
                        const double dpicConst = 64.0 * objParams.gammaDpic * static_cast<double>(c.sliceDpicBits);
                        std::array<double, kMaxParts> compGain{};
                        compGain.fill(-1e30);
                        for (uint32_t t = isolated; t < kMaxParts; ++t)
                        {
                            if (t == c.src) continue;
                            double gDiff = 0.0;
                            for (uint32_t b = 0; b < nBuck; ++b)
                            {
                                gDiff += (bucketGrad[c.src][b] - bucketGrad[t][b]) *
                                         (static_cast<double>(dBuckExp[b]) + dpicConst);
                            }
                            compGain[t] = gDiff;
                        }

                        auto pushUniqueDst = [&](uint32_t t) {
                            if (t < isolated || t >= kMaxParts || t == c.src || nDst >= 7) return;
                            for (uint32_t k = 0; k < nDst; ++k) if (dstList[k] == t) return;
                            dstList[nDst++] = t;
                        };

                        // 1) Coalescing sharers (zero extra compute added to t!)
                        if (c.sharedElsewhere)
                        {
                            std::vector<uint32_t> sharers;
                            for (uint32_t t = isolated; t < kMaxParts; ++t)
                            {
                                if (t != c.src && ref.demOcc(c.demand, t) > 0 &&
                                    ref.summary().parts[t].staticFull <= capStatic)
                                {
                                    sharers.push_back(t);
                                }
                            }
                            std::sort(sharers.begin(), sharers.end(), [&](uint32_t x, uint32_t y) {
                                return compGain[x] > compGain[y];
                            });
                            for (uint32_t t : sharers)
                            {
                                pushUniqueDst(t);
                                if (nDst >= 3) break;
                            }
                        }

                        // 2) State-connected phase-complementary partitions
                        std::array<uint32_t, kMaxParts> valConn{};
                        for (uint32_t a : c.atoms)
                        {
                            for (uint32_t v : ref.atomValues(a))
                            {
                                const auto &ve = m.values[v];
                                if (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                    ++valConn[ref.assignment()[ve.writerAtom]];
                                const auto rspan = m.valueReaders(v);
                                if (rspan.size() <= 8)
                                    for (uint32_t r : rspan) ++valConn[ref.assignment()[r]];
                            }
                        }
                        std::vector<uint32_t> connParts;
                        for (uint32_t t = isolated; t < kMaxParts; ++t)
                        {
                            if (t != c.src && isValley[t] != 0 && valConn[t] > 0 && compGain[t] > 0.0)
                                connParts.push_back(t);
                        }
                        std::sort(connParts.begin(), connParts.end(), [&](uint32_t x, uint32_t y) {
                            const double sx = compGain[x] * (1.0 + 0.15 * static_cast<double>(std::min<uint32_t>(valConn[x], 8u)));
                            const double sy = compGain[y] * (1.0 + 0.15 * static_cast<double>(std::min<uint32_t>(valConn[y], 8u)));
                            return sx > sy;
                        });
                        for (uint32_t t : connParts)
                        {
                            pushUniqueDst(t);
                            if (nDst >= 5) break;
                        }

                        // 3) Top phase-complementary destinations across all ordinary partitions
                        std::vector<uint32_t> bestComp;
                        for (uint32_t t = isolated; t < kMaxParts; ++t)
                        {
                            if (t != c.src && isValley[t] != 0 && compGain[t] > 0.0)
                                bestComp.push_back(t);
                        }
                        std::sort(bestComp.begin(), bestComp.end(), [&](uint32_t x, uint32_t y) {
                            return compGain[x] > compGain[y];
                        });
                        for (uint32_t t : bestComp)
                        {
                            pushUniqueDst(t);
                            if (nDst >= 7) break;
                        }
                    }
                    else
                    {
                        auto addDst = [&](uint32_t t, bool allowCloseSharer = false) {
                            if (t < isolated || t >= kMaxParts || t == c.src || nDst >= 7) return;
                            if (isHot[t]) return;
                            if (!allowCloseSharer && !isValley[t]) return;
                            if (curPs.load0[t] + curPs.load1[t] >= srcLoad) return;
                            for (uint32_t k = 0; k < nDst; ++k) if (dstList[k] == t) return;
                            dstList[nDst++] = t;
                        };

                        // 1) Partitions already sharing demand c.demand (zero extra cone replication!)
                        if (c.sharedElsewhere)
                        {
                            std::vector<std::pair<uint32_t, uint32_t>> sharers;
                            for (uint32_t t = isolated; t < kMaxParts; ++t)
                            {
                                if (t != c.src && ref.demOcc(c.demand, t) > 0)
                                    sharers.push_back({ref.demOcc(c.demand, t), t});
                            }
                            std::sort(sharers.begin(), sharers.end(), [&](const auto &x, const auto &y) {
                                const double lx = curPs.load0[x.second] + curPs.load1[x.second];
                                const double ly = curPs.load0[y.second] + curPs.load1[y.second];
                                return lx < ly;
                            });
                            for (const auto &[cnt, t] : sharers)
                            {
                                addDst(t, true);
                                if (nDst >= 4) break;
                            }
                        }

                        // 2) Cooler partitions connected via state values (co-locating writer & reader!)
                        {
                            std::array<uint32_t, kMaxParts> valConn{};
                            for (uint32_t a : c.atoms)
                            {
                                for (uint32_t v : ref.atomValues(a))
                                {
                                    const auto &ve = m.values[v];
                                    if (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                        ++valConn[ref.assignment()[ve.writerAtom]];
                                    const auto rspan = m.valueReaders(v);
                                    if (rspan.size() <= 8)
                                        for (uint32_t r : rspan) ++valConn[ref.assignment()[r]];
                                }
                            }
                            std::vector<uint32_t> connParts;
                            for (uint32_t t = isolated; t < kMaxParts; ++t)
                                if (t != c.src && valConn[t] > 0) connParts.push_back(t);
                            std::sort(connParts.begin(), connParts.end(), [&](uint32_t x, uint32_t y) {
                                if (valConn[x] != valConn[y]) return valConn[x] > valConn[y];
                                return (curPs.load0[x] + curPs.load1[x]) < (curPs.load0[y] + curPs.load1[y]);
                            });
                            for (uint32_t t : connParts)
                            {
                                addDst(t);
                                if (nDst >= 5) break;
                            }
                        }

                        // 3) Coolest valley partitions overall
                        for (auto it = ordParts.rbegin(); it != ordParts.rend() && nDst < 7; ++it)
                            addDst(*it);
                    }

                    if (nDst == 0) continue;

                    uint32_t bestDst = UINT32_MAX;
                    PhaseScores bestPs = curPs;
                    bool bestWasCoalesce = false;
                    const double bucketScalarCeiling = std::max(dstCeiling, 1.12 * curMean);

                    for (uint32_t k = 0; k < nDst; ++k)
                    {
                        const uint32_t dst = dstList[k];
                        // Stateful DPI calls cannot be deduplicated across partitions; never treat DPI slices as coalescing!
                        const bool isCoalesce = (ref.demOcc(c.demand, dst) > 0) && (c.sliceDpicBits == 0);
                        const uint64_t curNegCutPairs = ref.summary().negCutPairs;
                        ++probedMoves;
                        ref.moveAtoms(c.atoms, c.src, dst);

                        const auto &sAfter = ref.summary();
                        const auto &pSrcA = sAfter.parts[c.src];
                        const auto &pDstA = sAfter.parts[dst];
                        const uint64_t moveStaticCap = (isCoalesce || m.pgoCalibrated) ? capStatic : initQ3Static;
                        const bool activeCommOk =
                            !m.pgoCalibrated || (sAfter.activeTotalWordUnits <= maxActiveCommWordUnits);
                        const bool negCutOk =
                            !(objParams.pgoLedger && objParams.fusedBarrier) || (sAfter.negCutPairs <= curNegCutPairs);
                        const bool withinCaps =
                            (isCoalesce || isValley[dst] != 0) &&
                            activeCommOk &&
                            negCutOk &&
                            (sAfter.unbundledTotalWords <= maxTotalCommWords) &&
                            (sAfter.bundledTotalWords <= maxBundledCommWords) &&
                            (pSrcA.unbundledSentWords <= capSent) &&
                            (pDstA.unbundledSentWords <= capSent) &&
                            (pSrcA.unbundledRecvWords <= capRecv) &&
                            (pDstA.unbundledRecvWords <= capRecv) &&
                            (pDstA.staticFull <= moveStaticCap);

                        if (withinCaps)
                        {
                            const auto candPs = computePhaseScores(
                                sAfter.parts, sAfter.bundledTotalWords, isolated, objParams,
                                sAfter.activeTotalWordUnits, sAfter.negCutPairs);
                            const double dstComb = candPs.load0[dst] + candPs.load1[dst];
                            const bool envAndPeakOk = bucketMode
                                ? (candPs.envCombined <= curPs.envCombined + 1e-6 &&
                                   (isCoalesce || dstComb <= bucketScalarCeiling))
                                : (objParams.fusedBarrier
                                    ? (candPs.envCombined <= curPs.envCombined + 1e-6 &&
                                       dstComb < curPs.maxCombined &&
                                       dstComb <= dstCeiling)
                                    : ((candPs.env0 + candPs.env1) <= (curPs.env0 + curPs.env1) + 1e-6 &&
                                       candPs.load0[dst] < curPs.max0 &&
                                       candPs.load1[dst] < curPs.max1 &&
                                       dstComb < curPs.maxCombined &&
                                       dstComb <= dstCeiling));
                            if (candPs.objective + 1e-3 < bestPs.objective && envAndPeakOk)
                            {
                                bestPs = candPs;
                                bestDst = dst;
                                bestWasCoalesce = isCoalesce;
                            }
                        }
                        ref.moveAtoms(c.atoms, dst, c.src);
                    }

                    if (bestDst != UINT32_MAX)
                    {
                        ref.moveAtoms(c.atoms, c.src, bestDst);
                        curPs = bestPs;
                        ++passAccepted;
                        ++totalAcceptedMoves;
                        totalMovedAtoms += c.atoms.size();
                        if (bestWasCoalesce) ++coalescedMoves;
                        else ++valleyMoves;
                        if (bucketMode && (passAccepted % 32u) == 0u)
                            refreshBucketGradients();
                    }
                }

                std::cout << "REFINE_PASS pass=" << (pass + 1)
                          << " accepted=" << passAccepted
                          << " max0=" << curPs.max0 << "(P" << curPs.maxPart0 << ")"
                          << " max1=" << curPs.max1 << "(P" << curPs.maxPart1 << ")"
                          << " maxComb=" << curPs.maxCombined << "(P" << curPs.maxPartCombined << ")"
                          << " env_comb=" << curPs.envCombined
                          << " env_sum=" << (curPs.env0 + curPs.env1)
                          << " sum_all=" << curPs.sumAll
                          << " unbundled_words=" << ref.summary().unbundledTotalWords << std::endl;
                if (passAccepted < 3) break;
            }

            // Mathematical exactness assertion: verify IncrementalRefiner state matches full scratch evaluation!
            const auto afterExact = evaluateFull(m, ref.assignment(), isolated);
            if (afterExact.unbundledTotalWords != ref.summary().unbundledTotalWords ||
                afterExact.bundledTotalWords != ref.summary().bundledTotalWords ||
                afterExact.activeTotalWordUnits != ref.summary().activeTotalWordUnits ||
                afterExact.negCutPairs != ref.summary().negCutPairs)
                throw std::runtime_error("incremental vs full total words/negCutPairs mismatch");
            for (uint32_t p = 0; p < kMaxParts; ++p)
            {
                const auto &ea = afterExact.parts[p];
                const auto &ia = ref.summary().parts[p];
                if (ea.exp0 != ia.exp0 || ea.exp1 != ia.exp1 || ea.raw0 != ia.raw0 || ea.raw1 != ia.raw1 ||
                    ea.staticFull != ia.staticFull || ea.unbundledSentWords != ia.unbundledSentWords ||
                    ea.unbundledRecvWords != ia.unbundledRecvWords ||
                    ea.bundledSentWords != ia.bundledSentWords || ea.bundledRecvWords != ia.bundledRecvWords ||
                    ea.uniqueSentWords != ia.uniqueSentWords ||
                    ea.activeSentWordUnits != ia.activeSentWordUnits || ea.activeRecvWordUnits != ia.activeRecvWordUnits ||
                    ea.bucketExp0 != ia.bucketExp0 ||
                    ea.bucketActSentUnits != ia.bucketActSentUnits ||
                    ea.bucketActRecvUnits != ia.bucketActRecvUnits)
                {
                    throw std::runtime_error("incremental vs full partition mismatch on part " + std::to_string(p));
                }
            }

            const auto afterBundled = computeBundledExposure(commEval, ref.assignment(), maxBundleBits);
            const auto afterPs = computePhaseScores(
                afterExact.parts, afterExact.bundledTotalWords, isolated, objParams,
                afterExact.activeTotalWordUnits, afterExact.negCutPairs);

            uint64_t changedAtoms = 0;
            std::array<uint8_t, kMaxParts> touchedParts{};
            for (uint32_t a = 0; a < m.atomCount; ++a)
            {
                if (initAssign[a] != ref.assignment()[a])
                {
                    ++changedAtoms;
                    touchedParts[initAssign[a]] = 1u;
                    touchedParts[ref.assignment()[a]] = 1u;
                }
            }
            uint32_t touchedPartCount = 0;
            for (uint8_t x : touchedParts) touchedPartCount += x;

            writeAssignmentFile(outPath, ref.assignment());
            std::filesystem::create_directories(repPath.parent_path());
            std::ofstream os(repPath, std::ios::trunc);
            const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - tStart).count();
            os << std::fixed << std::setprecision(4);
            os << "{\n";
            os << "  \"fused_barrier\": " << (objParams.fusedBarrier ? "true" : "false") << ",\n";
            os << "  \"elapsed_s\": " << sec << ",\n";
            os << "  \"probed_moves\": " << probedMoves << ",\n";
            os << "  \"accepted_moves\": " << totalAcceptedMoves << ",\n";
            os << "  \"coalesced_moves\": " << coalescedMoves << ",\n";
            os << "  \"valley_moves\": " << valleyMoves << ",\n";
            os << "  \"changed_atoms\": " << changedAtoms << ",\n";
            os << "  \"touched_partitions\": " << touchedPartCount << ",\n";
            os << "  \"before\": ";
            writeSummaryJson(os, beforeSum, beforePs, beforeBundled, isolated);
            os << ",\n  \"after\": ";
            writeSummaryJson(os, afterExact, afterPs, afterBundled, isolated);
            os << "\n}\n";

            std::cout << "REFINE_DONE elapsed_s=" << sec
                      << " probed=" << probedMoves
                      << " accepted=" << totalAcceptedMoves
                      << " (coalesce=" << coalescedMoves << ", valley=" << valleyMoves << ")"
                      << " changed_atoms=" << changedAtoms
                      << " touched_parts=" << touchedPartCount
                      << " bundled_words=" << beforeBundled.words << "->" << afterBundled.words
                      << " max0=" << beforePs.max0 << "->" << afterPs.max0
                      << " max1=" << beforePs.max1 << "->" << afterPs.max1
                      << " maxComb=" << beforePs.maxCombined << "->" << afterPs.maxCombined
                      << " envComb=" << beforePs.envCombined << "->" << afterPs.envCombined
                      << std::endl;
            return 0;
        }

        throw std::runtime_error("unknown mode: " + std::string(mode));
    }
    catch (const std::exception &e)
    {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
