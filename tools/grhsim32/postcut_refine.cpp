// Fast deterministic post-cut materialized seed selector and local refiner.
// Uses only static IR / post-cut materialized structure; zero runtime traces or symbol names.
#include "postcut_model.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <mutex>
#include <numeric>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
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
        lim.maxPasses = 14;
        // Close the [33..999] slice-granularity dead zone below kMinContractClusterAtoms (1000) in reweight-hgr
        // so cohesive medium-sized register arrays/queues can relocate cleanly out of overloaded partitions.
        lim.maxSlice = 1000;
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

// Open-addressing flat hash map for (ownerPart << 32 | rmask) -> total transferred bits.
// Empty sentinel UINT64_MAX is never a valid key since ownerPart < 32.
class FlatU64Map
{
public:
    static constexpr uint64_t kEmpty = ~uint64_t{0};

    explicit FlatU64Map(std::size_t initialCap = 32768)
    {
        std::size_t cap = 16;
        while (cap < initialCap) cap <<= 1;
        keys_.assign(cap, kEmpty);
        vals_.assign(cap, 0ULL);
        mask_ = cap - 1;
    }

    uint64_t findOrZero(uint64_t key) const noexcept
    {
        std::size_t idx = hashKey(key) & mask_;
        while (true)
        {
            const uint64_t k = keys_[idx];
            if (k == key) return vals_[idx];
            if (k == kEmpty) return 0ULL;
            idx = (idx + 1) & mask_;
        }
    }

    void add(uint64_t key, uint64_t delta)
    {
        if ((size_ + 1) * 10 >= keys_.size() * 6) rehash(keys_.size() << 1);
        std::size_t idx = hashKey(key) & mask_;
        while (true)
        {
            const uint64_t k = keys_[idx];
            if (k == key) { vals_[idx] += delta; return; }
            if (k == kEmpty) { keys_[idx] = key; vals_[idx] = delta; ++size_; return; }
            idx = (idx + 1) & mask_;
        }
    }

    void set(uint64_t key, uint64_t val)
    {
        if ((size_ + 1) * 10 >= keys_.size() * 6) rehash(keys_.size() << 1);
        std::size_t idx = hashKey(key) & mask_;
        while (true)
        {
            const uint64_t k = keys_[idx];
            if (k == key) { vals_[idx] = val; return; }
            if (k == kEmpty) { keys_[idx] = key; vals_[idx] = val; ++size_; return; }
            idx = (idx + 1) & mask_;
        }
    }

private:
    static uint64_t hashKey(uint64_t x) noexcept
    {
        x ^= x >> 33;
        x *= 0xff51afd7ed558ccdULL;
        x ^= x >> 33;
        return x;
    }

    void rehash(std::size_t newCap)
    {
        std::vector<uint64_t> oldKeys = std::move(keys_);
        std::vector<uint64_t> oldVals = std::move(vals_);
        keys_.assign(newCap, kEmpty);
        vals_.assign(newCap, 0ULL);
        mask_ = newCap - 1;
        size_ = 0;
        for (std::size_t i = 0; i < oldKeys.size(); ++i)
        {
            if (oldKeys[i] == kEmpty) continue;
            std::size_t idx = hashKey(oldKeys[i]) & mask_;
            while (keys_[idx] != kEmpty) idx = (idx + 1) & mask_;
            keys_[idx] = oldKeys[i];
            vals_[idx] = oldVals[i];
            ++size_;
        }
    }

    std::vector<uint64_t> keys_;
    std::vector<uint64_t> vals_;
    std::size_t mask_ = 0;
    std::size_t size_ = 0;
};

// Immutable reverse-CSR topology built ONCE per ModelData and shared read-only across all refine threads.
// Indexes values through canonical deduplicated reader sets (23x smaller & faster on split high-fanout cones).
struct RefinerTopology
{
    const ModelData &m;
    std::vector<uint32_t> localValRsId;
    std::vector<uint32_t> localRsOffsets;
    std::vector<uint32_t> localRsAtoms;
    const std::vector<uint32_t> *valRsIdPtr = nullptr;
    const std::vector<uint32_t> *rsOffsetsPtr = nullptr;
    const std::vector<uint32_t> *rsAtomsPtr = nullptr;
    uint32_t nRs = 0;

    std::vector<uint8_t> hardPinnedAtom;
    std::vector<uint8_t> basePinnedAtom;
    std::vector<uint32_t> atomDemOffsets, atomDemIds;
    std::vector<uint32_t> ownSize;
    std::vector<uint32_t> atomOwnOffsets, atomOwnIds;
    std::vector<uint64_t> demandTotalExp;
    std::vector<uint32_t> demCondOffsets, demCondIds;
    std::vector<uint32_t> ownCondOffsets, ownCondIds;
    std::vector<uint32_t> atomWriteValOffsets, atomWriteValIds;
    std::vector<uint8_t> valWriterInReaders;
    std::vector<uint32_t> atomRsOffsets, atomRsIds;
    std::vector<uint32_t> rsValOffsets, rsValIds;
    std::vector<uint32_t> rsSize;
    std::vector<std::pair<uint32_t, uint32_t>> negPairs;
    std::vector<uint32_t> atomNegPairOffsets, atomNegPairIds;

    explicit RefinerTopology(const ModelData &model) : m(model)
    {
        const uint32_t nAtoms = m.atomCount;
        const uint32_t nDem = m.demandCount();
        const uint32_t nOwn = m.ownerSetCount();
        const uint32_t nCond = static_cast<uint32_t>(m.condItems.size());
        const uint32_t nVal = m.valueCount();

        if (m.hasCanonicalReaderSets())
        {
            valRsIdPtr = &m.valueReaderSetId;
            rsOffsetsPtr = &m.readerSetOffsets;
            rsAtomsPtr = &m.readerSetAtoms;
        }
        else
        {
            m.buildCanonicalReaderSets(localValRsId, localRsOffsets, localRsAtoms);
            valRsIdPtr = &localValRsId;
            rsOffsetsPtr = &localRsOffsets;
            rsAtomsPtr = &localRsAtoms;
        }
        nRs = rsOffsetsPtr->empty() ? 0u : static_cast<uint32_t>(rsOffsetsPtr->size() - 1);

        // Assignment-independent pins:
        //   hardPinnedAtom: inferred read-only storage (must not move because infPart_ is static)
        //   basePinnedAtom: hardPinnedAtom + negedge/derived-clock owners/consumers (pinned during greedy balance
        //                   passes after initial negCutPairs connected-component repair co-locates them)
        hardPinnedAtom.assign(nAtoms, 0u);
        for (const auto &inf : m.inferredOwners)
            for (const auto &ua : inf.userAtoms)
                for (uint32_t a : ua) hardPinnedAtom[a] = 1u;
        basePinnedAtom = hardPinnedAtom;
        for (const auto &ci : m.condItems)
        {
            if (ci.negOwnerSet != 0)
            {
                for (uint32_t a : m.ownerSpan(ci.negOwnerSet)) basePinnedAtom[a] = 1u;
                for (uint32_t a : m.demandSpan(ci.demandId)) basePinnedAtom[a] = 1u;
            }
        }

        // Atom -> demands
        std::vector<uint32_t> degDem(nAtoms, 0u);
        for (uint32_t d = 0; d < nDem; ++d)
            for (uint32_t a : m.demandSpan(d)) ++degDem[a];
        atomDemOffsets.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a) atomDemOffsets[a + 1] = atomDemOffsets[a] + degDem[a];
        atomDemIds.resize(atomDemOffsets[nAtoms]);
        std::fill(degDem.begin(), degDem.end(), 0u);
        for (uint32_t d = 0; d < nDem; ++d)
            for (uint32_t a : m.demandSpan(d))
                atomDemIds[atomDemOffsets[a] + degDem[a]++] = d;

        // Atom -> ownerSets
        std::vector<uint32_t> degOwn(nAtoms, 0u);
        ownSize.assign(nOwn, 0u);
        for (uint32_t s = 1; s < nOwn; ++s)
        {
            const auto sp = m.ownerSpan(s);
            ownSize[s] = static_cast<uint32_t>(sp.size());
            for (uint32_t a : sp) ++degOwn[a];
        }
        atomOwnOffsets.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a) atomOwnOffsets[a + 1] = atomOwnOffsets[a] + degOwn[a];
        atomOwnIds.resize(atomOwnOffsets[nAtoms]);
        std::fill(degOwn.begin(), degOwn.end(), 0u);
        for (uint32_t s = 1; s < nOwn; ++s)
            for (uint32_t a : m.ownerSpan(s))
                atomOwnIds[atomOwnOffsets[a] + degOwn[a]++] = s;

        // Demand/OwnerSet -> condItems
        std::vector<uint32_t> demCondDeg(nDem, 0u), ownCondDeg(nOwn, 0u);
        demandTotalExp.assign(nDem, 0ULL);
        for (uint32_t d = 0; d < nDem; ++d)
            demandTotalExp[d] = m.demandFixedExp0[d] + m.demandFixedExp1[d];
        for (uint32_t ci = 0; ci < nCond; ++ci)
        {
            const auto &item = m.condItems[ci];
            ++demCondDeg[item.demandId];
            demandTotalExp[item.demandId] += item.expWork;
            if (item.posOwnerSet != 0) ++ownCondDeg[item.posOwnerSet];
            if (item.negOwnerSet != 0 && item.negOwnerSet != item.posOwnerSet) ++ownCondDeg[item.negOwnerSet];
        }
        demCondOffsets.resize(nDem + 1, 0u);
        for (uint32_t d = 0; d < nDem; ++d) demCondOffsets[d + 1] = demCondOffsets[d] + demCondDeg[d];
        demCondIds.resize(demCondOffsets[nDem]);
        std::fill(demCondDeg.begin(), demCondDeg.end(), 0u);

        ownCondOffsets.resize(nOwn + 1, 0u);
        for (uint32_t s = 0; s < nOwn; ++s) ownCondOffsets[s + 1] = ownCondOffsets[s] + ownCondDeg[s];
        ownCondIds.resize(ownCondOffsets[nOwn]);
        std::fill(ownCondDeg.begin(), ownCondDeg.end(), 0u);

        for (uint32_t ci = 0; ci < nCond; ++ci)
        {
            const auto &item = m.condItems[ci];
            demCondIds[demCondOffsets[item.demandId] + demCondDeg[item.demandId]++] = ci;
            if (item.posOwnerSet != 0)
                ownCondIds[ownCondOffsets[item.posOwnerSet] + ownCondDeg[item.posOwnerSet]++] = ci;
            if (item.negOwnerSet != 0 && item.negOwnerSet != item.posOwnerSet)
                ownCondIds[ownCondOffsets[item.negOwnerSet] + ownCondDeg[item.negOwnerSet]++] = ci;
        }

        // Atom -> written values, ReaderSet -> values, Atom -> canonical readerSets
        std::vector<uint32_t> degWrite(nAtoms, 0u);
        std::vector<uint32_t> degRsVal(nRs, 0u);
        valWriterInReaders.assign(nVal, 0u);
        for (uint32_t v = 0; v < nVal; ++v)
        {
            const auto &ve = m.values[v];
            const uint32_t s = (*valRsIdPtr)[v];
            ++degRsVal[s];
            if (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
            {
                ++degWrite[ve.writerAtom];
                const auto rspan = rsSpan(s);
                if (std::binary_search(rspan.begin(), rspan.end(), ve.writerAtom))
                    valWriterInReaders[v] = 1u;
            }
        }
        atomWriteValOffsets.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a) atomWriteValOffsets[a + 1] = atomWriteValOffsets[a] + degWrite[a];
        atomWriteValIds.resize(atomWriteValOffsets[nAtoms]);
        std::fill(degWrite.begin(), degWrite.end(), 0u);

        rsValOffsets.resize(nRs + 1, 0u);
        for (uint32_t s = 0; s < nRs; ++s) rsValOffsets[s + 1] = rsValOffsets[s] + degRsVal[s];
        rsValIds.resize(rsValOffsets[nRs]);
        std::fill(degRsVal.begin(), degRsVal.end(), 0u);

        for (uint32_t v = 0; v < nVal; ++v)
        {
            const auto &ve = m.values[v];
            const uint32_t s = (*valRsIdPtr)[v];
            rsValIds[rsValOffsets[s] + degRsVal[s]++] = v;
            if (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                atomWriteValIds[atomWriteValOffsets[ve.writerAtom] + degWrite[ve.writerAtom]++] = v;
        }

        std::vector<uint32_t> degAtomRs(nAtoms, 0u);
        rsSize.assign(nRs, 0u);
        for (uint32_t s = 0; s < nRs; ++s)
        {
            const auto sp = rsSpan(s);
            rsSize[s] = static_cast<uint32_t>(sp.size());
            for (uint32_t r : sp) ++degAtomRs[r];
        }
        atomRsOffsets.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a) atomRsOffsets[a + 1] = atomRsOffsets[a] + degAtomRs[a];
        atomRsIds.resize(atomRsOffsets[nAtoms]);
        std::fill(degAtomRs.begin(), degAtomRs.end(), 0u);
        for (uint32_t s = 0; s < nRs; ++s)
        {
            for (uint32_t r : rsSpan(s))
                atomRsIds[atomRsOffsets[r] + degAtomRs[r]++] = s;
        }

        // Negedge owner-consumer pairs
        negPairs = collectNegOwnerConsumerPairs(m);
        std::vector<uint32_t> degNeg(nAtoms, 0u);
        for (const auto &[na, da] : negPairs)
        {
            ++degNeg[na];
            ++degNeg[da];
        }
        atomNegPairOffsets.resize(nAtoms + 1, 0u);
        for (uint32_t a = 0; a < nAtoms; ++a) atomNegPairOffsets[a + 1] = atomNegPairOffsets[a] + degNeg[a];
        atomNegPairIds.resize(atomNegPairOffsets[nAtoms]);
        std::fill(degNeg.begin(), degNeg.end(), 0u);
        for (uint32_t pi = 0; pi < static_cast<uint32_t>(negPairs.size()); ++pi)
        {
            const auto [na, da] = negPairs[pi];
            atomNegPairIds[atomNegPairOffsets[na] + degNeg[na]++] = pi;
            atomNegPairIds[atomNegPairOffsets[da] + degNeg[da]++] = pi;
        }
    }

    uint32_t valRsId(uint32_t v) const noexcept { return (*valRsIdPtr)[v]; }
    std::span<const uint32_t> rsSpan(uint32_t s) const noexcept
    {
        const uint32_t off = (*rsOffsetsPtr)[s];
        return {rsAtomsPtr->data() + off, (*rsOffsetsPtr)[s + 1] - off};
    }
    std::span<const uint32_t> rsValSpan(uint32_t s) const noexcept
    {
        return {rsValIds.data() + rsValOffsets[s], rsValOffsets[s + 1] - rsValOffsets[s]};
    }
    std::span<const uint32_t> atomWriteValSpan(uint32_t a) const noexcept
    {
        return {atomWriteValIds.data() + atomWriteValOffsets[a], atomWriteValOffsets[a + 1] - atomWriteValOffsets[a]};
    }
    std::span<const uint32_t> atomRsSpan(uint32_t a) const noexcept
    {
        return {atomRsIds.data() + atomRsOffsets[a], atomRsOffsets[a + 1] - atomRsOffsets[a]};
    }
};

class IncrementalRefiner
{
public:
    IncrementalRefiner(const ModelData &m, const RefinerTopology &topo,
                       std::vector<uint32_t> initAssign, uint32_t isolatedCount)
        : m_(m), topo_(&topo), assign_(std::move(initAssign)), isolated_(isolatedCount), transferBits_(32768)
    {
        initMutableState();
    }

    IncrementalRefiner(const ModelData &m, std::vector<uint32_t> initAssign, uint32_t isolatedCount)
        : m_(m), ownedTopo_(std::make_unique<RefinerTopology>(m)), topo_(ownedTopo_.get()),
          assign_(std::move(initAssign)), isolated_(isolatedCount), transferBits_(32768)
    {
        initMutableState();
    }

    const std::vector<uint32_t> &assignment() const { return assign_; }
    const AssignmentSummary &summary() const { return summary_; }
    const std::vector<std::pair<uint32_t, uint32_t>> &negPairs() const { return topo_->negPairs; }
    bool isPinned(uint32_t a) const { return pinnedAtom_[a] != 0; }
    bool isHardPinned(uint32_t a) const { return topo_->hardPinnedAtom[a] != 0 || assign_[a] < isolated_; }
    uint32_t demOcc(uint32_t d, uint32_t p) const { return demOcc_[static_cast<std::size_t>(d) * kMaxParts + p]; }
    uint64_t demandTotalExp(uint32_t d) const { return topo_->demandTotalExp[d]; }

    // Exact bit-for-bit state-value connectivity histogram for a slice `atoms`, accelerated via reader-set hits.
    void accumulateSliceValConn(std::span<const uint32_t> atoms, std::array<uint32_t, kMaxParts> &valConn) const
    {
        valConn.fill(0u);
        std::vector<std::pair<uint32_t, uint32_t>> rsHits;
        rsHits.reserve(64);
        for (uint32_t a : atoms)
        {
            for (uint32_t v : topo_->atomWriteValSpan(a))
            {
                if (topo_->valWriterInReaders[v] != 0u) continue;
                ++valConn[assign_[a]];
                const uint32_t s = topo_->valRsId(v);
                if (topo_->rsSize[s] <= 8u)
                    for (uint32_t r : topo_->rsSpan(s)) ++valConn[assign_[r]];
            }
            for (uint32_t s : topo_->atomRsSpan(a))
                rsHits.emplace_back(s, 1u);
        }
        if (rsHits.empty()) return;
        std::sort(rsHits.begin(), rsHits.end(), [](const auto &x, const auto &y) { return x.first < y.first; });
        std::size_t i = 0;
        while (i < rsHits.size())
        {
            const uint32_t s = rsHits[i].first;
            uint32_t hitCnt = 0u;
            while (i < rsHits.size() && rsHits[i].first == s)
            {
                hitCnt += rsHits[i].second;
                ++i;
            }
            const auto vspan = topo_->rsValSpan(s);
            if (topo_->rsSize[s] <= 8u)
            {
                const uint32_t mult = hitCnt * static_cast<uint32_t>(vspan.size());
                for (uint32_t r : topo_->rsSpan(s))
                    valConn[assign_[r]] += mult;
            }
            for (uint32_t v : vspan)
            {
                const uint32_t wa = m_.values[v].writerAtom;
                if (wa != wolvrix::lib::transform::kRepcutNoAtom)
                    valConn[assign_[wa]] += hitCnt;
            }
        }
    }

    // Pre-collect affected entities and precompute dst-independent src deltas ONCE for all candidate dsts in candDstMask.
    void prepareSlice(std::span<const uint32_t> atoms, uint32_t src, uint32_t candDstMask = ~0u)
    {
        prepAtoms_ = atoms;
        prepSrc_ = src;
        prepCandDstMask_ = candDstMask;
        prepValid_ = !atoms.empty();
        if (!prepValid_) return;

        ++stamp_;
        if (stamp_ == 0u)
        {
            std::fill(seenAtom_.begin(), seenAtom_.end(), 0u);
            std::fill(seenDem_.begin(), seenDem_.end(), 0u);
            std::fill(seenOwn_.begin(), seenOwn_.end(), 0u);
            std::fill(seenCond_.begin(), seenCond_.end(), 0u);
            std::fill(seenVal_.begin(), seenVal_.end(), 0u);
            std::fill(seenRs_.begin(), seenRs_.end(), 0u);
            std::fill(seenNegPair_.begin(), seenNegPair_.end(), 0u);
            stamp_ = 1u;
        }

        prepDems_.clear();
        prepOwns_.clear();
        tmpCondIds_.clear();
        prepConds_.clear();
        prepWriterVals_.clear();
        prepRs_.clear();
        prepActiveVals_.clear();
        prepMaybeDstVals_.clear();
        tmpNegPairs_.clear();
        prepNegOtherParts_.clear();

        prepAtomDelta_ = {};
        prepSrcDelta_ = {};

        const auto &topo = *topo_;
        for (uint32_t a : atoms)
        {
            if (assign_[a] != src) throw std::logic_error("moveAtoms source mismatch");
            seenAtom_[a] = stamp_;
            prepAtomDelta_.sinks += m_.atomSinkCount[a];
            prepAtomDelta_.banked += m_.atomBankedCount[a];
            prepAtomDelta_.dpicCalls += m_.atomDpicCalls[a];
            prepAtomDelta_.dpicOperandBits += m_.atomDpicOperandBits[a];
            prepAtomDelta_.dpicResultBits += m_.atomDpicResultBits[a];
            for (std::size_t ax = 0; ax < 6; ++ax)
                prepAtomDelta_.dilutedHgr[ax] += m_.atomHgrWeights[a][ax];

            for (uint32_t i = topo.atomNegPairOffsets[a]; i < topo.atomNegPairOffsets[a + 1]; ++i)
            {
                const uint32_t pi = topo.atomNegPairIds[i];
                if (seenNegPair_[pi] != stamp_)
                {
                    seenNegPair_[pi] = stamp_;
                    tmpNegPairs_.push_back(pi);
                }
            }
            for (uint32_t i = topo.atomDemOffsets[a]; i < topo.atomDemOffsets[a + 1]; ++i)
            {
                const uint32_t d = topo.atomDemIds[i];
                if (seenDem_[d] != stamp_)
                {
                    seenDem_[d] = stamp_;
                    demSlot_[d] = static_cast<uint32_t>(prepDems_.size());
                    prepDems_.push_back({d, 1u});
                    for (uint32_t j = topo.demCondOffsets[d]; j < topo.demCondOffsets[d + 1]; ++j)
                    {
                        const uint32_t ci = topo.demCondIds[j];
                        if (seenCond_[ci] != stamp_) { seenCond_[ci] = stamp_; tmpCondIds_.push_back(ci); }
                    }
                }
                else
                {
                    ++prepDems_[demSlot_[d]].cnt;
                }
            }
            for (uint32_t i = topo.atomOwnOffsets[a]; i < topo.atomOwnOffsets[a + 1]; ++i)
            {
                const uint32_t s = topo.atomOwnIds[i];
                if (seenOwn_[s] != stamp_)
                {
                    seenOwn_[s] = stamp_;
                    ownSlot_[s] = static_cast<uint32_t>(prepOwns_.size());
                    prepOwns_.push_back({s, 1u});
                    for (uint32_t j = topo.ownCondOffsets[s]; j < topo.ownCondOffsets[s + 1]; ++j)
                    {
                        const uint32_t ci = topo.ownCondIds[j];
                        if (seenCond_[ci] != stamp_) { seenCond_[ci] = stamp_; tmpCondIds_.push_back(ci); }
                    }
                }
                else
                {
                    ++prepOwns_[ownSlot_[s]].cnt;
                }
            }
            for (uint32_t v : topo.atomWriteValSpan(a))
            {
                if (seenVal_[v] != stamp_)
                {
                    seenVal_[v] = stamp_;
                    prepWriterVals_.push_back(v);
                }
            }
            for (uint32_t s : topo.atomRsSpan(a))
            {
                if (seenRs_[s] != stamp_)
                {
                    seenRs_[s] = stamp_;
                    rsSlot_[s] = static_cast<uint32_t>(prepRs_.size());
                    prepRs_.push_back({s, 1u});
                }
                else
                {
                    ++prepRs_[rsSlot_[s]].cnt;
                }
            }
        }

        // Precompute src fixed-demand removals (only demands whose src occupancy drops to 0)
        for (const auto &sd : prepDems_)
        {
            const uint32_t d = sd.d;
            if (demOcc_[static_cast<std::size_t>(d) * kMaxParts + src] == sd.cnt)
            {
                prepSrcDelta_.exp0 -= static_cast<int64_t>(m_.demandFixedExp0[d]);
                prepSrcDelta_.exp1 -= static_cast<int64_t>(m_.demandFixedExp1[d]);
                prepSrcDelta_.raw0 -= static_cast<int64_t>(m_.demandFixedRaw0[d]);
                prepSrcDelta_.raw1 -= static_cast<int64_t>(m_.demandFixedRaw1[d]);
                prepSrcDelta_.leg0 -= static_cast<int64_t>(m_.demandFixedLeg0[d]);
                prepSrcDelta_.leg1 -= static_cast<int64_t>(m_.demandFixedLeg1[d]);
                prepSrcDelta_.staticFull -= static_cast<int64_t>(m_.demandStaticFull[d]);
                if (nBuck_ >= 2)
                {
                    const uint32_t *bExp = m_.demandBucketExp0.data() + static_cast<std::size_t>(d) * nBuck_;
                    for (uint32_t b = 0; b < nBuck_; ++b)
                        prepSrcDelta_.bucketExp0[b] -= static_cast<int64_t>(bExp[b]);
                }
            }
        }

        // Precompute src condItem deltas and cache compact condItem specs for dst evaluation
        int64_t srcCondBucketScalar = 0;
        for (uint32_t ciIdx : tmpCondIds_)
        {
            const auto &ci = m_.condItems[ciIdx];
            const uint32_t dCnt = (seenDem_[ci.demandId] == stamp_) ? prepDems_[demSlot_[ci.demandId]].cnt : 0u;
            const uint32_t posCnt = (ci.posOwnerSet != 0u && seenOwn_[ci.posOwnerSet] == stamp_)
                                        ? prepOwns_[ownSlot_[ci.posOwnerSet]].cnt
                                        : 0u;
            const uint32_t negCnt = (ci.negOwnerSet != 0u && seenOwn_[ci.negOwnerSet] == stamp_)
                                        ? prepOwns_[ownSlot_[ci.negOwnerSet]].cnt
                                        : 0u;

            const uint32_t posSz = topo.ownSize[ci.posOwnerSet];
            const uint32_t negSz = topo.ownSize[ci.negOwnerSet];
            const uint32_t oldDem = demOcc_[static_cast<std::size_t>(ci.demandId) * kMaxParts + src];
            if (oldDem > 0u)
            {
                const uint32_t newDem = oldDem - dCnt;
                const uint32_t oldPos = posSz ? ownOcc_[static_cast<std::size_t>(ci.posOwnerSet) * kMaxParts + src] : 0u;
                const uint32_t oldNeg = negSz ? ownOcc_[static_cast<std::size_t>(ci.negOwnerSet) * kMaxParts + src] : 0u;
                const uint32_t newPos = oldPos - posCnt;
                const uint32_t newNeg = oldNeg - negCnt;

                const bool oldF0 = (ci.fixedMask & 1u) || (posSz > 0 && oldPos > 0) || (negSz > 0 && oldNeg < negSz);
                const bool oldF1 = (ci.fixedMask & 2u) || (posSz > 0 && oldPos < posSz) || (negSz > 0 && oldNeg > 0);
                const bool newF0 = (newDem > 0u) && ((ci.fixedMask & 1u) || (posSz > 0 && newPos > 0) || (negSz > 0 && newNeg < negSz));
                const bool newF1 = (newDem > 0u) && ((ci.fixedMask & 2u) || (posSz > 0 && newPos < posSz) || (negSz > 0 && newNeg > 0));

                const int dF0 = static_cast<int>(newF0) - static_cast<int>(oldF0);
                const int dF1 = static_cast<int>(newF1) - static_cast<int>(oldF1);
                if (dF0 != 0)
                {
                    prepSrcDelta_.exp0 += dF0 * static_cast<int64_t>(ci.expWork);
                    prepSrcDelta_.raw0 += dF0 * static_cast<int64_t>(ci.rawWork);
                    prepSrcDelta_.leg0 += dF0 * static_cast<int64_t>(ci.legWork);
                }
                if (dF1 != 0)
                {
                    prepSrcDelta_.exp1 += dF1 * static_cast<int64_t>(ci.expWork);
                    prepSrcDelta_.raw1 += dF1 * static_cast<int64_t>(ci.rawWork);
                    prepSrcDelta_.leg1 += dF1 * static_cast<int64_t>(ci.legWork);
                }
                if (nBuck_ >= 2 && ci.expWork > 0 && (dF0 + dF1) != 0)
                    srcCondBucketScalar += static_cast<int64_t>(dF0 + dF1) * static_cast<int64_t>(ci.expWork);
            }

            if (dCnt > 0u || (ci.fixedMask != 3u && (posCnt > 0u || negCnt > 0u)))
                prepConds_.push_back({ciIdx, dCnt, posCnt, negCnt});
        }
        if (nBuck_ >= 2 && srcCondBucketScalar != 0)
        {
            for (uint32_t b = 0; b < nBuck_; ++b)
                prepSrcDelta_.bucketExp0[b] += srcCondBucketScalar;
        }

        // 1) Values whose writer moved (always evaluated; seenVal_[v] == stamp_ prevents double entry in step 2)
        for (uint32_t v : prepWriterVals_)
        {
            const uint32_t s = topo.valRsId(v);
            const uint32_t oldOwner = src;
            const uint32_t oldMask = rsActiveMask_[s];
            const uint32_t oldRmask = oldMask & ~(1u << oldOwner);
            const bool rsTouched = (seenRs_[s] == stamp_);
            const uint32_t rCnt = rsTouched ? prepRs_[rsSlot_[s]].cnt : 0u;
            const bool srcDrops = rsTouched && (rsOcc_[static_cast<std::size_t>(s) * kMaxParts + src] == rCnt);
            prepActiveVals_.push_back({v, oldOwner, oldMask, oldRmask, rCnt, true, srcDrops});
        }

        // 2) Reader-set short-circuit: only expand values in reader sets whose partition bitmask can actually change!
        for (const auto &pr : prepRs_)
        {
            const uint32_t s = pr.s;
            const uint32_t oldMask = rsActiveMask_[s];
            const bool srcDrops = (rsOcc_[static_cast<std::size_t>(s) * kMaxParts + src] == pr.cnt);
            const uint32_t missingCandDsts = (~oldMask) & candDstMask;
            if (!srcDrops && missingCandDsts == 0u) continue; // O(1) skip of all values in unaffected reader set!

            for (uint32_t v : topo.rsValSpan(s))
            {
                if (seenVal_[v] == stamp_) continue;
                const auto &ve = m_.values[v];
                const uint32_t oldOwner = (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                              ? assign_[ve.writerAtom]
                                              : infPart_[ve.inferredOwner];
                const uint32_t oldRmask = oldMask & ~(1u << oldOwner);
                if (srcDrops)
                {
                    prepActiveVals_.push_back({v, oldOwner, oldMask, oldRmask, pr.cnt, false, true});
                }
                else if ((missingCandDsts & ~(1u << oldOwner)) != 0u)
                {
                    prepMaybeDstVals_.push_back({v, oldOwner, oldMask, oldRmask, pr.cnt, false, false});
                }
            }
        }

        // Pre-filter negedge pairs with exactly one endpoint inside `atoms`
        for (uint32_t pi : tmpNegPairs_)
        {
            const auto [na, da] = topo.negPairs[pi];
            const bool naIn = (seenAtom_[na] == stamp_);
            const bool daIn = (seenAtom_[da] == stamp_);
            if (naIn != daIn)
                prepNegOtherParts_.push_back(naIn ? assign_[da] : assign_[na]);
        }
    }

    // Apply exact trial deltas for moving the prepared slice to `dst` without mutating persistent tables.
    // Must be paired with revertProbe().
    void probePreparedSlice(uint32_t dst)
    {
        if (!prepValid_ || dst == prepSrc_)
        {
            probeActive_ = false;
            return;
        }
        probeActive_ = true;
        touchedPartMask_ = 0u;
        savedUnb_ = summary_.unbundledTotalWords;
        savedBun_ = summary_.bundledTotalWords;
        savedAct_ = summary_.activeTotalWordUnits;
        savedNeg_ = summary_.negCutPairs;
        applyPreparedDeltas(dst, /*recordUndo=*/true, /*commitTransferBits=*/false);
    }

    void revertProbe() noexcept
    {
        if (!probeActive_) return;
        uint32_t m = touchedPartMask_;
        while (m)
        {
            const uint32_t p = static_cast<uint32_t>(__builtin_ctz(m));
            m &= (m - 1u);
            summary_.parts[p] = savedParts_[p];
        }
        summary_.unbundledTotalWords = savedUnb_;
        summary_.bundledTotalWords = savedBun_;
        summary_.activeTotalWordUnits = savedAct_;
        summary_.negCutPairs = savedNeg_;
        touchedPartMask_ = 0u;
        probeActive_ = false;
    }

    // Commit the prepared slice permanently to `dst` (must be included in candDstMask passed to prepareSlice).
    void commitPreparedSlice(uint32_t dst)
    {
        if (!prepValid_ || dst == prepSrc_) return;
        const uint32_t src = prepSrc_;
        applyPreparedDeltas(dst, /*recordUndo=*/false, /*commitTransferBits=*/true);

        for (uint32_t a : prepAtoms_) assign_[a] = dst;
        for (const auto &sd : prepDems_)
        {
            const std::size_t base = static_cast<std::size_t>(sd.d) * kMaxParts;
            demOcc_[base + src] -= sd.cnt;
            demOcc_[base + dst] += sd.cnt;
        }
        for (const auto &so : prepOwns_)
        {
            const std::size_t base = static_cast<std::size_t>(so.s) * kMaxParts;
            ownOcc_[base + src] -= so.cnt;
            ownOcc_[base + dst] += so.cnt;
        }
        for (const auto &pr : prepRs_)
        {
            const std::size_t base = static_cast<std::size_t>(pr.s) * kMaxParts;
            if ((rsOcc_[base + src] -= pr.cnt) == 0u)
                rsActiveMask_[pr.s] &= ~(1u << src);
            if (rsOcc_[base + dst] == 0u)
                rsActiveMask_[pr.s] |= (1u << dst);
            rsOcc_[base + dst] += pr.cnt;
        }
        prepValid_ = false;
    }

    // Exact reversible transition moving `atoms` (all currently in `src`) to `dst`.
    void moveAtoms(std::span<const uint32_t> atoms, uint32_t src, uint32_t dst)
    {
        if (src == dst || atoms.empty()) return;
        prepareSlice(atoms, src, 1u << dst);
        commitPreparedSlice(dst);
    }

private:
    struct AtomDelta
    {
        uint64_t sinks = 0;
        uint64_t banked = 0;
        uint64_t dpicCalls = 0;
        uint64_t dpicOperandBits = 0;
        uint64_t dpicResultBits = 0;
        std::array<uint64_t, 6> dilutedHgr{};
    };

    struct SignedPartDelta
    {
        int64_t exp0 = 0, exp1 = 0;
        int64_t raw0 = 0, raw1 = 0;
        int64_t leg0 = 0, leg1 = 0;
        int64_t staticFull = 0;
        std::array<int64_t, kMaxPgoBuckets> bucketExp0{};
    };

    struct PrepDem { uint32_t d; uint32_t cnt; };
    struct PrepOwn { uint32_t s; uint32_t cnt; };
    struct PrepCond { uint32_t ciIdx; uint32_t dCnt; uint32_t posCnt; uint32_t negCnt; };
    struct PrepRs { uint32_t s; uint32_t cnt; };
    struct PrepVal
    {
        uint32_t v;
        uint32_t oldOwner;
        uint32_t oldMask;
        uint32_t oldRmask;
        uint32_t readerCnt;
        bool writerMoved;
        bool srcDrops;
    };

    PartMetrics &touchPart(uint32_t p, bool recordUndo) noexcept
    {
        if (recordUndo && !(touchedPartMask_ & (1u << p)))
        {
            touchedPartMask_ |= (1u << p);
            savedParts_[p] = summary_.parts[p];
        }
        return summary_.parts[p];
    }

    static inline void addSigned(uint64_t &dst, int64_t delta) noexcept
    {
        dst = static_cast<uint64_t>(static_cast<int64_t>(dst) + delta);
    }

    void applyValueDelta(const PrepVal &sv, uint32_t src, uint32_t dst, bool recordUndo)
    {
        const uint32_t newOwner = sv.writerMoved ? dst : sv.oldOwner;
        uint32_t newMask = sv.oldMask;
        if (sv.srcDrops) newMask &= ~(1u << src);
        if (sv.readerCnt > 0u) newMask |= (1u << dst);
        const uint32_t newRmask = newMask & ~(1u << newOwner);
        if (newOwner == sv.oldOwner && newRmask == sv.oldRmask) return;

        const uint32_t v = sv.v;
        const auto &ve = m_.values[v];
        const uint64_t words = (ve.width + 63u) / 64u;
        const uint64_t flipQ = (v < m_.valueFlipRateQ.size()) ? static_cast<uint64_t>(m_.valueFlipRateQ[v]) : 256ULL;
        const uint64_t actUnits = words * flipQ;
        const uint16_t *bFlip = hasValBuckets_
                                    ? (m_.valueBucketFlipQ.data() + static_cast<std::size_t>(v) * nBuck_)
                                    : nullptr;

        const uint32_t oldRmask = sv.oldRmask;
        const uint32_t oldOwner = sv.oldOwner;
        const bool oldActive = (oldRmask != 0u);
        const bool newActive = (newRmask != 0u);
        const uint64_t oldDeg = oldActive ? static_cast<uint64_t>(__builtin_popcount(oldRmask)) : 0ULL;
        const uint64_t newDeg = newActive ? static_cast<uint64_t>(__builtin_popcount(newRmask)) : 0ULL;

        if (oldActive)
            addTKeyDelta((static_cast<uint64_t>(oldOwner) << 32) | static_cast<uint64_t>(oldRmask),
                         -static_cast<int64_t>(ve.width));
        if (newActive)
            addTKeyDelta((static_cast<uint64_t>(newOwner) << 32) | static_cast<uint64_t>(newRmask),
                         static_cast<int64_t>(ve.width));

        const int64_t dDeg = static_cast<int64_t>(newDeg) - static_cast<int64_t>(oldDeg);
        addSigned(summary_.unbundledTotalWords, static_cast<int64_t>(words) * dDeg);
        const int64_t oldActTot = oldActive ? static_cast<int64_t>(actUnits * (1ULL + oldDeg)) : 0;
        const int64_t newActTot = newActive ? static_cast<int64_t>(actUnits * (1ULL + newDeg)) : 0;
        addSigned(summary_.activeTotalWordUnits, newActTot - oldActTot);

        // Sender updates
        if (oldOwner == newOwner)
        {
            auto &po = touchPart(oldOwner, recordUndo);
            addSigned(po.unbundledSentWords, static_cast<int64_t>(words) * dDeg);
            if (oldActive != newActive)
            {
                if (newActive)
                {
                    po.uniqueSentWords += words;
                    po.activeSentWordUnits += actUnits;
                    if (bFlip != nullptr)
                    {
                        for (uint32_t b = 0; b < nBuck_; ++b)
                            po.bucketActSentUnits[b] += words * static_cast<uint64_t>(bFlip[b]);
                    }
                }
                else
                {
                    po.uniqueSentWords -= words;
                    po.activeSentWordUnits -= actUnits;
                    if (bFlip != nullptr)
                    {
                        for (uint32_t b = 0; b < nBuck_; ++b)
                            po.bucketActSentUnits[b] -= words * static_cast<uint64_t>(bFlip[b]);
                    }
                }
            }
        }
        else
        {
            if (oldActive)
            {
                auto &po = touchPart(oldOwner, recordUndo);
                po.unbundledSentWords -= words * oldDeg;
                po.uniqueSentWords -= words;
                po.activeSentWordUnits -= actUnits;
                if (bFlip != nullptr)
                {
                    for (uint32_t b = 0; b < nBuck_; ++b)
                        po.bucketActSentUnits[b] -= words * static_cast<uint64_t>(bFlip[b]);
                }
            }
            if (newActive)
            {
                auto &pn = touchPart(newOwner, recordUndo);
                pn.unbundledSentWords += words * newDeg;
                pn.uniqueSentWords += words;
                pn.activeSentWordUnits += actUnits;
                if (bFlip != nullptr)
                {
                    for (uint32_t b = 0; b < nBuck_; ++b)
                        pn.bucketActSentUnits[b] += words * static_cast<uint64_t>(bFlip[b]);
                }
            }
        }

        // Receiver updates: ONLY partitions whose membership in rmask actually flipped (at most 2 parts!)
        uint32_t removedMask = oldRmask & ~newRmask;
        while (removedMask)
        {
            const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(removedMask));
            removedMask &= (removedMask - 1u);
            auto &pr = touchPart(rp, recordUndo);
            pr.unbundledRecvWords -= words;
            pr.activeRecvWordUnits -= actUnits;
            if (bFlip != nullptr)
            {
                for (uint32_t b = 0; b < nBuck_; ++b)
                    pr.bucketActRecvUnits[b] -= words * static_cast<uint64_t>(bFlip[b]);
            }
        }
        uint32_t addedMask = newRmask & ~oldRmask;
        while (addedMask)
        {
            const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(addedMask));
            addedMask &= (addedMask - 1u);
            auto &pr = touchPart(rp, recordUndo);
            pr.unbundledRecvWords += words;
            pr.activeRecvWordUnits += actUnits;
            if (bFlip != nullptr)
            {
                for (uint32_t b = 0; b < nBuck_; ++b)
                    pr.bucketActRecvUnits[b] += words * static_cast<uint64_t>(bFlip[b]);
            }
        }
    }

    void applyPreparedDeltas(uint32_t dst, bool recordUndo, bool commitTransferBits)
    {
        const uint32_t src = prepSrc_;
        auto &pSrc = touchPart(src, recordUndo);
        auto &pDst = touchPart(dst, recordUndo);

        // 1. Precomputed atom-level additive metrics
        pSrc.sinks -= prepAtomDelta_.sinks;
        pDst.sinks += prepAtomDelta_.sinks;
        pSrc.banked -= prepAtomDelta_.banked;
        pDst.banked += prepAtomDelta_.banked;
        pSrc.dpicCalls -= prepAtomDelta_.dpicCalls;
        pDst.dpicCalls += prepAtomDelta_.dpicCalls;
        pSrc.dpicOperandBits -= prepAtomDelta_.dpicOperandBits;
        pDst.dpicOperandBits += prepAtomDelta_.dpicOperandBits;
        pSrc.dpicResultBits -= prepAtomDelta_.dpicResultBits;
        pDst.dpicResultBits += prepAtomDelta_.dpicResultBits;
        for (std::size_t ax = 0; ax < 6; ++ax)
        {
            pSrc.dilutedHgr[ax] -= prepAtomDelta_.dilutedHgr[ax];
            pDst.dilutedHgr[ax] += prepAtomDelta_.dilutedHgr[ax];
        }

        // 2. Precomputed src demand + condItem deltas
        addSigned(pSrc.exp0, prepSrcDelta_.exp0);
        addSigned(pSrc.exp1, prepSrcDelta_.exp1);
        addSigned(pSrc.raw0, prepSrcDelta_.raw0);
        addSigned(pSrc.raw1, prepSrcDelta_.raw1);
        addSigned(pSrc.leg0, prepSrcDelta_.leg0);
        addSigned(pSrc.leg1, prepSrcDelta_.leg1);
        addSigned(pSrc.staticFull, prepSrcDelta_.staticFull);
        if (nBuck_ >= 2)
        {
            for (uint32_t b = 0; b < nBuck_; ++b)
                addSigned(pSrc.bucketExp0[b], prepSrcDelta_.bucketExp0[b]);
        }

        // 3. dst fixed-demand additions (only demands newly entering dst)
        for (const auto &sd : prepDems_)
        {
            const uint32_t d = sd.d;
            if (demOcc_[static_cast<std::size_t>(d) * kMaxParts + dst] == 0u)
            {
                pDst.exp0 += m_.demandFixedExp0[d];
                pDst.exp1 += m_.demandFixedExp1[d];
                pDst.raw0 += m_.demandFixedRaw0[d];
                pDst.raw1 += m_.demandFixedRaw1[d];
                pDst.leg0 += m_.demandFixedLeg0[d];
                pDst.leg1 += m_.demandFixedLeg1[d];
                pDst.staticFull += m_.demandStaticFull[d];
                if (nBuck_ >= 2)
                {
                    const uint32_t *bExp = m_.demandBucketExp0.data() + static_cast<std::size_t>(d) * nBuck_;
                    for (uint32_t b = 0; b < nBuck_; ++b)
                        pDst.bucketExp0[b] += bExp[b];
                }
            }
        }

        // 4. dst condItem deltas (skip immediately if dst never has the demand or fire flags don't flip)
        int64_t dstCondBucketScalar = 0;
        for (const auto &pc : prepConds_)
        {
            const auto &ci = m_.condItems[pc.ciIdx];
            const uint32_t oldDem = demOcc_[static_cast<std::size_t>(ci.demandId) * kMaxParts + dst];
            const uint32_t newDem = oldDem + pc.dCnt;
            if (newDem == 0u) continue;

            const uint32_t posSz = topo_->ownSize[ci.posOwnerSet];
            const uint32_t negSz = topo_->ownSize[ci.negOwnerSet];
            const uint32_t oldPos = posSz ? ownOcc_[static_cast<std::size_t>(ci.posOwnerSet) * kMaxParts + dst] : 0u;
            const uint32_t oldNeg = negSz ? ownOcc_[static_cast<std::size_t>(ci.negOwnerSet) * kMaxParts + dst] : 0u;
            const uint32_t newPos = oldPos + pc.posCnt;
            const uint32_t newNeg = oldNeg + pc.negCnt;

            const bool oldF0 = (oldDem > 0u) && ((ci.fixedMask & 1u) || (posSz > 0 && oldPos > 0) || (negSz > 0 && oldNeg < negSz));
            const bool oldF1 = (oldDem > 0u) && ((ci.fixedMask & 2u) || (posSz > 0 && oldPos < posSz) || (negSz > 0 && oldNeg > 0));
            const bool newF0 = (ci.fixedMask & 1u) || (posSz > 0 && newPos > 0) || (negSz > 0 && newNeg < negSz);
            const bool newF1 = (ci.fixedMask & 2u) || (posSz > 0 && newPos < posSz) || (negSz > 0 && newNeg > 0);

            const int dF0 = static_cast<int>(newF0) - static_cast<int>(oldF0);
            const int dF1 = static_cast<int>(newF1) - static_cast<int>(oldF1);
            if (dF0 != 0)
            {
                addSigned(pDst.exp0, dF0 * static_cast<int64_t>(ci.expWork));
                addSigned(pDst.raw0, dF0 * static_cast<int64_t>(ci.rawWork));
                addSigned(pDst.leg0, dF0 * static_cast<int64_t>(ci.legWork));
            }
            if (dF1 != 0)
            {
                addSigned(pDst.exp1, dF1 * static_cast<int64_t>(ci.expWork));
                addSigned(pDst.raw1, dF1 * static_cast<int64_t>(ci.rawWork));
                addSigned(pDst.leg1, dF1 * static_cast<int64_t>(ci.legWork));
            }
            if (nBuck_ >= 2 && ci.expWork > 0 && (dF0 + dF1) != 0)
                dstCondBucketScalar += static_cast<int64_t>(dF0 + dF1) * static_cast<int64_t>(ci.expWork);
        }
        if (nBuck_ >= 2 && dstCondBucketScalar != 0)
        {
            for (uint32_t b = 0; b < nBuck_; ++b)
                addSigned(pDst.bucketExp0[b], dstCondBucketScalar);
        }

        // 5. Delta-only value updates (only genuinely flipping values, only flipping receiver bits!)
        resetTKeyAccum();
        for (const auto &sv : prepActiveVals_)
            applyValueDelta(sv, src, dst, recordUndo);
        const uint32_t dstBit = 1u << dst;
        for (const auto &sv : prepMaybeDstVals_)
        {
            if (dst != sv.oldOwner && (sv.oldMask & dstBit) == 0u)
                applyValueDelta(sv, src, dst, recordUndo);
        }

        // 6. Coalesced bundled transfer-bit deltas (O(1) stamped hash accum; sort fallback only on >1024 keys)
        auto applyBundledKeyDelta = [&](uint64_t key, int64_t dBits) {
            if (dBits == 0) return;
            const uint64_t oldBits = transferBits_.findOrZero(key);
            const uint64_t newBits = static_cast<uint64_t>(static_cast<int64_t>(oldBits) + dBits);
            if (commitTransferBits) transferBits_.set(key, newBits);
            const uint64_t oldBW = (oldBits + 63ULL) / 64ULL;
            const uint64_t newBW = (newBits + 63ULL) / 64ULL;
            if (newBW != oldBW)
            {
                const int64_t dBW = static_cast<int64_t>(newBW) - static_cast<int64_t>(oldBW);
                const uint32_t ownerPart = static_cast<uint32_t>(key >> 32);
                uint32_t rmask = static_cast<uint32_t>(key & 0xffffffffu);
                const int64_t deg = static_cast<int64_t>(__builtin_popcount(rmask));
                addSigned(summary_.bundledTotalWords, dBW * deg);
                addSigned(touchPart(ownerPart, recordUndo).bundledSentWords, dBW * deg);
                while (rmask)
                {
                    const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(rmask));
                    rmask &= (rmask - 1u);
                    addSigned(touchPart(rp, recordUndo).bundledRecvWords, dBW);
                }
            }
        };
        if (!tKeyOverflow_)
        {
            for (uint32_t si : tKeyUsedSlots_)
                applyBundledKeyDelta(tKeyTable_[si].key, tKeyTable_[si].dBits);
        }
        else if (!tmpTKeys_.empty())
        {
            if (tmpTKeys_.size() > 1)
            {
                std::sort(tmpTKeys_.begin(), tmpTKeys_.end(), [](const auto &a, const auto &b) {
                    return a.first < b.first;
                });
            }
            std::size_t i = 0;
            while (i < tmpTKeys_.size())
            {
                const uint64_t key = tmpTKeys_[i].first;
                int64_t dBits = tmpTKeys_[i].second;
                ++i;
                while (i < tmpTKeys_.size() && tmpTKeys_[i].first == key)
                {
                    dBits += tmpTKeys_[i].second;
                    ++i;
                }
                applyBundledKeyDelta(key, dBits);
            }
        }

        // 7. Negedge cut pair delta
        int64_t dNeg = 0;
        for (uint32_t otherP : prepNegOtherParts_)
            dNeg += static_cast<int64_t>(otherP != dst) - static_cast<int64_t>(otherP != src);
        if (dNeg != 0) addSigned(summary_.negCutPairs, dNeg);
    }

    void initMutableState()
    {
        if (assign_.size() != m_.atomCount)
            throw std::runtime_error("IncrementalRefiner assignment size mismatch");

        const uint32_t nAtoms = m_.atomCount;
        const uint32_t nDem = m_.demandCount();
        const uint32_t nOwn = m_.ownerSetCount();
        const uint32_t nCond = static_cast<uint32_t>(m_.condItems.size());
        const uint32_t nVal = m_.valueCount();
        const uint32_t nRs = topo_->nRs;
        nBuck_ = (m_.pgoCalibrated && m_.pgoBucketCount >= 2 && m_.pgoBucketCount <= kMaxPgoBuckets &&
                  m_.demandBucketExp0.size() == static_cast<std::size_t>(nDem) * m_.pgoBucketCount)
                     ? m_.pgoBucketCount
                     : 0u;
        hasValBuckets_ = (nBuck_ >= 2 &&
                          m_.valueBucketFlipQ.size() == static_cast<std::size_t>(nVal) * nBuck_);

        pinnedAtom_ = topo_->basePinnedAtom;
        for (uint32_t a = 0; a < nAtoms; ++a)
            if (assign_[a] < isolated_) pinnedAtom_[a] = 1u;

        demOcc_.assign(static_cast<std::size_t>(nDem) * kMaxParts, 0u);
        for (uint32_t d = 0; d < nDem; ++d)
            for (uint32_t a : m_.demandSpan(d))
                ++demOcc_[static_cast<std::size_t>(d) * kMaxParts + assign_[a]];

        ownOcc_.assign(static_cast<std::size_t>(nOwn) * kMaxParts, 0u);
        for (uint32_t s = 1; s < nOwn; ++s)
            for (uint32_t a : m_.ownerSpan(s))
                ++ownOcc_[static_cast<std::size_t>(s) * kMaxParts + assign_[a]];

        infPart_ = computeInferredOwnerParts(m_, assign_);

        rsOcc_.assign(static_cast<std::size_t>(nRs) * kMaxParts, 0u);
        rsActiveMask_.assign(nRs, 0u);
        for (uint32_t s = 0; s < nRs; ++s)
        {
            uint32_t mask = 0u;
            for (uint32_t r : topo_->rsSpan(s))
            {
                const uint32_t rp = assign_[r];
                ++rsOcc_[static_cast<std::size_t>(s) * kMaxParts + rp];
                mask |= (1u << rp);
            }
            rsActiveMask_[s] = mask;
        }

        for (uint32_t v = 0; v < nVal; ++v)
        {
            const auto &ve = m_.values[v];
            const uint32_t ownerPart = (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                           ? assign_[ve.writerAtom]
                                           : infPart_[ve.inferredOwner];
            if (ownerPart == wolvrix::lib::transform::kRepcutNoAtom) continue;
            const uint32_t rmask = rsActiveMask_[topo_->valRsId(v)] & ~(1u << ownerPart);
            if (rmask)
                transferBits_.add((static_cast<uint64_t>(ownerPart) << 32) | static_cast<uint64_t>(rmask), ve.width);
        }

        summary_ = evaluateFull(m_, assign_, isolated_);

        seenAtom_.assign(nAtoms, 0u);
        seenDem_.assign(nDem, 0u);
        demSlot_.assign(nDem, 0u);
        seenOwn_.assign(nOwn, 0u);
        ownSlot_.assign(nOwn, 0u);
        seenCond_.assign(nCond, 0u);
        seenVal_.assign(nVal, 0u);
        seenRs_.assign(nRs, 0u);
        rsSlot_.assign(nRs, 0u);
        seenNegPair_.assign(topo_->negPairs.size(), 0u);

        prepDems_.reserve(256);
        prepOwns_.reserve(128);
        tmpCondIds_.reserve(512);
        prepConds_.reserve(512);
        prepWriterVals_.reserve(128);
        prepRs_.reserve(128);
        prepActiveVals_.reserve(64);
        prepMaybeDstVals_.reserve(128);
        tmpNegPairs_.reserve(32);
        prepNegOtherParts_.reserve(32);
        tmpTKeys_.reserve(256);
    }

    const ModelData &m_;
    std::unique_ptr<RefinerTopology> ownedTopo_;
    const RefinerTopology *topo_ = nullptr;
    std::vector<uint32_t> assign_;
    uint32_t isolated_ = 0;
    uint32_t nBuck_ = 0;
    bool hasValBuckets_ = false;
    std::vector<uint8_t> pinnedAtom_;

    std::vector<uint32_t> demOcc_;
    std::vector<uint32_t> ownOcc_;
    std::vector<uint32_t> infPart_;
    std::vector<uint32_t> rsOcc_;
    std::vector<uint32_t> rsActiveMask_;
    FlatU64Map transferBits_;

    AssignmentSummary summary_;

    uint32_t stamp_ = 0;
    std::vector<uint32_t> seenAtom_, seenDem_, demSlot_, seenOwn_, ownSlot_, seenCond_, seenVal_, seenRs_, rsSlot_, seenNegPair_;

    // Per-slice prepared scratch (computed once across all candidate dsts)
    std::span<const uint32_t> prepAtoms_{};
    uint32_t prepSrc_ = 0;
    uint32_t prepCandDstMask_ = 0;
    bool prepValid_ = false;
    AtomDelta prepAtomDelta_{};
    SignedPartDelta prepSrcDelta_{};
    std::vector<PrepDem> prepDems_;
    std::vector<PrepOwn> prepOwns_;
    std::vector<uint32_t> tmpCondIds_;
    std::vector<PrepCond> prepConds_;
    std::vector<uint32_t> prepWriterVals_;
    std::vector<PrepRs> prepRs_;
    std::vector<PrepVal> prepActiveVals_;
    std::vector<PrepVal> prepMaybeDstVals_;
    struct TKeySlot { uint64_t key = 0; int64_t dBits = 0; uint32_t stamp = 0; };
    static constexpr std::size_t kTKeyTableSize = 2048;
    static constexpr std::size_t kTKeyTableMask = kTKeyTableSize - 1;

    inline void resetTKeyAccum() noexcept
    {
        ++tKeyStamp_;
        if (tKeyStamp_ == 0u)
        {
            for (auto &s : tKeyTable_) s.stamp = 0u;
            tKeyStamp_ = 1u;
        }
        tKeyUsedSlots_.clear();
        tKeyOverflow_ = false;
        tmpTKeys_.clear();
    }

    inline void addTKeyDelta(uint64_t key, int64_t dBits)
    {
        if (tKeyOverflow_)
        {
            tmpTKeys_.push_back({key, dBits});
            return;
        }
        uint64_t h = key ^ (key >> 33);
        h *= 0xff51afd7ed558ccdULL;
        h ^= h >> 33;
        std::size_t idx = static_cast<std::size_t>(h) & kTKeyTableMask;
        while (true)
        {
            auto &slot = tKeyTable_[idx];
            if (slot.stamp != tKeyStamp_)
            {
                if (tKeyUsedSlots_.size() >= (kTKeyTableSize / 2))
                {
                    tKeyOverflow_ = true;
                    tmpTKeys_.reserve(tKeyUsedSlots_.size() + 64);
                    for (uint32_t si : tKeyUsedSlots_)
                        tmpTKeys_.push_back({tKeyTable_[si].key, tKeyTable_[si].dBits});
                    tKeyUsedSlots_.clear();
                    tmpTKeys_.push_back({key, dBits});
                    return;
                }
                slot.stamp = tKeyStamp_;
                slot.key = key;
                slot.dBits = dBits;
                tKeyUsedSlots_.push_back(static_cast<uint32_t>(idx));
                return;
            }
            if (slot.key == key)
            {
                slot.dBits += dBits;
                return;
            }
            idx = (idx + 1) & kTKeyTableMask;
        }
    }

    std::vector<uint32_t> tmpNegPairs_;
    std::vector<uint32_t> prepNegOtherParts_;
    std::array<TKeySlot, kTKeyTableSize> tKeyTable_{};
    uint32_t tKeyStamp_ = 0;
    bool tKeyOverflow_ = false;
    std::vector<uint32_t> tKeyUsedSlots_;
    std::vector<std::pair<uint64_t, int64_t>> tmpTKeys_;

    // Read-only trial probe save-on-touch buffer
    bool probeActive_ = false;
    uint32_t touchedPartMask_ = 0;
    std::array<PartMetrics, kMaxParts> savedParts_{};
    uint64_t savedUnb_ = 0, savedBun_ = 0, savedAct_ = 0, savedNeg_ = 0;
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

struct CcxClusterResult
{
    uint32_t groups = 4;
    uint32_t groupSize = 8;
    uint32_t hostLane = 9;
    uint32_t hostLaneOrigPart = 0;
    double totalActiveComm = 0.0;
    double totalStaticComm = 0.0;
    double intraActiveBefore = 0.0;
    double intraActiveAfter = 0.0;
    double intraStaticBefore = 0.0;
    double intraStaticAfter = 0.0;
    std::array<uint32_t, kMaxParts> oldToNew{};
    std::array<uint32_t, kMaxParts> newToOld{};
};

CcxClusterResult clusterPartitionsForCcx(const ModelData &m,
                                         std::span<const uint32_t> assign,
                                         uint32_t groups,
                                         uint32_t hostLane)
{
    if (groups < 2 || kMaxParts % groups != 0)
        throw std::runtime_error("cluster-ccx groups must divide 32 and be >= 2");
    if (hostLane >= kMaxParts)
        throw std::runtime_error("cluster-ccx host-lane out of range [0..31]");

    const uint32_t groupSize = kMaxParts / groups;
    const auto sum = evaluateFull(m, assign, /*isolatedCount=*/0u);
    auto objParams = defaultObjectiveParamsForModel(m);
    if (m.pgoCalibrated) objParams.fusedBarrier = true;
    const auto ps = computePhaseScores(
        sum.parts, sum.bundledTotalWords, /*isolatedCount=*/0u, objParams, sum.activeTotalWordUnits, sum.negCutPairs);
    std::array<double, kMaxParts> partLoad{};
    std::array<double, kMaxParts> hostScore{};
    const bool hasBuckets = m.pgoCalibrated && objParams.pgoBucketCount >= 2u &&
                            objParams.pgoBucketCount <= kMaxPgoBuckets;
    const uint32_t nBuck = hasBuckets ? objParams.pgoBucketCount : 0u;
    const uint32_t nWl = hasBuckets
        ? std::min<uint32_t>(kMaxPgoBuckets, std::max<uint32_t>(1u, objParams.pgoWorkloadCount))
        : 0u;
    std::array<double, kMaxPgoBuckets> wlWeightSum{};
    for (uint32_t b = 0; b < nBuck; ++b)
    {
        const uint32_t wl = std::min<uint32_t>(nWl - 1u, objParams.pgoBucketWorkload[b]);
        wlWeightSum[wl] += std::max(0.0, objParams.pgoBucketWeights[b]);
    }
    double sumStaticAll = 0.0;
    double sumLoadAll = 0.0;
    for (uint32_t p = 0; p < kMaxParts; ++p)
    {
        sumStaticAll += static_cast<double>(sum.parts[p].staticFull);
        sumLoadAll += (ps.load0[p] + ps.load1[p]);
    }
    const double meanStaticAll = sumStaticAll / static_cast<double>(kMaxParts);
    const double meanLoadAll = sumLoadAll / static_cast<double>(kMaxParts);
    const double loadPerSf = (meanStaticAll > 1.0 && meanLoadAll > 1.0)
        ? (meanLoadAll / meanStaticAll)
        : 0.25;
    for (uint32_t p = 0; p < kMaxParts; ++p)
    {
        const double sf = static_cast<double>(sum.parts[p].staticFull);
        partLoad[p] = ps.load0[p] + ps.load1[p];
        double worstLoad = partLoad[p];
        if (hasBuckets)
        {
            const auto &pm = sum.parts[p];
            const double dpicBits = static_cast<double>(pm.dpicOperandBits + pm.dpicResultBits);
            const double staticFloor = objParams.alphaRaw * sf
                                     + pgoBundledRecvOverflowHinge(pm.bundledRecvWords,
                                                                   meanStaticAll,
                                                                   objParams.pgoBitmaskBoundary)
                                     + objParams.bankedRowOps * static_cast<double>(pm.banked)
                                     + pgoBankedOverflowHinge(pm.banked, meanStaticAll)
                                     + objParams.gammaDpic * dpicBits
                                     + objParams.pgoSendCommScale * (0.20 * static_cast<double>(pm.uniqueSentWords))
                                     + objParams.pgoRecvCommScale * pgoStaticRecvBasis(pm.bundledRecvWords,
                                                                                       pm.unbundledRecvWords,
                                                                                       objParams.pgoBitmaskBoundary);
            std::array<double, kMaxPgoBuckets> wlAcc{};
            for (uint32_t b = 0; b < nBuck; ++b)
            {
                const double wb = std::max(0.0, objParams.pgoBucketWeights[b]);
                if (wb <= 0.0) continue;
                const uint32_t wl = std::min<uint32_t>(nWl - 1u, objParams.pgoBucketWorkload[b]);
                const double eB = static_cast<double>(pm.bucketExp0[b]) / 64.0;
                const double sentB = static_cast<double>(pm.bucketActSentUnits[b]) / static_cast<double>(kFlipRateScale);
                const double recvB = static_cast<double>(pm.bucketActRecvUnits[b]) / static_cast<double>(kFlipRateScale);
                const double lB = staticFloor
                                + (1.0 - objParams.alphaRaw) * eB
                                + objParams.pgoSendCommScale * (4.0 * sentB)
                                + objParams.pgoRecvCommScale * (10.0 * recvB);
                wlAcc[wl] += wb * lB;
            }
            for (uint32_t wl = 0; wl < nWl; ++wl)
            {
                if (wlWeightSum[wl] > 1e-9)
                    worstLoad = std::max(worstLoad, wlAcc[wl] / wlWeightSum[wl]);
            }
            partLoad[p] = 0.50 * partLoad[p] + 0.50 * worstLoad;
        }
        // Host lane shares its physical core (L1I/L2 + execution units) with the driver / NEMU DiffTest thread:
        // avoid stateful C++ DPI CModels (BPU/RAT tables thrash L1/L2 alongside NEMU) and giant .text monsters,
        // while keeping mild static preference so host_lane picks a genuinely light and cache-friendly worker.
        const double pureDynWorstLoad = worstLoad - objParams.alphaRaw * sf;
        const double dpicHostPen =
            2.0 * static_cast<double>(sum.parts[p].dpicOperandBits + sum.parts[p].dpicResultBits) +
            400.0 * static_cast<double>(sum.parts[p].dpicCalls);
        const double sfHostPen =
            loadPerSf * (0.04 * sf + 0.25 * std::max(0.0, sf - 1.50 * meanStaticAll));
        hostScore[p] = pureDynWorstLoad + (m.pgoCalibrated ? (sfHostPen + dpicHostPen) : 0.0);
    }

    // Resolve inferred owners identically to evaluateFull
    std::vector<uint32_t> infPart(m.inferredOwners.size(), 0u);
    for (std::size_t idx = 0; idx < m.inferredOwners.size(); ++idx)
    {
        std::array<uint32_t, kMaxParts> votes{};
        for (const auto &ua : m.inferredOwners[idx].userAtoms)
        {
            uint32_t pmask = 0u;
            for (uint32_t a : ua) pmask |= (1u << assign[a]);
            while (pmask)
            {
                const uint32_t p = static_cast<uint32_t>(__builtin_ctz(pmask));
                pmask &= (pmask - 1u);
                ++votes[p];
            }
        }
        uint32_t best = 0u;
        for (uint32_t p = 1; p < kMaxParts; ++p)
            if (votes[p] > votes[best]) best = p;
        infPart[idx] = best;
    }

    const bool useRsCcx = m.hasCanonicalReaderSets();
    const auto rsMasksCcx = useRsCcx ? computeReaderSetMasks(m, assign) : std::vector<uint32_t>{};

    double actW[kMaxParts][kMaxParts]{};
    double statW[kMaxParts][kMaxParts]{};
    double optW[kMaxParts][kMaxParts]{};
    double totalAct = 0.0, totalStat = 0.0;
    for (uint32_t v = 0; v < m.valueCount(); ++v)
    {
        const auto &ve = m.values[v];
        const uint32_t wp = (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                ? assign[ve.writerAtom]
                                : infPart.at(ve.inferredOwner);
        const double words = static_cast<double>((ve.width + 63u) / 64u);
        const double tau = (v < m.valueFlipRateQ.size())
                               ? (static_cast<double>(m.valueFlipRateQ[v]) / static_cast<double>(kFlipRateScale))
                               : 0.25;
        uint32_t rmask = 0u;
        if (useRsCcx)
        {
            rmask = rsMasksCcx[m.valueReaderSetId[v]];
        }
        else
        {
            for (uint32_t r : m.valueReaders(v))
                rmask |= (1u << assign[r]);
        }
        rmask &= ~(1u << wp);
        while (rmask)
        {
            const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(rmask));
            rmask &= (rmask - 1u);
            const double wa = words * tau;
            const double wo = wa + 0.05 * words;
            actW[wp][rp] += wa;
            actW[rp][wp] += wa;
            statW[wp][rp] += words;
            statW[rp][wp] += words;
            optW[wp][rp] += wo;
            optW[rp][wp] += wo;
            totalAct += wa;
            totalStat += words;
        }
    }

    auto sumIntra = [&](const std::array<uint32_t, kMaxParts> &grp, const double M[kMaxParts][kMaxParts]) {
        double acc = 0.0;
        for (uint32_t i = 0; i < kMaxParts; ++i)
            for (uint32_t j = i + 1; j < kMaxParts; ++j)
                if (grp[i] == grp[j]) acc += M[i][j];
        return acc;
    };

    std::array<uint32_t, kMaxParts> curGrp{};
    for (uint32_t p = 0; p < kMaxParts; ++p) curGrp[p] = p / groupSize;
    std::array<uint32_t, kMaxParts> bestGrp = curGrp;

    // Scale-invariant CCX-level load balance regularization: maximizes intra-CCX active communication
    // while preventing all hottest/highest-traffic partitions from piling onto a single CCX L3 domain.
    const double totalOpt = totalAct + 0.05 * totalStat;
    double totalPartLoad = 0.0;
    for (uint32_t p = 0; p < kMaxParts; ++p) totalPartLoad += partLoad[p];
    const double meanCcxLoad = totalPartLoad / static_cast<double>(groups);
    const double balScale = (meanCcxLoad > 1e-9 && totalOpt > 0.0)
                                ? (16.0 * totalOpt / (meanCcxLoad * meanCcxLoad))
                                : 0.0;
    auto evalObj = [&](const std::array<uint32_t, kMaxParts> &grp, std::vector<double> &ccxL) -> double {
        ccxL.assign(groups, 0.0);
        for (uint32_t p = 0; p < kMaxParts; ++p) ccxL[grp[p]] += partLoad[p];
        double pen = 0.0;
        for (uint32_t c = 0; c < groups; ++c)
        {
            const double diff = ccxL[c] - meanCcxLoad;
            pen += diff * diff;
        }
        return sumIntra(grp, optW) - balScale * pen;
    };
    std::vector<double> tmpCcxL(groups, 0.0);
    double bestOpt = evalObj(bestGrp, tmpCcxL);

    // Deterministic multi-start SA + exhaustive 2-swap Kernighan-Lin polish (< 10 ms for 32 nodes)
    if (totalAct > 0.0 || totalStat > 0.0)
    {
        const double scaleTemp = std::max(1.0, totalOpt / 40.0);
        std::mt19937_64 rng(0x574F4C5643435834ULL);
        for (int trial = 0; trial < 200; ++trial)
        {
            std::array<uint32_t, kMaxParts> g = curGrp;
            if (trial > 0) std::shuffle(g.begin(), g.end(), rng);
            std::vector<double> ccxL(groups, 0.0);
            double curVal = evalObj(g, ccxL);

            auto swapDelta = [&](const std::array<uint32_t, kMaxParts> &grp,
                                 const std::vector<double> &cl,
                                 uint32_t a, uint32_t b) -> double {
                const uint32_t ga = grp[a], gb = grp[b];
                double deltaComm = 0.0;
                for (uint32_t k = 0; k < kMaxParts; ++k)
                {
                    if (k == a || k == b) continue;
                    if (grp[k] == ga) deltaComm += optW[b][k] - optW[a][k];
                    else if (grp[k] == gb) deltaComm += optW[a][k] - optW[b][k];
                }
                if (balScale <= 0.0) return deltaComm;
                const double oldA = cl[ga] - meanCcxLoad;
                const double oldB = cl[gb] - meanCcxLoad;
                const double dL = partLoad[b] - partLoad[a];
                const double newA = oldA + dL;
                const double newB = oldB - dL;
                const double deltaPen = (newA * newA + newB * newB) - (oldA * oldA + oldB * oldB);
                return deltaComm - balScale * deltaPen;
            };

            for (int step = 0; step < 2500; ++step)
            {
                const uint32_t a = static_cast<uint32_t>(rng() & (kMaxParts - 1u));
                const uint32_t b = static_cast<uint32_t>(rng() & (kMaxParts - 1u));
                if (g[a] == g[b]) continue;
                const double delta = swapDelta(g, ccxL, a, b);
                const double temp = scaleTemp * std::pow(0.001, static_cast<double>(step) / 2500.0);
                if (delta >= 0.0 ||
                    std::uniform_real_distribution<double>(0.0, 1.0)(rng) < std::exp(delta / temp))
                {
                    const uint32_t ga = g[a], gb = g[b];
                    ccxL[ga] += partLoad[b] - partLoad[a];
                    ccxL[gb] += partLoad[a] - partLoad[b];
                    std::swap(g[a], g[b]);
                    curVal += delta;
                }
            }
            bool improved = true;
            while (improved)
            {
                improved = false;
                double bestD = 1e-9;
                int ba = -1, bb = -1;
                for (uint32_t a = 0; a < kMaxParts; ++a)
                {
                    for (uint32_t b = a + 1; b < kMaxParts; ++b)
                    {
                        if (g[a] == g[b]) continue;
                        const double delta = swapDelta(g, ccxL, a, b);
                        if (delta > bestD)
                        {
                            bestD = delta;
                            ba = static_cast<int>(a);
                            bb = static_cast<int>(b);
                        }
                    }
                }
                if (ba >= 0)
                {
                    const uint32_t ua = static_cast<uint32_t>(ba);
                    const uint32_t ub = static_cast<uint32_t>(bb);
                    const uint32_t ga = g[ua], gb = g[ub];
                    ccxL[ga] += partLoad[ub] - partLoad[ua];
                    ccxL[gb] += partLoad[ua] - partLoad[ub];
                    std::swap(g[ua], g[ub]);
                    curVal += bestD;
                    improved = true;
                }
            }
            if (curVal > bestOpt + 1e-9)
            {
                bestOpt = curVal;
                bestGrp = g;
            }
        }
    }

    // Collect members per CCX group
    std::vector<std::vector<uint32_t>> members(groups);
    for (uint32_t p = 0; p < kMaxParts; ++p)
        members[bestGrp[p]].push_back(p);

    // Put the most host-friendly (lightest worst-workload + compact .text) partition on hostLane
    uint32_t pLight = 0u;
    for (uint32_t p = 1; p < kMaxParts; ++p)
    {
        if (hostScore[p] + 1e-9 < hostScore[pLight]) pLight = p;
    }
    const uint32_t hostGroupSlot = hostLane / groupSize;
    const uint32_t lightOrigGroup = bestGrp[pLight];

    std::vector<uint32_t> otherGroups;
    for (uint32_t g = 0; g < groups; ++g)
        if (g != lightOrigGroup) otherGroups.push_back(g);
    std::sort(otherGroups.begin(), otherGroups.end(), [&](uint32_t a, uint32_t b) {
        return *std::min_element(members[a].begin(), members[a].end()) <
               *std::min_element(members[b].begin(), members[b].end());
    });

    std::vector<uint32_t> orderedGroups(groups, 0u);
    orderedGroups[hostGroupSlot] = lightOrigGroup;
    std::size_t cursor = 0;
    for (uint32_t slot = 0; slot < groups; ++slot)
    {
        if (slot == hostGroupSlot) continue;
        orderedGroups[slot] = otherGroups[cursor++];
    }

    CcxClusterResult res{};
    res.groups = groups;
    res.groupSize = groupSize;
    res.hostLane = hostLane;
    res.hostLaneOrigPart = pLight;
    res.totalActiveComm = totalAct;
    res.totalStaticComm = totalStat;
    res.intraActiveBefore = sumIntra(curGrp, actW);
    res.intraStaticBefore = sumIntra(curGrp, statW);

    std::array<uint32_t, kMaxParts> finalGrp{};
    for (uint32_t slot = 0; slot < groups; ++slot)
    {
        auto grpMembers = members[orderedGroups[slot]];
        std::sort(grpMembers.begin(), grpMembers.end(), [&](uint32_t a, uint32_t b) {
            if (std::abs(partLoad[a] - partLoad[b]) > 1e-9) return partLoad[a] < partLoad[b];
            return a < b;
        });
        const uint32_t baseLane = slot * groupSize;
        if (slot == hostGroupSlot)
        {
            const uint32_t hostOffset = hostLane - baseLane;
            std::vector<uint32_t> rest;
            rest.reserve(groupSize - 1);
            for (uint32_t p : grpMembers)
                if (p != pLight) rest.push_back(p);
            std::size_t rIdx = 0;
            for (uint32_t off = 0; off < groupSize; ++off)
            {
                const uint32_t newLane = baseLane + off;
                const uint32_t origP = (off == hostOffset) ? pLight : rest[rIdx++];
                res.newToOld[newLane] = origP;
                res.oldToNew[origP] = newLane;
                finalGrp[origP] = slot;
            }
        }
        else
        {
            for (uint32_t off = 0; off < groupSize; ++off)
            {
                const uint32_t newLane = baseLane + off;
                const uint32_t origP = grpMembers[off];
                res.newToOld[newLane] = origP;
                res.oldToNew[origP] = newLane;
                finalGrp[origP] = slot;
            }
        }
    }
    res.intraActiveAfter = sumIntra(finalGrp, actW);
    res.intraStaticAfter = sumIntra(finalGrp, statW);
    return res;
}

struct RefineLimits;
void runSingleRefineTask(const ModelData &m,
                         const RefinerTopology &topo,
                         uint32_t isolated,
                         uint32_t maxBundleBits,
                         const ObjectiveParams &objParams,
                         const RefineLimits &lim,
                         const std::filesystem::path &inPath,
                         const std::filesystem::path &outPath,
                         const std::filesystem::path &repPath,
                         std::ostream &logOs,
                         std::chrono::steady_clock::time_point tStart);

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
            // Also test read-only prepareSlice / probePreparedSlice / revertProbe / commitPreparedSlice parity
            const auto sumPreProbe = ref.summary();
            ref.prepareSlice(grp, src, (1u << dst) | (1u << 10u));
            ref.probePreparedSlice(10u);
            auto assign10 = ref.assignment();
            for (uint32_t a : grp) assign10[a] = 10u;
            const auto exact10 = evaluateFull(m2, assign10, 1);
            if (exact10.unbundledTotalWords != ref.summary().unbundledTotalWords ||
                exact10.bundledTotalWords != ref.summary().bundledTotalWords ||
                exact10.activeTotalWordUnits != ref.summary().activeTotalWordUnits ||
                exact10.negCutPairs != ref.summary().negCutPairs)
                throw std::runtime_error("self-test probePreparedSlice total words mismatch");
            for (uint32_t p = 0; p < kMaxParts; ++p)
            {
                const auto &a = exact10.parts[p];
                const auto &b = ref.summary().parts[p];
                if (a.exp0 != b.exp0 || a.exp1 != b.exp1 || a.raw0 != b.raw0 || a.raw1 != b.raw1 ||
                    a.staticFull != b.staticFull || a.unbundledSentWords != b.unbundledSentWords ||
                    a.unbundledRecvWords != b.unbundledRecvWords || a.bundledSentWords != b.bundledSentWords ||
                    a.bundledRecvWords != b.bundledRecvWords || a.uniqueSentWords != b.uniqueSentWords ||
                    a.activeSentWordUnits != b.activeSentWordUnits || a.activeRecvWordUnits != b.activeRecvWordUnits ||
                    a.bucketExp0 != b.bucketExp0 || a.bucketActSentUnits != b.bucketActSentUnits ||
                    a.bucketActRecvUnits != b.bucketActRecvUnits)
                    throw std::runtime_error("self-test probePreparedSlice part mismatch");
            }
            ref.revertProbe();
            if (sumPreProbe.unbundledTotalWords != ref.summary().unbundledTotalWords ||
                sumPreProbe.bundledTotalWords != ref.summary().bundledTotalWords ||
                sumPreProbe.activeTotalWordUnits != ref.summary().activeTotalWordUnits ||
                sumPreProbe.negCutPairs != ref.summary().negCutPairs)
                throw std::runtime_error("self-test revertProbe restore mismatch");
            ref.commitPreparedSlice(dst);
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

        // Self-test #4b: Cold-saturated starved worker core incurs starvedPenalty while normal-density
        // underloaded partition does not, and backfilling dynamic load monotonically reduces the penalty.
        {
            auto partsNormal = refC.summary().parts;
            partsNormal[3].exp0 = 64ULL * 5000ULL;
            partsNormal[3].bucketExp0[0] = 64ULL * 5000ULL;
            partsNormal[3].bucketExp0[1] = 64ULL * 5000ULL;
            partsNormal[3].staticFull = 500ULL; // proportional static & dynamic (~0.5x mean) => coldExcess ~ 0
            ObjectiveParams objNoAlpha = objC;
            objNoAlpha.alphaRaw = 0.0;
            const auto psNorm = computePhaseScores(partsNormal, 0, 1, objNoAlpha, 0, 0);

            auto partsColdLocked = partsNormal;
            partsColdLocked[3].staticFull = 3000ULL; // ~2.8x mean static at ~0.5x mean dynamic => coldExcess > 1.0
            const auto psCold = computePhaseScores(partsColdLocked, 0, 1, objNoAlpha, 0, 0);
            if (!(psCold.objective > psNorm.objective + 2000.0))
                throw std::runtime_error("self-test cold-saturated starved core did not incur starvedPenalty");

            auto partsBackfilled = partsColdLocked;
            partsBackfilled[3].exp0 = 64ULL * 7000ULL;
            partsBackfilled[3].bucketExp0[0] = 64ULL * 7000ULL;
            partsBackfilled[3].bucketExp0[1] = 64ULL * 7000ULL;
            partsBackfilled[3].staticFull = 3200ULL;
            partsBackfilled[4].exp0 = 64ULL * 8400ULL;
            partsBackfilled[4].bucketExp0[0] = 64ULL * 8400ULL;
            partsBackfilled[4].bucketExp0[1] = 64ULL * 8400ULL;
            partsBackfilled[4].staticFull = 800ULL;
            const auto psBackfilled = computePhaseScores(partsBackfilled, 0, 1, objNoAlpha, 0, 0);
            if (!(psBackfilled.objective < psCold.objective))
                throw std::runtime_error("self-test backfilling active work into cold-starved core did not improve objective");
        }
    }
    // 5. Verify 4x8 CCX communication clustering recovers 4 disjoint cliques to 100% intra-CCX
    //    and places the globally lightest partition onto host_lane=9.
    {
        ModelData mCcx;
        mCcx.pgoCalibrated = true;
        mCcx.atomCount = kMaxParts;
        mCcx.atomSinkCount.assign(kMaxParts, 1u);
        mCcx.atomBankedCount.assign(kMaxParts, 0u);
        mCcx.atomDpicCalls.assign(kMaxParts, 0u);
        mCcx.atomDpicOperandBits.assign(kMaxParts, 0u);
        mCcx.atomDpicResultBits.assign(kMaxParts, 0u);
        mCcx.atomHgrWeights.assign(kMaxParts, {10, 10, 10, 10, 10, 10});
        mCcx.ownerOffsets = {0};
        mCcx.pieceOffsets = {0};
        mCcx.demandOffsets.push_back(0);
        mCcx.valueReaderOffsets.push_back(0);
        std::vector<uint32_t> assignCcx(kMaxParts);
        for (uint32_t p = 0; p < kMaxParts; ++p)
        {
            assignCcx[p] = p;
            mCcx.demandAtoms.push_back(p);
            mCcx.demandOffsets.push_back(static_cast<uint32_t>(mCcx.demandAtoms.size()));
            // Make part 23 the lightest partition
            const uint32_t work = (p == 23u) ? 200u : (1000u + 10u * p);
            mCcx.demandStaticFull.push_back(work);
            mCcx.demandFixedRaw0.push_back(work);
            mCcx.demandFixedRaw1.push_back(0u);
            mCcx.demandFixedLeg0.push_back(work);
            mCcx.demandFixedLeg1.push_back(0u);
            mCcx.demandFixedExp0.push_back(static_cast<uint64_t>(work) * 64ULL);
            mCcx.demandFixedExp1.push_back(0ULL);
        }
        // True cliques are mod-4 residue classes: {0,4,8,...}, {1,5,9,...}, {2,6,10,...}, {3,7,11,...}
        uint64_t vk = 1;
        for (uint32_t p = 0; p < kMaxParts; ++p)
        {
            for (uint32_t q = 0; q < kMaxParts; ++q)
            {
                if (p == q || (p % 4u) != (q % 4u)) continue;
                mCcx.values.push_back(ValueEntry{
                    .key = vk++, .writerAtom = p, .inferredOwner = wolvrix::lib::transform::kRepcutNoAtom, .width = 128});
                mCcx.valueReaderAtoms.push_back(q);
                mCcx.valueReaderOffsets.push_back(static_cast<uint32_t>(mCcx.valueReaderAtoms.size()));
                mCcx.valueFlipRateQ.push_back(512u);
            }
        }
        const auto res = clusterPartitionsForCcx(mCcx, assignCcx, /*groups=*/4u, /*hostLane=*/9u);
        if (res.intraActiveAfter + 1e-6 < res.totalActiveComm)
            throw std::runtime_error("self-test cluster-ccx did not recover 100% intra-CCX on 4 disjoint cliques");
        if (res.newToOld[9] != 23u || res.oldToNew[23u] != 9u)
            throw std::runtime_error("self-test cluster-ccx did not place lightest partition on host_lane=9");
        std::array<uint8_t, kMaxParts> seen{};
        for (uint32_t p = 0; p < kMaxParts; ++p) seen[res.oldToNew[p]] = 1u;
        for (uint32_t p = 0; p < kMaxParts; ++p)
            if (!seen[p]) throw std::runtime_error("self-test cluster-ccx permutation is not a bijection");

        // Self-test #5b: CCX-aware seed selection helper prefers higher intra-CCX locality (0 cross-CCX)
        // over a diffuse topology with identical objective, while preserving pure objective ranking when disabled.
        {
            ModelData mDiff = mCcx;
            mDiff.values.clear();
            mDiff.valueReaderAtoms.clear();
            mDiff.valueReaderOffsets = {0};
            mDiff.valueFlipRateQ.clear();
            uint64_t vk2 = 1;
            // Same total cut edges (32 * 7 = 224) as 4 cliques of 8, but connected in a 32-ring stride that
            // forces substantial cross-CCX traffic under any 4x8 grouping.
            for (uint32_t p = 0; p < kMaxParts; ++p)
            {
                for (uint32_t s = 1; s <= 7; ++s)
                {
                    const uint32_t q = (p + s * 5u) % kMaxParts;
                    mDiff.values.push_back(ValueEntry{
                        .key = vk2++, .writerAtom = p, .inferredOwner = wolvrix::lib::transform::kRepcutNoAtom, .width = 128});
                    mDiff.valueReaderAtoms.push_back(q);
                    mDiff.valueReaderOffsets.push_back(static_cast<uint32_t>(mDiff.valueReaderAtoms.size()));
                    mDiff.valueFlipRateQ.push_back(512u);
                }
            }
            const auto resDiff = clusterPartitionsForCcx(mDiff, assignCcx, /*groups=*/4u, /*hostLane=*/9u);
            const double crossClique = std::max(0.0, res.totalActiveComm - res.intraActiveAfter);
            const double crossDiff = std::max(0.0, resDiff.totalActiveComm - resDiff.intraActiveAfter);
            if (!(crossClique < 1e-6 && crossDiff > 0.20 * resDiff.totalActiveComm))
                throw std::runtime_error("self-test ccx-aware seed selection failed to separate clique vs diffuse cross-CCX");

            // Self-test #5c: hostLane avoids a giant static-footprint / workload-spiking partition in favor
            // of a genuinely light steady partition even if scalar average load looks slightly lower on the giant one.
            ModelData mHost = mCcx;
            mHost.pgoWorkloadCount = 2u;
            mHost.pgoBucketCount = 2u;
            mHost.pgoBucketWorkload = {0u, 1u};
            mHost.pgoBucketWeights = {0.5, 0.5};
            mHost.demandBucketExp0.assign(static_cast<std::size_t>(kMaxParts) * 2u, 1500u * 64u);
            // Part 23: low scalar exp0 (180) due to wl0=60, but huge staticFull=40000 and spikes on wl1=900
            mHost.demandStaticFull[23] = 40000u;
            mHost.demandFixedRaw0[23] = 40000u;
            mHost.demandFixedExp0[23] = 180ULL * 64ULL;
            mHost.demandBucketExp0[23 * 2 + 0] = 60u * 64u;
            mHost.demandBucketExp0[23 * 2 + 1] = 900u * 64u;
            // Part 14: compact staticFull=300 and steady light 300 on both workloads
            mHost.demandStaticFull[14] = 300u;
            mHost.demandFixedRaw0[14] = 300u;
            mHost.demandFixedExp0[14] = 300ULL * 64ULL;
            mHost.demandBucketExp0[14 * 2 + 0] = 300u * 64u;
            mHost.demandBucketExp0[14 * 2 + 1] = 300u * 64u;
            const auto resHost = clusterPartitionsForCcx(mHost, assignCcx, /*groups=*/4u, /*hostLane=*/9u);
            if (resHost.newToOld[9] != 14u || resHost.hostLaneOrigPart != 14u)
                throw std::runtime_error("self-test cluster-ccx hostLane failed to avoid workload-spiking giant-static partition");

            // Self-test #5d: Even when a giant-static partition (staticFull=40000) has slightly lower dynamic
            // worstLoad (290) than a compact partition (staticFull=300, worstLoad=300), hostLane MUST avoid
            // placing the giant .text monster on the host/DiffTest core.
            mHost.demandFixedExp0[23] = 290ULL * 64ULL;
            mHost.demandBucketExp0[23 * 2 + 0] = 290u * 64u;
            mHost.demandBucketExp0[23 * 2 + 1] = 290u * 64u;
            const auto resHost2 = clusterPartitionsForCcx(mHost, assignCcx, /*groups=*/4u, /*hostLane=*/9u);
            if (resHost2.newToOld[9] != 14u || resHost2.hostLaneOrigPart != 14u)
                throw std::runtime_error("self-test cluster-ccx hostLane selected giant-static monster over compact light partition");
        }

        // Verify computeBundledExposureFast matches legacy buildCommunicationEvaluator bit-for-bit
        // AND verify compact 'R' binary round-trip + canonicalized ReaderSet IncrementalRefiner parity!
        const auto legacyBund = computeBundledExposure(buildCommunicationEvaluator(mCcx), assignCcx, 256u);
        const auto fastBund = computeBundledExposureFast(mCcx, assignCcx, 256u);
        if (legacyBund.words != fastBund.words || legacyBund.wideWords != fastBund.wideWords ||
            legacyBund.sources != fastBund.sources || legacyBund.deliveries != fastBund.deliveries ||
            legacyBund.cutValues != fastBund.cutValues || legacyBund.logicalBits != fastBund.logicalBits ||
            legacyBund.deliveredBits != fastBund.deliveredBits || legacyBund.sent != fastBund.sent ||
            legacyBund.received != fastBund.received)
        {
            throw std::runtime_error("self-test computeBundledExposureFast mismatch vs legacy evaluator");
        }

        // Duplicated high-fanout reader-set compact round-trip + IncrementalRefiner exactness check
        ModelData mDup = mCcx;
        const std::vector<uint32_t> sharedReaders = {1, 2, 3, 5, 7, 11, 13, 17, 19, 23};
        for (uint32_t k = 0; k < 20; ++k)
        {
            mDup.values.push_back(ValueEntry{
                .key = 10000ULL + k,
                .writerAtom = sharedReaders[k % sharedReaders.size()],
                .inferredOwner = wolvrix::lib::transform::kRepcutNoAtom,
                .width = 64u * ((k % 3u) + 1u)});
            mDup.valueReaderAtoms.insert(mDup.valueReaderAtoms.end(), sharedReaders.begin(), sharedReaders.end());
            mDup.valueReaderOffsets.push_back(static_cast<uint32_t>(mDup.valueReaderAtoms.size()));
            mDup.valueFlipRateQ.push_back(384u);
        }
        const auto tmpModel = std::filesystem::temp_directory_path() /
                              ("grhsim32_postcut_rs_test_" + std::to_string(static_cast<unsigned long>(::getpid())) + ".bin");
        writeBinaryModel(mDup, tmpModel);
        const ModelData mRead = readBinaryModel(tmpModel);
        std::filesystem::remove(tmpModel);
        if (!mRead.hasCanonicalReaderSets() || mRead.readerSetCount() >= mRead.valueCount())
            throw std::runtime_error("self-test compact ReaderSet deduplication did not compress shared sets");
        const auto legacyDupBund = computeBundledExposure(buildCommunicationEvaluator(mDup), assignCcx, 256u);
        const auto compactDupBund = computeBundledExposureFast(mRead, assignCcx, 256u);
        if (legacyDupBund.words != compactDupBund.words || legacyDupBund.sent != compactDupBund.sent ||
            legacyDupBund.received != compactDupBund.received || legacyDupBund.sourceConcats != compactDupBund.sourceConcats)
            throw std::runtime_error("self-test compact ReaderSet computeBundledExposureFast mismatch");

        const RefinerTopology dupTopo(mRead);
        IncrementalRefiner dupRef(mRead, dupTopo, assignCcx, 0u);
        // Verify accumulateSliceValConn matches naive value scan bit-for-bit on multi-atom slice
        const std::vector<uint32_t> testSlice = {1u, 5u, 11u};
        std::array<uint32_t, kMaxParts> fastConn{};
        dupRef.accumulateSliceValConn(testSlice, fastConn);
        std::array<uint32_t, kMaxParts> naiveConn{};
        for (uint32_t a : testSlice)
        {
            for (uint32_t v = 0; v < mDup.valueCount(); ++v)
            {
                const auto &ve = mDup.values[v];
                const auto rspan = mDup.valueReaders(v);
                const bool touches = (ve.writerAtom == a) || std::binary_search(rspan.begin(), rspan.end(), a);
                if (!touches) continue;
                if (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                    ++naiveConn[assignCcx[ve.writerAtom]];
                if (rspan.size() <= 8)
                    for (uint32_t r : rspan) ++naiveConn[assignCcx[r]];
            }
        }
        if (fastConn != naiveConn)
            throw std::runtime_error("self-test accumulateSliceValConn mismatch vs naive value scan");

        // Move slice {1} -> part 4, then {1, 4} -> part 8, verify exact incremental parity!
        dupRef.moveAtoms(std::vector<uint32_t>{1u}, 1u, 4u);
        dupRef.moveAtoms(std::vector<uint32_t>{1u, 4u}, 4u, 8u);
        const auto dupExact = evaluateFull(mRead, dupRef.assignment(), 0u);
        if (dupExact.unbundledTotalWords != dupRef.summary().unbundledTotalWords ||
            dupExact.bundledTotalWords != dupRef.summary().bundledTotalWords ||
            dupExact.activeTotalWordUnits != dupRef.summary().activeTotalWordUnits)
            throw std::runtime_error("self-test ReaderSet IncrementalRefiner mismatch vs evaluateFull");
    }
    // 6. Verify localized non-primary eventEdge / negedge connected-component repair collapses
    //    negCutPairs to 0 even when consumers are split across >= 3 partitions.
    {
        ModelData mEv;
        mEv.pgoCalibrated = true;
        mEv.atomCount = 32;
        mEv.atomSinkCount.assign(32, 1u);
        mEv.atomBankedCount.assign(32, 0u);
        mEv.atomDpicCalls.assign(32, 0u);
        mEv.atomDpicOperandBits.assign(32, 0u);
        mEv.atomDpicResultBits.assign(32, 0u);
        mEv.atomHgrWeights.assign(32, {10, 10, 10, 10, 10, 10});
        mEv.pieceOffsets = {0};
        mEv.valueReaderOffsets = {0};
        mEv.demandOffsets.push_back(0);
        for (uint32_t a = 0; a < 32; ++a)
        {
            mEv.demandAtoms.push_back(a);
            mEv.demandOffsets.push_back(static_cast<uint32_t>(mEv.demandAtoms.size()));
            mEv.demandStaticFull.push_back(100);
            mEv.demandFixedRaw0.push_back(100);
            mEv.demandFixedRaw1.push_back(0);
            mEv.demandFixedLeg0.push_back(100);
            mEv.demandFixedLeg1.push_back(0);
            mEv.demandFixedExp0.push_back(6400);
            mEv.demandFixedExp1.push_back(0);
        }
        // Owner atom 0 drives localized eventEdge consumers {1, 2, 3} via zero-work condItems
        mEv.ownerOffsets = {0, 0, 1};
        mEv.ownerAtoms = {0};
        for (uint32_t da : {1u, 2u, 3u})
        {
            mEv.condItems.push_back({.demandId = da, .posOwnerSet = 0, .negOwnerSet = 1, .fixedMask = 0,
                                     .expWork = 0, .rawWork = 0, .legWork = 0});
        }
        std::vector<uint32_t> initAssign(32);
        for (uint32_t a = 0; a < 32; ++a) initAssign[a] = a;
        // Put owner atom 0 in P5, two consumers {1, 2} in P2, and one stray consumer {3} in P7
        initAssign[0] = 5;
        initAssign[1] = 2;
        initAssign[2] = 2;
        initAssign[3] = 7;
        const auto tmpDir = std::filesystem::temp_directory_path() /
            ("grhsim32_negcomp_test_" + std::to_string(static_cast<unsigned long>(::getpid())));
        std::filesystem::create_directories(tmpDir);
        const auto inPath = tmpDir / "in.txt";
        const auto outPath = tmpDir / "out.txt";
        const auto repPath = tmpDir / "rep.json";
        {
            std::ofstream os(inPath);
            for (uint32_t p : initAssign) os << p << "\n";
        }
        const RefinerTopology evTopo(mEv);
        ObjectiveParams evObj = defaultObjectiveParamsForModel(mEv);
        evObj.fusedBarrier = true;
        RefineLimits evLim{};
        evLim.maxPasses = 2;
        std::ostringstream dummyLog;
        runSingleRefineTask(mEv, evTopo, /*isolated=*/0u, /*maxBundleBits=*/256u, evObj, evLim,
                            inPath, outPath, repPath, dummyLog, std::chrono::steady_clock::now());
        const auto fixedAssign = readAssignmentFile(outPath, mEv.atomCount);
        std::filesystem::remove_all(tmpDir);
        const auto afterSum = evaluateFull(mEv, fixedAssign, 0u);
        if (afterSum.negCutPairs != 0u ||
            fixedAssign[0] != fixedAssign[1] || fixedAssign[1] != fixedAssign[2] || fixedAssign[2] != fixedAssign[3])
        {
            throw std::runtime_error("self-test failed: localized negPairs connected-component repair did not co-locate split consumers");
        }
    }
    std::cout << "PASS postcut_refine self-test" << std::endl;
    return 0;
}

void runSingleRefineTask(const ModelData &m,
                         const RefinerTopology &topo,
                         uint32_t isolated,
                         uint32_t maxBundleBits,
                         const ObjectiveParams &objParams,
                         const RefineLimits &lim,
                         const std::filesystem::path &inPath,
                         const std::filesystem::path &outPath,
                         const std::filesystem::path &repPath,
                         std::ostream &logOs,
                         std::chrono::steady_clock::time_point tStart)
{
    const auto initAssign = readAssignmentFile(inPath, m.atomCount);
    IncrementalRefiner ref(m, topo, initAssign, isolated);
    const auto beforeSum = ref.summary();
    const auto beforeBundled = computeBundledExposureFast(m, initAssign, maxBundleBits);
    const auto beforePs = computePhaseScores(
        beforeSum.parts, beforeSum.bundledTotalWords, isolated, objParams, beforeSum.activeTotalWordUnits, beforeSum.negCutPairs);

    const uint64_t maxTotalCommWords = static_cast<uint64_t>(
        std::llround(static_cast<double>(beforeSum.unbundledTotalWords) * (1.0 + lim.commSlackPct / 100.0)));
    const uint64_t maxBundledCommWords = static_cast<uint64_t>(
        std::llround(static_cast<double>(beforeSum.bundledTotalWords) * (1.0 + lim.commSlackPct / 100.0)));
    const uint64_t maxActiveCommWordUnits = static_cast<uint64_t>(
        std::llround(static_cast<double>(beforeSum.activeTotalWordUnits) * (1.0 + lim.activeCommSlackPct / 100.0)));
    uint64_t baseMaxSent = 0, baseMaxRecv = 0, baseMaxStatic = 0, baseSumStatic = 0;
    std::vector<uint64_t> ordInitStatic, ordInitBundledPort;
    for (uint32_t p = isolated; p < kMaxParts; ++p)
    {
        baseMaxSent = std::max(baseMaxSent, beforeSum.parts[p].unbundledSentWords);
        baseMaxRecv = std::max(baseMaxRecv, beforeSum.parts[p].unbundledRecvWords);
        baseMaxStatic = std::max(baseMaxStatic, beforeSum.parts[p].staticFull);
        baseSumStatic += beforeSum.parts[p].staticFull;
        ordInitStatic.push_back(beforeSum.parts[p].staticFull);
        ordInitBundledPort.push_back(beforeSum.parts[p].bundledSentWords + beforeSum.parts[p].bundledRecvWords);
    }
    std::sort(ordInitStatic.begin(), ordInitStatic.end());
    std::sort(ordInitBundledPort.begin(), ordInitBundledPort.end());
    const uint64_t initQ3Static = ordInitStatic.empty() ? baseMaxStatic : ordInitStatic[(3 * ordInitStatic.size()) / 4];
    const uint64_t capSent = static_cast<uint64_t>(
        std::llround(static_cast<double>(baseMaxSent) * (1.0 + lim.endCapSlackPct / 100.0)));
    const uint64_t capRecv = static_cast<uint64_t>(
        std::llround(static_cast<double>(baseMaxRecv) * (1.0 + lim.endCapSlackPct / 100.0)));
    const uint64_t capStatic = static_cast<uint64_t>(
        std::llround(static_cast<double>(baseMaxStatic) * (1.0 + lim.staticCapSlackPct / 100.0)));
    const bool enforceTotalStaticCap =
        m.pgoCalibrated && !ordInitStatic.empty() &&
        (static_cast<double>(baseSumStatic) / static_cast<double>(ordInitStatic.size()) >= 50000.0);
    // Allow +2.5% transient total-static headroom during hill-climbing so valley load-balancing moves
    // can split shared cones before coalescing moves re-compact total static work, while guarding
    // against runaway cone replication.
    const uint64_t maxTotalOrdStatic = baseSumStatic + (baseSumStatic / 40ULL);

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

    uint64_t totalAcceptedMoves = 0;
    uint64_t totalMovedAtoms = 0;
    if (objParams.fusedBarrier && ref.summary().negCutPairs > 0)
    {
        // Group negedge / localized non-primary eventEdge trigger pairs into connected components
        // and co-locate every localized component (size <= 256) into its pinned partition (if unique)
        // or its majority non-isolated partition so single_eval_fused never cuts derived clocks.
        std::unordered_map<uint32_t, uint32_t> ufParent;
        auto ufFind = [&](auto &&self, uint32_t x) -> uint32_t {
            uint32_t &p = ufParent[x];
            if (p == x) return x;
            p = self(self, p);
            return p;
        };
        auto ufEnsure = [&](uint32_t x) {
            ufParent.try_emplace(x, x);
        };
        std::unordered_set<uint32_t> consumerSet;
        for (const auto &[na, da] : ref.negPairs())
        {
            ufEnsure(na);
            ufEnsure(da);
            consumerSet.insert(da);
            const uint32_t ra = ufFind(ufFind, na);
            const uint32_t rb = ufFind(ufFind, da);
            if (ra != rb) ufParent[rb] = ra;
        }
        std::unordered_map<uint32_t, std::vector<uint32_t>> comps;
        for (const auto &[atom, _] : ufParent)
            comps[ufFind(ufFind, atom)].push_back(atom);

        std::vector<uint32_t> compRoots;
        compRoots.reserve(comps.size());
        for (const auto &[root, _] : comps) compRoots.push_back(root);
        std::sort(compRoots.begin(), compRoots.end());

        for (uint32_t root : compRoots)
        {
            auto &members = comps[root];
            if (members.size() <= 1 || members.size() > 256) continue;
            std::sort(members.begin(), members.end());

            uint32_t pinnedPart = UINT32_MAX;
            bool multiplePinned = false;
            std::array<uint32_t, kMaxParts> totalCounts{};
            std::array<uint32_t, kMaxParts> consCounts{};
            for (uint32_t a : members)
            {
                const uint32_t p = ref.assignment()[a];
                if (ref.isHardPinned(a))
                {
                    if (pinnedPart == UINT32_MAX) pinnedPart = p;
                    else if (pinnedPart != p) multiplePinned = true;
                }
                if (p < kMaxParts)
                {
                    ++totalCounts[p];
                    if (consumerSet.contains(a)) ++consCounts[p];
                }
            }
            uint32_t targetP = UINT32_MAX;
            if (!multiplePinned && pinnedPart != UINT32_MAX && pinnedPart >= isolated)
            {
                targetP = pinnedPart;
            }
            else
            {
                for (uint32_t p = isolated; p < kMaxParts; ++p)
                {
                    if (totalCounts[p] == 0) continue;
                    if (targetP == UINT32_MAX ||
                        consCounts[p] > consCounts[targetP] ||
                        (consCounts[p] == consCounts[targetP] && totalCounts[p] > totalCounts[targetP]))
                    {
                        targetP = p;
                    }
                }
            }
            if (targetP == UINT32_MAX || targetP < isolated) continue;

            std::unordered_map<uint32_t, std::vector<uint32_t>> bySrc;
            for (uint32_t a : members)
            {
                if (ref.isHardPinned(a)) continue;
                const uint32_t sp = ref.assignment()[a];
                if (sp < isolated || sp == targetP) continue;
                bySrc[sp].push_back(a);
            }
            for (auto &[sp, batch] : bySrc)
            {
                ref.moveAtoms(batch, sp, targetP);
                ++totalAcceptedMoves;
                totalMovedAtoms += batch.size();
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
        double ordMeanSf = 0.0;
        if (ordN >= 16u)
        {
            double sSf = 0.0;
            for (uint32_t p = isolated; p < kMaxParts; ++p)
                sSf += static_cast<double>(parts[p].staticFull);
            ordMeanSf = sSf / static_cast<double>(ordN);
        }
        std::array<double, kMaxParts> staticFloor{};
        for (uint32_t p = isolated; p < kMaxParts; ++p)
        {
            const auto &pm = parts[p];
            const double sf = static_cast<double>(pm.staticFull);
            const double dpicBits = static_cast<double>(pm.dpicOperandBits + pm.dpicResultBits);
            staticFloor[p] = objParams.alphaRaw * sf
                           + pgoBundledRecvOverflowHinge(pm.bundledRecvWords,
                                                         ordMeanSf,
                                                         objParams.pgoBitmaskBoundary)
                           + objParams.bankedRowOps * static_cast<double>(pm.banked)
                           + pgoBankedOverflowHinge(pm.banked, ordMeanSf)
                           + objParams.gammaDpic * dpicBits
                           + objParams.pgoSendCommScale * (0.20 * static_cast<double>(pm.uniqueSentWords))
                           + objParams.pgoRecvCommScale * pgoStaticRecvBasis(pm.bundledRecvWords,
                                                                             pm.unbundledRecvWords,
                                                                             objParams.pgoBitmaskBoundary);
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
            if (!hasDpic && totExp < 64 * 16) continue;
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
            bool stillInSrc = true;
            for (uint32_t a : c.atoms)
                if (ref.assignment()[a] != c.src) { stillInSrc = false; break; }
            if (!stillInSrc) continue;
            if (!seenSlices.insert(c.atoms).second) continue;
            ++evaluatedGroups;

            const double srcLoad = curPs.load0[c.src] + curPs.load1[c.src];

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

                std::array<uint32_t, kMaxParts> valConn{};
                ref.accumulateSliceValConn(c.atoms, valConn);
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

                {
                    std::array<uint32_t, kMaxParts> valConn{};
                    ref.accumulateSliceValConn(c.atoms, valConn);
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

                for (auto it = ordParts.rbegin(); it != ordParts.rend() && nDst < 7; ++it)
                    addDst(*it);
            }

            if (nDst == 0) continue;

            uint32_t bestDst = UINT32_MAX;
            PhaseScores bestPs = curPs;
            bool bestWasCoalesce = false;
            const double bucketScalarCeiling = std::max(dstCeiling, 1.12 * curMean);
            const uint64_t curNegCutPairs = ref.summary().negCutPairs;

            uint32_t candDstMask = 0u;
            for (uint32_t k = 0; k < nDst; ++k) candDstMask |= (1u << dstList[k]);
            ref.prepareSlice(c.atoms, c.src, candDstMask);

            for (uint32_t k = 0; k < nDst; ++k)
            {
                const uint32_t dst = dstList[k];
                const bool isCoalesce = (ref.demOcc(c.demand, dst) > 0) && (c.sliceDpicBits == 0);
                ++probedMoves;
                ref.probePreparedSlice(dst);

                const auto &sAfter = ref.summary();
                const auto &pSrcA = sAfter.parts[c.src];
                const auto &pDstA = sAfter.parts[dst];
                const uint64_t moveStaticCap = (isCoalesce || m.pgoCalibrated) ? capStatic : initQ3Static;
                const bool activeCommOk =
                    !m.pgoCalibrated || (sAfter.activeTotalWordUnits <= maxActiveCommWordUnits);
                const bool negCutOk =
                    !objParams.fusedBarrier || (sAfter.negCutPairs <= curNegCutPairs);
                uint64_t candTotalOrdStatic = 0;
                if (enforceTotalStaticCap)
                {
                    for (uint32_t p = isolated; p < kMaxParts; ++p)
                        candTotalOrdStatic += sAfter.parts[p].staticFull;
                }
                const bool withinCaps =
                    (isCoalesce || isValley[dst] != 0) &&
                    activeCommOk &&
                    negCutOk &&
                    (!enforceTotalStaticCap || candTotalOrdStatic <= maxTotalOrdStatic) &&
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
                    const double tightValleyCap = std::min(bucketScalarCeiling, 1.050 * curMean);
                    const double tightCoalesceCap = std::max(1.035 * curMean, curPs.maxCombined - 1e-6);
                    const bool envAndPeakOk = bucketMode
                        ? (candPs.envCombined <= curPs.envCombined + 1e-6 &&
                           dstComb <= (isCoalesce ? tightCoalesceCap : tightValleyCap))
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
                ref.revertProbe();
            }

            if (bestDst != UINT32_MAX)
            {
                ref.commitPreparedSlice(bestDst);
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

        logOs << "REFINE_PASS pass=" << (pass + 1)
              << " accepted=" << passAccepted
              << " max0=" << curPs.max0 << "(P" << curPs.maxPart0 << ")"
              << " max1=" << curPs.max1 << "(P" << curPs.maxPart1 << ")"
              << " maxComb=" << curPs.maxCombined << "(P" << curPs.maxPartCombined << ")"
              << " env_comb=" << curPs.envCombined
              << " env_sum=" << (curPs.env0 + curPs.env1)
              << " sum_all=" << curPs.sumAll
              << " unbundled_words=" << ref.summary().unbundledTotalWords << '\n';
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

    const auto afterBundled = computeBundledExposureFast(m, ref.assignment(), maxBundleBits);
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

    logOs << "REFINE_DONE elapsed_s=" << sec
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
                "  postcut_refine select-seed <model.bin> <isolated> <max_bundle_bits> <out.json> [--threads T] [--ccx-groups G] [--ccx-host-lane L] [--ccx-cross-weight W] <seed0.txt> [...]\n"
                "  postcut_refine refine <model.bin> <isolated> <max_bundle_bits> <in.txt> <out.txt> <report.json> [options]\n"
                "  postcut_refine refine-batch <model.bin> <isolated> <max_bundle_bits> <tasks.tsv> [--threads T] [options]\n"
                "  postcut_refine cluster-ccx <model.bin> <isolated> <in.txt> <out.txt> <report.json> [--groups 4] [--host-lane 9]");
        }

        const std::string_view mode(argv[1]);
        const auto tStart = std::chrono::steady_clock::now();
        const ModelData m = readBinaryModel(argv[2]);
        const uint32_t isolated = static_cast<uint32_t>(std::stoul(argv[3]));
        if (mode == "cluster-ccx")
        {
            if (argc < 7)
                throw std::runtime_error("cluster-ccx requires <model.bin> <isolated> <in.txt> <out.txt> <report.json> [--groups 4] [--host-lane 9]");
            const std::filesystem::path inPath(argv[4]);
            const std::filesystem::path outPath(argv[5]);
            const std::filesystem::path repPath(argv[6]);
            uint32_t groups = 4u;
            uint32_t hostLane = 9u;
            for (int i = 7; i < argc; ++i)
            {
                const std::string_view arg(argv[i]);
                if (arg == "--groups" && i + 1 < argc) groups = static_cast<uint32_t>(std::stoul(argv[++i]));
                else if (arg == "--host-lane" && i + 1 < argc) hostLane = static_cast<uint32_t>(std::stoul(argv[++i]));
                else throw std::runtime_error("unknown cluster-ccx option: " + std::string(arg));
            }
            const auto inAssign = readAssignmentFile(inPath, m.atomCount);
            const auto res = clusterPartitionsForCcx(m, inAssign, groups, hostLane);
            std::vector<uint32_t> outAssign(m.atomCount);
            for (uint32_t a = 0; a < m.atomCount; ++a)
                outAssign[a] = res.oldToNew[inAssign[a]];
            writeAssignmentFile(outPath, outAssign);

            const double beforeActPct = (res.totalActiveComm > 0.0) ? (100.0 * res.intraActiveBefore / res.totalActiveComm) : 0.0;
            const double afterActPct = (res.totalActiveComm > 0.0) ? (100.0 * res.intraActiveAfter / res.totalActiveComm) : 0.0;
            const double crossBefore = std::max(0.0, res.totalActiveComm - res.intraActiveBefore);
            const double crossAfter = std::max(0.0, res.totalActiveComm - res.intraActiveAfter);
            const double crossRedPct = (crossBefore > 1e-9) ? (100.0 * (crossBefore - crossAfter) / crossBefore) : 0.0;
            const double beforeStatPct = (res.totalStaticComm > 0.0) ? (100.0 * res.intraStaticBefore / res.totalStaticComm) : 0.0;
            const double afterStatPct = (res.totalStaticComm > 0.0) ? (100.0 * res.intraStaticAfter / res.totalStaticComm) : 0.0;

            std::filesystem::create_directories(repPath.parent_path());
            std::ofstream os(repPath, std::ios::trunc);
            const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - tStart).count();
            os << std::fixed << std::setprecision(4);
            os << "{\n";
            os << "  \"elapsed_s\": " << sec << ",\n";
            os << "  \"isolated_input\": " << isolated << ",\n";
            os << "  \"groups\": " << res.groups << ",\n";
            os << "  \"group_size\": " << res.groupSize << ",\n";
            os << "  \"host_lane\": " << res.hostLane << ",\n";
            os << "  \"host_lane_orig_part\": " << res.hostLaneOrigPart << ",\n";
            os << "  \"total_active_comm\": " << res.totalActiveComm << ",\n";
            os << "  \"intra_ccx_active_before_pct\": " << beforeActPct << ",\n";
            os << "  \"intra_ccx_active_after_pct\": " << afterActPct << ",\n";
            os << "  \"cross_ccx_active_reduction_pct\": " << crossRedPct << ",\n";
            os << "  \"intra_ccx_static_before_pct\": " << beforeStatPct << ",\n";
            os << "  \"intra_ccx_static_after_pct\": " << afterStatPct << ",\n";
            os << "  \"old_to_new\": [";
            for (uint32_t p = 0; p < kMaxParts; ++p) os << (p ? ", " : "") << res.oldToNew[p];
            os << "],\n  \"new_to_old\": [";
            for (uint32_t p = 0; p < kMaxParts; ++p) os << (p ? ", " : "") << res.newToOld[p];
            os << "]\n}\n";
            std::cout << "CLUSTER_CCX_DONE elapsed_s=" << sec
                      << " groups=" << res.groups
                      << " intra_act=" << beforeActPct << "%->" << afterActPct << "%"
                      << " cross_red=" << crossRedPct << "%"
                      << " host_lane=" << res.hostLane << "(orig P" << res.hostLaneOrigPart << ")"
                      << std::endl;
            return 0;
        }
        const uint32_t maxBundleBits = static_cast<uint32_t>(std::stoul(argv[4]));
        ObjectiveParams objParams = defaultObjectiveParamsForModel(m);

        if (mode == "audit")
        {
            if (argc != 7 && !(argc == 8 && std::string_view(argv[7]) == "--fused-barrier"))
                throw std::runtime_error("audit requires 5 arguments [--fused-barrier]");
            if (argc == 8) objParams.fusedBarrier = true;
            const auto assign = readAssignmentFile(argv[5], m.atomCount);
            const auto sum = evaluateFull(m, assign, isolated);
            const auto bundled = computeBundledExposureFast(m, assign, maxBundleBits);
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

            uint32_t numThreads = std::max<uint32_t>(1u, std::min<uint32_t>(16u, std::thread::hardware_concurrency()));
            uint32_t ccxGroups = 0u;
            uint32_t ccxHostLane = 9u;
            double ccxCrossWeight = -1.0; // < 0 => auto (0.40 * commWeight when ccxGroups >= 2)
            std::vector<std::string> assignPaths;
            for (int i = 6; i < argc; ++i)
            {
                const std::string_view arg(argv[i]);
                if (arg == "--fused-barrier") objParams.fusedBarrier = true;
                else if (arg == "--threads" && i + 1 < argc) numThreads = std::max<uint32_t>(1u, static_cast<uint32_t>(std::stoul(argv[++i])));
                else if (arg == "--ccx-groups" && i + 1 < argc) ccxGroups = static_cast<uint32_t>(std::stoul(argv[++i]));
                else if (arg == "--ccx-host-lane" && i + 1 < argc) ccxHostLane = static_cast<uint32_t>(std::stoul(argv[++i]));
                else if (arg == "--ccx-cross-weight" && i + 1 < argc) ccxCrossWeight = std::stod(argv[++i]);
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
            const bool useCcx = (ccxGroups >= 2u);
            // Physical calibration: postcut commPenalty charges 0.15 per chip-wide active word (~4.8 / 32 per partition);
            // adding 0.03 per post-clustering chip-wide cross-CCX active word (~1.0 / 32 per partition, +20% fabric
            // tie-breaker) breaks near-ties toward higher intra-CCX locality without overriding per-partition primaryEnv.
            const double autoCcxUnit = objParams.pgoLedger ? 0.03 : 0.40;
            const double effCcxCrossWeight = useCcx
                ? ((ccxCrossWeight >= 0.0) ? ccxCrossWeight : (autoCcxUnit * objParams.commWeight))
                : 0.0;

            struct SeedEval
            {
                int index = 0;
                std::string path;
                AssignmentSummary sum;
                grhsim32::CutExposure bundled;
                PhaseScores ps;
                bool hasCcx = false;
                double ccxTotalActive = 0.0;
                double ccxCrossActive = 0.0;
                double ccxIntraAfterPct = 0.0;
                double selectionObjective = 0.0;
            };
            auto evalOneSeed = [&](std::size_t idx) -> SeedEval {
                const auto assign = readAssignmentFile(assignPaths[idx], m.atomCount);
                auto sum = evaluateFull(m, assign, isolated);
                auto bundled = computeBundledExposureFast(m, assign, maxBundleBits);
                auto ps = computePhaseScores(sum.parts, bundled.words, isolated, objParams, sum.activeTotalWordUnits, sum.negCutPairs);
                SeedEval se{static_cast<int>(idx), assignPaths[idx], std::move(sum), std::move(bundled), ps};
                if (useCcx)
                {
                    const auto ccxRes = clusterPartitionsForCcx(m, assign, ccxGroups, ccxHostLane);
                    se.hasCcx = true;
                    se.ccxTotalActive = ccxRes.totalActiveComm;
                    se.ccxCrossActive = std::max(0.0, ccxRes.totalActiveComm - ccxRes.intraActiveAfter);
                    se.ccxIntraAfterPct = (ccxRes.totalActiveComm > 0.0)
                        ? (100.0 * ccxRes.intraActiveAfter / ccxRes.totalActiveComm)
                        : 0.0;
                }
                const double km1Penalty = objParams.pgoLedger
                    ? (0.00022 * static_cast<double>(se.sum.pieceKm1))
                    : 0.0;
                const double peakPenalty = (objParams.pgoLedger && objParams.fusedBarrier)
                    ? (0.25 * se.ps.maxCombined)
                    : 0.0;
                se.selectionObjective = se.ps.objective + effCcxCrossWeight * se.ccxCrossActive + km1Penalty + peakPenalty;
                return se;
            };
            std::vector<SeedEval> seeds(assignPaths.size());
            const uint32_t nWorkers = std::min<uint32_t>(numThreads, static_cast<uint32_t>(assignPaths.size()));
            if (nWorkers <= 1u)
            {
                for (std::size_t idx = 0; idx < assignPaths.size(); ++idx)
                    seeds[idx] = evalOneSeed(idx);
            }
            else
            {
                std::atomic<std::size_t> nextIdx{0};
                std::mutex errMu;
                std::exception_ptr firstErr;
                std::vector<std::thread> workers;
                workers.reserve(nWorkers);
                for (uint32_t w = 0; w < nWorkers; ++w)
                {
                    workers.emplace_back([&]() {
                        try
                        {
                            while (true)
                            {
                                const std::size_t idx = nextIdx.fetch_add(1, std::memory_order_relaxed);
                                if (idx >= assignPaths.size()) break;
                                seeds[idx] = evalOneSeed(idx);
                            }
                        }
                        catch (...)
                        {
                            std::lock_guard<std::mutex> lk(errMu);
                            if (!firstErr) firstErr = std::current_exception();
                        }
                    });
                }
                for (auto &t : workers) t.join();
                if (firstErr) std::rethrow_exception(firstErr);
            }

            int bestMaterialized = -1, bestKm1 = -1;
            const bool anyFeasible = std::any_of(seeds.begin(), seeds.end(), [](const SeedEval &se) {
                return se.sum.hgrCapacityFeasible;
            });
            for (std::size_t i = 0; i < seeds.size(); ++i)
            {
                if (anyFeasible && !seeds[i].sum.hgrCapacityFeasible) continue;
                if (bestMaterialized < 0 || seeds[i].selectionObjective < seeds[bestMaterialized].selectionObjective)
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
            os << "  \"ccx_groups\": " << ccxGroups << ",\n";
            os << "  \"ccx_cross_weight\": " << effCcxCrossWeight << ",\n";
            os << "  \"selected_materialized_index\": " << bestMaterialized << ",\n";
            os << "  \"selected_materialized_path\": \"" << seeds[bestMaterialized].path << "\",\n";
            os << "  \"selected_km1_index\": " << bestKm1 << ",\n";
            os << "  \"selected_km1_path\": \"" << seeds[bestKm1].path << "\",\n";
            os << "  \"seeds\": [\n";
            for (std::size_t i = 0; i < seeds.size(); ++i)
            {
                os << "    {\"index\": " << seeds[i].index
                   << ", \"path\": \"" << seeds[i].path << "\""
                   << ", \"selection_objective\": " << seeds[i].selectionObjective;
                if (seeds[i].hasCcx)
                {
                    os << ", \"ccx_total_active_comm\": " << seeds[i].ccxTotalActive
                       << ", \"ccx_cross_active_comm\": " << seeds[i].ccxCrossActive
                       << ", \"ccx_intra_active_after_pct\": " << seeds[i].ccxIntraAfterPct;
                }
                os << ", \"summary\": ";
                writeSummaryJson(os, seeds[i].sum, seeds[i].ps, seeds[i].bundled, isolated);
                os << "}" << (i + 1 < seeds.size() ? "," : "") << "\n";
            }
            os << "  ]\n}\n";
            const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - tStart).count();
            std::cout << "SELECT_SEED_DONE elapsed_s=" << sec
                      << " materialized_winner=" << bestMaterialized
                      << " km1_winner=" << bestKm1;
            if (seeds[bestMaterialized].hasCcx)
            {
                std::cout << " ccx_intra_pct=" << seeds[bestMaterialized].ccxIntraAfterPct
                          << " ccx_cross=" << seeds[bestMaterialized].ccxCrossActive;
            }
            std::cout << std::endl;
            return 0;
        }

        if (mode == "refine" || mode == "refine-batch")
        {
            RefineLimits lim = defaultRefineLimitsForModel(m);
            uint32_t numThreads = std::max<uint32_t>(1u, std::min<uint32_t>(16u, std::thread::hardware_concurrency()));
            const int optStart = (mode == "refine") ? 8 : 6;
            if (mode == "refine" && argc < 8)
                throw std::runtime_error("refine requires <in.txt> <out.txt> <report.json>");
            if (mode == "refine-batch" && argc < 6)
                throw std::runtime_error("refine-batch requires <tasks.tsv>");

            for (int i = optStart; i < argc; ++i)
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
                else if (arg == "--threads" && i + 1 < argc) numThreads = std::max<uint32_t>(1u, static_cast<uint32_t>(std::stoul(argv[++i])));
                else throw std::runtime_error("unknown refine option: " + std::string(arg));
            }

            const RefinerTopology topo(m);
            if (mode == "refine")
            {
                runSingleRefineTask(m, topo, isolated, maxBundleBits, objParams, lim,
                                    argv[5], argv[6], argv[7], std::cout, tStart);
                return 0;
            }

            // refine-batch: share ONE ModelData + ONE RefinerTopology across worker threads
            struct BatchTask
            {
                std::filesystem::path inPath, outPath, repPath, logPath;
            };
            std::vector<BatchTask> tasks;
            {
                std::ifstream tis(argv[5]);
                if (!tis) throw std::runtime_error("cannot open refine-batch tasks file: " + std::string(argv[5]));
                std::string line;
                while (std::getline(tis, line))
                {
                    if (line.empty()) continue;
                    std::istringstream ls(line);
                    std::string a, b, c, d;
                    if (!std::getline(ls, a, '\t') || !std::getline(ls, b, '\t') || !std::getline(ls, c, '\t'))
                        throw std::runtime_error("invalid refine-batch TSV row: " + line);
                    std::getline(ls, d, '\t');
                    tasks.push_back({a, b, c, d});
                }
            }
            if (tasks.empty())
                throw std::runtime_error("refine-batch tasks file is empty");

            const uint32_t nWorkers = std::min<uint32_t>(numThreads, static_cast<uint32_t>(tasks.size()));
            std::atomic<std::size_t> nextTask{0};
            std::mutex errMu;
            std::exception_ptr firstErr;
            std::vector<std::thread> workers;
            workers.reserve(nWorkers);
            for (uint32_t w = 0; w < nWorkers; ++w)
            {
                workers.emplace_back([&]() {
                    try
                    {
                        while (true)
                        {
                            const std::size_t ti = nextTask.fetch_add(1, std::memory_order_relaxed);
                            if (ti >= tasks.size()) break;
                            const auto &tk = tasks[ti];
                            const auto tkStart = std::chrono::steady_clock::now();
                            if (!tk.logPath.empty())
                            {
                                if (!tk.logPath.parent_path().empty())
                                    std::filesystem::create_directories(tk.logPath.parent_path());
                                std::ofstream lf(tk.logPath, std::ios::trunc);
                                runSingleRefineTask(m, topo, isolated, maxBundleBits, objParams, lim,
                                                    tk.inPath, tk.outPath, tk.repPath, lf, tkStart);
                            }
                            else
                            {
                                std::ostringstream sink;
                                runSingleRefineTask(m, topo, isolated, maxBundleBits, objParams, lim,
                                                    tk.inPath, tk.outPath, tk.repPath, sink, tkStart);
                            }
                        }
                    }
                    catch (...)
                    {
                        std::lock_guard<std::mutex> lk(errMu);
                        if (!firstErr) firstErr = std::current_exception();
                    }
                });
            }
            for (auto &t : workers) t.join();
            if (firstErr) std::rethrow_exception(firstErr);

            const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - tStart).count();
            std::cout << "REFINE_BATCH_DONE tasks=" << tasks.size()
                      << " threads=" << nWorkers
                      << " elapsed_s=" << sec << std::endl;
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
