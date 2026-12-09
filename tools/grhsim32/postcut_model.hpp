#pragma once

#include "communication_score.hpp"
#include "transform/repcut_assignment_model.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <span>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace postcut
{

inline constexpr char kMagic[16] = {'G', 'R', 'H', 'S', 'I', 'M', '_', 'P',
                                    'O', 'S', 'T', 'C', 'U', 'T', '1', '\0'};
inline constexpr char kMagicV2[16] = {'G', 'R', 'H', 'S', 'I', 'M', '_', 'P',
                                      'O', 'S', 'T', 'C', 'U', 'T', '2', '\0'};
inline constexpr char kMagicV3[16] = {'G', 'R', 'H', 'S', 'I', 'M', '_', 'P',
                                      'O', 'S', 'T', 'C', 'U', 'T', '3', '\0'};
inline constexpr uint32_t kMaxParts = 32;
inline constexpr uint32_t kFlipRateScale = 1024;

struct CondItem
{
    uint32_t demandId = 0;
    uint32_t posOwnerSet = 0; // 0 = empty
    uint32_t negOwnerSet = 0; // 0 = empty
    uint8_t fixedMask = 0;    // bit 0: Phase 0 unconditional; bit 1: Phase 1 unconditional
    uint8_t pad0 = 0;
    uint16_t pad1 = 0;
    uint64_t expWork = 0;     // scaled by 64 (static_sparsity::kFixedPointScale)
    uint64_t rawWork = 0;     // un-discounted full compute work (work[0]+work[1]+work[2])
    uint64_t legWork = 0;     // legacy compute work (work[0])
};

struct ValueEntry
{
    uint64_t key = 0;
    uint32_t writerAtom = wolvrix::lib::transform::kRepcutNoAtom;
    uint32_t inferredOwner = wolvrix::lib::transform::kRepcutNoAtom;
    uint64_t width = 0;
};

struct ModelData
{
    uint32_t atomCount = 0;

    // Per-atom structural attributes (length = atomCount)
    std::vector<uint32_t> atomSinkCount;
    std::vector<uint32_t> atomBankedCount;
    std::vector<uint32_t> atomDpicCalls;
    std::vector<uint32_t> atomDpicOperandBits;
    std::vector<uint32_t> atomDpicResultBits;
    std::vector<std::array<uint64_t, 6>> atomHgrWeights;

    // Demands CSR (demandCount)
    std::vector<uint32_t> demandOffsets; // size = demandCount + 1
    std::vector<uint32_t> demandAtoms;
    std::vector<uint64_t> demandFixedExp0;
    std::vector<uint64_t> demandFixedExp1;
    std::vector<uint64_t> demandFixedRaw0;
    std::vector<uint64_t> demandFixedRaw1;
    std::vector<uint64_t> demandFixedLeg0;
    std::vector<uint64_t> demandFixedLeg1;
    std::vector<uint64_t> demandStaticFull;

    // Canonical owner-atom sets CSR (ownerSet 0 is always empty)
    std::vector<uint32_t> ownerOffsets; // size = ownerSetCount + 1
    std::vector<uint32_t> ownerAtoms;

    // Phase-conditional compute items (deduplicated by (demandId, posOwnerSet, negOwnerSet, fixedMask))
    std::vector<CondItem> condItems;

    // Multi-atom piece hyperedges CSR (for exact piece_km1 tracking)
    std::vector<uint32_t> pieceOffsets; // size = pieceCount + 1
    std::vector<uint32_t> pieceAtoms;
    std::vector<uint32_t> pieceWeights;

    // Normalized directed state/effect values CSR (for exact communication tracking)
    std::vector<ValueEntry> values;
    std::vector<uint32_t> valueReaderOffsets; // size = values.size() + 1
    std::vector<uint32_t> valueReaderAtoms;

    // Inferred read-only owners (rare; 1 in XiangShan)
    std::vector<wolvrix::lib::transform::RepcutInferredOwner> inferredOwners;

    // Optional PGO-calibrated extensions (POSTCUT2/POSTCUT3; completely omitted in POSTCUT1)
    bool pgoCalibrated = false;
    double pgoGammaDpic = 6.5;
    double pgoBankedRowOps = 4.0;
    double pgoRecvCommScale = 1.0; // calibrated multiplier on receiver-pull comm cost (POSTCUT3)
    double pgoSendCommScale = 1.0; // calibrated multiplier on sender-publish comm cost (POSTCUT3)
    std::vector<uint16_t> valueFlipRateQ; // size == values.size(), quantized in 1/1024 units [1..1024]

    uint32_t demandCount() const { return demandOffsets.empty() ? 0u : static_cast<uint32_t>(demandOffsets.size() - 1); }
    uint32_t ownerSetCount() const { return ownerOffsets.empty() ? 0u : static_cast<uint32_t>(ownerOffsets.size() - 1); }
    uint32_t pieceCount() const { return pieceOffsets.empty() ? 0u : static_cast<uint32_t>(pieceOffsets.size() - 1); }
    uint32_t valueCount() const { return static_cast<uint32_t>(values.size()); }

    std::span<const uint32_t> demandSpan(uint32_t d) const
    {
        return {demandAtoms.data() + demandOffsets[d], demandOffsets[d + 1] - demandOffsets[d]};
    }
    std::span<const uint32_t> ownerSpan(uint32_t s) const
    {
        return {ownerAtoms.data() + ownerOffsets[s], ownerOffsets[s + 1] - ownerOffsets[s]};
    }
    std::span<const uint32_t> pieceSpan(uint32_t p) const
    {
        return {pieceAtoms.data() + pieceOffsets[p], pieceOffsets[p + 1] - pieceOffsets[p]};
    }
    std::span<const uint32_t> valueReaders(uint32_t v) const
    {
        return {valueReaderAtoms.data() + valueReaderOffsets[v], valueReaderOffsets[v + 1] - valueReaderOffsets[v]};
    }
};

namespace detail_io
{
template <typename T>
inline void writePod(std::ostream &os, const T &val)
{
    static_assert(std::is_trivially_copyable_v<T>);
    os.write(reinterpret_cast<const char *>(&val), sizeof(T));
}

template <typename T>
inline T readPod(std::istream &is)
{
    static_assert(std::is_trivially_copyable_v<T>);
    T val{};
    is.read(reinterpret_cast<char *>(&val), sizeof(T));
    if (!is) throw std::runtime_error("unexpected EOF reading postcut model");
    return val;
}

template <typename T>
inline void writeVec(std::ostream &os, const std::vector<T> &vec)
{
    static_assert(std::is_trivially_copyable_v<T>);
    const uint64_t n = vec.size();
    writePod(os, n);
    if (n > 0)
        os.write(reinterpret_cast<const char *>(vec.data()), static_cast<std::streamsize>(n * sizeof(T)));
}

template <typename T>
inline void readVec(std::istream &is, std::vector<T> &vec)
{
    static_assert(std::is_trivially_copyable_v<T>);
    const uint64_t n = readPod<uint64_t>(is);
    vec.resize(static_cast<std::size_t>(n));
    if (n > 0)
    {
        is.read(reinterpret_cast<char *>(vec.data()), static_cast<std::streamsize>(n * sizeof(T)));
        if (!is) throw std::runtime_error("unexpected EOF reading postcut vector");
    }
}
} // namespace detail_io

inline void writeBinaryModel(const ModelData &m, const std::filesystem::path &path)
{
    std::filesystem::create_directories(path.parent_path());
    std::ofstream os(path, std::ios::binary | std::ios::trunc);
    if (!os) throw std::runtime_error("cannot open postcut model for write: " + path.string());
    const bool useV3 = m.pgoCalibrated && (m.pgoRecvCommScale != 1.0 || m.pgoSendCommScale != 1.0);
    os.write(useV3 ? kMagicV3 : (m.pgoCalibrated ? kMagicV2 : kMagic), sizeof(kMagic));
    detail_io::writePod(os, m.atomCount);

    detail_io::writeVec(os, m.atomSinkCount);
    detail_io::writeVec(os, m.atomBankedCount);
    detail_io::writeVec(os, m.atomDpicCalls);
    detail_io::writeVec(os, m.atomDpicOperandBits);
    detail_io::writeVec(os, m.atomDpicResultBits);
    detail_io::writeVec(os, m.atomHgrWeights);

    detail_io::writeVec(os, m.demandOffsets);
    detail_io::writeVec(os, m.demandAtoms);
    detail_io::writeVec(os, m.demandFixedExp0);
    detail_io::writeVec(os, m.demandFixedExp1);
    detail_io::writeVec(os, m.demandFixedRaw0);
    detail_io::writeVec(os, m.demandFixedRaw1);
    detail_io::writeVec(os, m.demandFixedLeg0);
    detail_io::writeVec(os, m.demandFixedLeg1);
    detail_io::writeVec(os, m.demandStaticFull);

    detail_io::writeVec(os, m.ownerOffsets);
    detail_io::writeVec(os, m.ownerAtoms);
    detail_io::writeVec(os, m.condItems);

    detail_io::writeVec(os, m.pieceOffsets);
    detail_io::writeVec(os, m.pieceAtoms);
    detail_io::writeVec(os, m.pieceWeights);

    detail_io::writeVec(os, m.values);
    detail_io::writeVec(os, m.valueReaderOffsets);
    detail_io::writeVec(os, m.valueReaderAtoms);

    const uint64_t infCount = m.inferredOwners.size();
    detail_io::writePod(os, infCount);
    for (const auto &inf : m.inferredOwners)
    {
        const uint64_t uCount = inf.userAtoms.size();
        detail_io::writePod(os, uCount);
        for (const auto &ua : inf.userAtoms)
            detail_io::writeVec(os, ua);
    }
    if (m.pgoCalibrated)
    {
        detail_io::writePod(os, m.pgoGammaDpic);
        detail_io::writePod(os, m.pgoBankedRowOps);
        detail_io::writeVec(os, m.valueFlipRateQ);
        if (useV3)
        {
            detail_io::writePod(os, m.pgoRecvCommScale);
            detail_io::writePod(os, m.pgoSendCommScale);
        }
    }
    if (!os) throw std::runtime_error("failed writing postcut model: " + path.string());
}

inline ModelData readBinaryModel(const std::filesystem::path &path)
{
    std::ifstream is(path, std::ios::binary);
    if (!is) throw std::runtime_error("cannot open postcut model: " + path.string());
    char magic[sizeof(kMagic)]{};
    is.read(magic, sizeof(magic));
    const bool isV1 = is && (std::memcmp(magic, kMagic, sizeof(kMagic)) == 0);
    const bool isV2 = is && (std::memcmp(magic, kMagicV2, sizeof(kMagicV2)) == 0);
    const bool isV3 = is && (std::memcmp(magic, kMagicV3, sizeof(kMagicV3)) == 0);
    if (!isV1 && !isV2 && !isV3)
        throw std::runtime_error("invalid postcut model magic: " + path.string());

    ModelData m;
    m.pgoCalibrated = isV2 || isV3;
    m.atomCount = detail_io::readPod<uint32_t>(is);

    detail_io::readVec(is, m.atomSinkCount);
    detail_io::readVec(is, m.atomBankedCount);
    detail_io::readVec(is, m.atomDpicCalls);
    detail_io::readVec(is, m.atomDpicOperandBits);
    detail_io::readVec(is, m.atomDpicResultBits);
    detail_io::readVec(is, m.atomHgrWeights);

    detail_io::readVec(is, m.demandOffsets);
    detail_io::readVec(is, m.demandAtoms);
    detail_io::readVec(is, m.demandFixedExp0);
    detail_io::readVec(is, m.demandFixedExp1);
    detail_io::readVec(is, m.demandFixedRaw0);
    detail_io::readVec(is, m.demandFixedRaw1);
    detail_io::readVec(is, m.demandFixedLeg0);
    detail_io::readVec(is, m.demandFixedLeg1);
    detail_io::readVec(is, m.demandStaticFull);

    detail_io::readVec(is, m.ownerOffsets);
    detail_io::readVec(is, m.ownerAtoms);
    if (std::any_of(m.ownerAtoms.begin(), m.ownerAtoms.end(), [&](uint32_t a) { return a >= m.atomCount; }))
    {
        const uint32_t nOwn = m.ownerSetCount();
        std::vector<uint32_t> cleanOffsets(nOwn + 1, 0u);
        std::vector<uint32_t> cleanAtoms;
        cleanAtoms.reserve(m.ownerAtoms.size());
        for (uint32_t s = 0; s < nOwn; ++s)
        {
            cleanOffsets[s] = static_cast<uint32_t>(cleanAtoms.size());
            for (uint32_t a : m.ownerSpan(s))
                if (a < m.atomCount) cleanAtoms.push_back(a);
        }
        cleanOffsets[nOwn] = static_cast<uint32_t>(cleanAtoms.size());
        m.ownerOffsets = std::move(cleanOffsets);
        m.ownerAtoms = std::move(cleanAtoms);
    }
    detail_io::readVec(is, m.condItems);

    detail_io::readVec(is, m.pieceOffsets);
    detail_io::readVec(is, m.pieceAtoms);
    detail_io::readVec(is, m.pieceWeights);

    detail_io::readVec(is, m.values);
    detail_io::readVec(is, m.valueReaderOffsets);
    detail_io::readVec(is, m.valueReaderAtoms);

    const uint64_t infCount = detail_io::readPod<uint64_t>(is);
    m.inferredOwners.resize(static_cast<std::size_t>(infCount));
    for (auto &inf : m.inferredOwners)
    {
        const uint64_t uCount = detail_io::readPod<uint64_t>(is);
        inf.userAtoms.resize(static_cast<std::size_t>(uCount));
        for (auto &ua : inf.userAtoms)
            detail_io::readVec(is, ua);
    }
    if (isV2 || isV3)
    {
        m.pgoGammaDpic = detail_io::readPod<double>(is);
        m.pgoBankedRowOps = detail_io::readPod<double>(is);
        detail_io::readVec(is, m.valueFlipRateQ);
        if (!m.valueFlipRateQ.empty() && m.valueFlipRateQ.size() != m.values.size())
            throw std::runtime_error("POSTCUT2/3 valueFlipRateQ length mismatch");
        if (isV3)
        {
            m.pgoRecvCommScale = detail_io::readPod<double>(is);
            m.pgoSendCommScale = detail_io::readPod<double>(is);
        }
    }
    return m;
}

inline wolvrix::lib::transform::RepcutAssignmentEvaluator buildCommunicationEvaluator(const ModelData &m)
{
    using namespace wolvrix::lib::transform;
    RepcutAssignmentModel rm;
    rm.adapter = "grhsim32-state-cuts-v1";
    rm.atomCount = m.atomCount;
    rm.featureNames = {"unused"};
    rm.values.reserve(m.values.size());
    for (uint32_t v = 0; v < m.valueCount(); ++v)
    {
        const auto &ve = m.values[v];
        const auto rspan = m.valueReaders(v);
        rm.values.push_back({ve.key, ve.writerAtom, ve.width,
                             std::vector<uint32_t>(rspan.begin(), rspan.end()),
                             ve.inferredOwner});
    }
    rm.inferredOwners = m.inferredOwners;
    return RepcutAssignmentEvaluator(std::move(rm));
}

struct PartMetrics
{
    uint64_t exp0 = 0;       // Phase 0 (posedge) expected dynamic work (scaled by 64)
    uint64_t exp1 = 0;       // Phase 1 (negedge) expected dynamic work (scaled by 64)
    uint64_t raw0 = 0;       // Phase 0 un-discounted full primitive work
    uint64_t raw1 = 0;       // Phase 1 un-discounted full primitive work
    uint64_t leg0 = 0;       // Phase 0 legacy work[0]
    uint64_t leg1 = 0;       // Phase 1 legacy work[0]
    uint64_t staticFull = 0; // Un-discounted static materialized primitive work
    uint64_t sinks = 0;
    uint64_t banked = 0;
    uint64_t dpicCalls = 0;
    uint64_t dpicOperandBits = 0;
    uint64_t dpicResultBits = 0;
    uint64_t unbundledSentWords = 0;
    uint64_t unbundledRecvWords = 0;
    uint64_t bundledSentWords = 0;
    uint64_t bundledRecvWords = 0;
    uint64_t uniqueSentWords = 0;
    uint64_t activeSentWordUnits = 0; // scaled by kFlipRateScale (1024), unique per sender
    uint64_t activeRecvWordUnits = 0; // scaled by kFlipRateScale (1024), per receiver
    std::array<uint64_t, 6> dilutedHgr{};
};

struct AssignmentSummary
{
    std::array<PartMetrics, kMaxParts> parts{};
    uint64_t pieceKm1 = 0;
    uint64_t unbundledTotalWords = 0;
    uint64_t bundledTotalWords = 0;
    uint64_t activeTotalWordUnits = 0; // scaled by kFlipRateScale (1024)
    uint64_t negCutPairs = 0;          // cut (non-replicable negedge owner -> consumer) atom pairs
    bool hgrCapacityFeasible = true;
    std::array<uint64_t, 6> hgrCapacities{};
    std::array<uint64_t, 6> hgrOrdMax{};
};

inline std::vector<std::pair<uint32_t, uint32_t>> collectNegOwnerConsumerPairs(const ModelData &m)
{
    std::vector<std::pair<uint32_t, uint32_t>> pairs;
    for (const auto &ci : m.condItems)
    {
        if (ci.negOwnerSet == 0u) continue;
        const auto negAtoms = m.ownerSpan(ci.negOwnerSet);
        const auto demAtoms = m.demandSpan(ci.demandId);
        for (uint32_t na : negAtoms)
        {
            if (na >= m.atomCount) continue;
            for (uint32_t da : demAtoms)
            {
                if (da >= m.atomCount || da == na) continue;
                pairs.emplace_back(na, da);
            }
        }
    }
    std::sort(pairs.begin(), pairs.end());
    pairs.erase(std::unique(pairs.begin(), pairs.end()), pairs.end());
    return pairs;
}

inline AssignmentSummary evaluateFull(const ModelData &m, std::span<const uint32_t> assign, uint32_t isolatedCount)
{
    if (assign.size() != m.atomCount)
        throw std::runtime_error("assignment length mismatch");
    AssignmentSummary out;

    std::array<uint64_t, 6> ordTotals{};
    for (uint32_t a = 0; a < m.atomCount; ++a)
    {
        const uint32_t p = assign[a];
        if (p >= kMaxParts) throw std::runtime_error("partition label >= 32");
        auto &pm = out.parts[p];
        pm.sinks += m.atomSinkCount[a];
        pm.banked += m.atomBankedCount[a];
        pm.dpicCalls += m.atomDpicCalls[a];
        pm.dpicOperandBits += m.atomDpicOperandBits[a];
        pm.dpicResultBits += m.atomDpicResultBits[a];
        for (std::size_t ax = 0; ax < 6; ++ax)
        {
            const uint64_t w = m.atomHgrWeights[a][ax];
            pm.dilutedHgr[ax] += w;
            if (p >= isolatedCount) ordTotals[ax] += w;
        }
    }
    const uint64_t ordCount = kMaxParts - isolatedCount;
    for (std::size_t ax = 0; ax < 6; ++ax)
    {
        out.hgrCapacities[ax] = ((ordTotals[ax] + ordCount - 1) / ordCount) * 105 / 100;
        for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
            out.hgrOrdMax[ax] = std::max(out.hgrOrdMax[ax], out.parts[p].dilutedHgr[ax]);
        out.hgrCapacityFeasible &= (out.hgrOrdMax[ax] <= out.hgrCapacities[ax]);
    }

    // Demand masks (32-bit bitmask of partitions containing >= 1 atom of demand d)
    const uint32_t nDem = m.demandCount();
    std::vector<uint32_t> demMask(nDem, 0u);
    for (uint32_t d = 0; d < nDem; ++d)
    {
        uint32_t mask = 0u;
        for (uint32_t a : m.demandSpan(d))
            mask |= (1u << assign[a]);
        demMask[d] = mask;
        if (!mask) continue;
        const uint64_t fe0 = m.demandFixedExp0[d], fe1 = m.demandFixedExp1[d];
        const uint64_t fr0 = m.demandFixedRaw0[d], fr1 = m.demandFixedRaw1[d];
        const uint64_t fl0 = m.demandFixedLeg0[d], fl1 = m.demandFixedLeg1[d];
        const uint64_t sf = m.demandStaticFull[d];
        uint32_t tmp = mask;
        while (tmp)
        {
            const uint32_t p = static_cast<uint32_t>(__builtin_ctz(tmp));
            tmp &= (tmp - 1u);
            auto &pm = out.parts[p];
            pm.exp0 += fe0;
            pm.exp1 += fe1;
            pm.raw0 += fr0;
            pm.raw1 += fr1;
            pm.leg0 += fl0;
            pm.leg1 += fl1;
            pm.staticFull += sf;
        }
    }

    // Owner set partition counts
    const uint32_t nOwn = m.ownerSetCount();
    std::vector<std::array<uint32_t, kMaxParts>> ownOcc(nOwn);
    std::vector<uint32_t> ownSize(nOwn, 0u);
    for (uint32_t s = 1; s < nOwn; ++s)
    {
        const auto sp = m.ownerSpan(s);
        ownSize[s] = static_cast<uint32_t>(sp.size());
        auto &occ = ownOcc[s];
        for (uint32_t a : sp)
            ++occ[assign[a]];
    }

    // Phase-conditional compute items
    for (const auto &ci : m.condItems)
    {
        uint32_t tmp = demMask[ci.demandId];
        if (!tmp) continue;
        const uint32_t posSz = ownSize[ci.posOwnerSet];
        const uint32_t negSz = ownSize[ci.negOwnerSet];
        const auto &posOcc = ownOcc[ci.posOwnerSet];
        const auto &negOcc = ownOcc[ci.negOwnerSet];
        while (tmp)
        {
            const uint32_t p = static_cast<uint32_t>(__builtin_ctz(tmp));
            tmp &= (tmp - 1u);
            const bool fire0 = (ci.fixedMask & 1u) || (posSz > 0 && posOcc[p] > 0) || (negSz > 0 && negOcc[p] < negSz);
            const bool fire1 = (ci.fixedMask & 2u) || (posSz > 0 && posOcc[p] < posSz) || (negSz > 0 && negOcc[p] > 0);
            auto &pm = out.parts[p];
            if (fire0)
            {
                pm.exp0 += ci.expWork;
                pm.raw0 += ci.rawWork;
                pm.leg0 += ci.legWork;
            }
            if (fire1)
            {
                pm.exp1 += ci.expWork;
                pm.raw1 += ci.rawWork;
                pm.leg1 += ci.legWork;
            }
        }
    }

    // Piece km1
    for (uint32_t p = 0; p < m.pieceCount(); ++p)
    {
        uint32_t mask = 0u;
        for (uint32_t a : m.pieceSpan(p))
            mask |= (1u << assign[a]);
        if (mask)
            out.pieceKm1 += static_cast<uint64_t>(m.pieceWeights[p]) * static_cast<uint64_t>(__builtin_popcount(mask) - 1);
    }

    // Inferred owners
    std::vector<uint32_t> infPart(m.inferredOwners.size(), 0u);
    for (std::size_t idx = 0; idx < m.inferredOwners.size(); ++idx)
    {
        std::array<uint32_t, kMaxParts> votes{};
        for (const auto &ua : m.inferredOwners[idx].userAtoms)
        {
            uint32_t mask = 0u;
            for (uint32_t a : ua) mask |= (1u << assign[a]);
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
        infPart[idx] = best;
    }

    // Unbundled & bundled value word exposure
    std::unordered_map<uint64_t, uint64_t> transferBits;
    transferBits.reserve(16384);
    for (uint32_t v = 0; v < m.valueCount(); ++v)
    {
        const auto &ve = m.values[v];
        const uint32_t ownerPart = (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                       ? assign[ve.writerAtom]
                                       : infPart.at(ve.inferredOwner);
        uint32_t rmask = 0u;
        for (uint32_t r : m.valueReaders(v))
            rmask |= (1u << assign[r]);
        rmask &= ~(1u << ownerPart);
        if (!rmask) continue;
        transferBits[(static_cast<uint64_t>(ownerPart) << 32) | static_cast<uint64_t>(rmask)] += ve.width;
        const uint64_t words = (ve.width + 63u) / 64u;
        const uint32_t deg = static_cast<uint32_t>(__builtin_popcount(rmask));
        const uint64_t flipQ = (v < m.valueFlipRateQ.size()) ? static_cast<uint64_t>(m.valueFlipRateQ[v]) : 256ULL;
        const uint64_t actUnits = words * flipQ;
        out.unbundledTotalWords += words * deg;
        out.parts[ownerPart].unbundledSentWords += words * deg;
        out.parts[ownerPart].uniqueSentWords += words;
        out.parts[ownerPart].activeSentWordUnits += actUnits;
        out.activeTotalWordUnits += actUnits * (1ULL + static_cast<uint64_t>(deg));
        while (rmask)
        {
            const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(rmask));
            rmask &= (rmask - 1u);
            out.parts[rp].unbundledRecvWords += words;
            out.parts[rp].activeRecvWordUnits += actUnits;
        }
    }
    for (const auto &[key, bits] : transferBits)
    {
        if (bits == 0) continue;
        const uint32_t ownerPart = static_cast<uint32_t>(key >> 32);
        uint32_t rmask = static_cast<uint32_t>(key & 0xffffffffu);
        const uint64_t bWords = (bits + 63ULL) / 64ULL;
        const uint64_t deg = static_cast<uint64_t>(__builtin_popcount(rmask));
        out.bundledTotalWords += bWords * deg;
        out.parts[ownerPart].bundledSentWords += bWords * deg;
        while (rmask)
        {
            const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(rmask));
            rmask &= (rmask - 1u);
            out.parts[rp].bundledRecvWords += bWords;
        }
    }
    for (const auto &[na, da] : collectNegOwnerConsumerPairs(m))
        if (assign[na] != assign[da]) ++out.negCutPairs;
    return out;
}

struct ObjectiveParams
{
    double alphaRaw = 0.18;       // static combinational code-footprint weight alongside (1 - alphaRaw) * exp
    double gammaDpic = 6.5;       // Phase 0 units per I/O bit of stateful hardware C-model kDpicCall
    double bankedRowOps = 4.0;    // primitive ops per accumulate-bank row
    double theta = 0.72;          // Schur-convex geometric plateau decay across sorted ordinary partitions
    double etaSum = 0.015;        // gentle preference for reducing 32-core replicated work sum
    double commWeight = 1.0;      // tie-breaking & seed-selection weight on communication words
    bool fusedBarrier = false;    // single-barrier fused cycle objective env(load0 + load1) + word-masked recv ops
    bool pgoLedger = false;       // use PGO-calibrated dynamic sender-unique / receiver-pull active word ledger
    double pgoRecvCommScale = 1.0;// calibrated multiplier on receiver-pull comm cost in PGO ledger
    double pgoSendCommScale = 1.0;// calibrated multiplier on sender-publish comm cost in PGO ledger
};

inline ObjectiveParams defaultObjectiveParamsForModel(const ModelData &m)
{
    ObjectiveParams p;
    if (m.pgoCalibrated)
    {
        p.pgoLedger = true;
        p.alphaRaw = 0.01;
        p.etaSum = 0.008;
        p.gammaDpic = m.pgoGammaDpic;
        p.bankedRowOps = m.pgoBankedRowOps;
        p.pgoRecvCommScale = m.pgoRecvCommScale;
        p.pgoSendCommScale = m.pgoSendCommScale;
    }
    return p;
}

struct PhaseScores
{
    std::array<double, kMaxParts> load0{};
    std::array<double, kMaxParts> load1{};
    double max0 = 0.0;
    double max1 = 0.0;
    double maxCombined = 0.0;
    double env0 = 0.0;
    double env1 = 0.0;
    double envCombined = 0.0;
    double sumAll = 0.0;
    double objective = 0.0;
    uint32_t maxPart0 = 0;
    uint32_t maxPart1 = 0;
    uint32_t maxPartCombined = 0;
};

inline PhaseScores computePhaseScores(const std::array<PartMetrics, kMaxParts> &parts,
                                      uint64_t totalCommWords,
                                      uint32_t isolatedCount,
                                      const ObjectiveParams &params,
                                      uint64_t activeTotalWordUnits = 0,
                                      uint64_t negCutPairs = 0)
{
    PhaseScores s;
    const uint32_t ordN = kMaxParts - isolatedCount;
    std::array<double, kMaxParts> sorted0{}, sorted1{}, sortedComb{};
    uint32_t idx = 0;
    for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
    {
        const auto &pm = parts[p];
        const double rawSum = std::max(1.0, static_cast<double>(pm.raw0 + pm.raw1));
        const double sf = static_cast<double>(pm.staticFull);
        // Normalize any dual-phase fixedMask=3 double-counting for legacy static models;
        // PGO-calibrated models already fold each op once per cycle into demandFixedExp0.
        const double dedup = params.pgoLedger ? 1.0 : std::min(1.0, sf / rawSum);

        constexpr double kExpScale = 64.0;
        const double e0 = (static_cast<double>(pm.exp0) / kExpScale) * dedup;
        const double e1 = (static_cast<double>(pm.exp1) / kExpScale) * dedup;
        const double totE = e0 + e1;
        const double frac0 = (totE > 1.0 && e0 > 0.0 && e1 > 0.0) ? (e0 / totE) : 0.5;
        const double dpicBits = static_cast<double>(pm.dpicOperandBits + pm.dpicResultBits);

        double l0 = 0.0, l1 = 0.0;
        if (!params.pgoLedger)
        {
            // Legacy static POSTCUT1 ledger (100% bit-exact for default I5)
            constexpr double kBundledSendWordOps = 4.0;
            constexpr double kBundledRecvWordOps = 5.0;
            const double partActiveFrac = std::clamp(totE / std::max(1.0, sf), 0.05, 0.35);
            const double commWeightEff = (1.0 - params.alphaRaw) * partActiveFrac + params.alphaRaw;

            l0 = (1.0 - params.alphaRaw) * (totE * frac0)
               + params.alphaRaw * (sf * frac0)
               + params.bankedRowOps * static_cast<double>(pm.banked)
               + params.gammaDpic * dpicBits
               + commWeightEff * (static_cast<double>(pm.unbundledSentWords)
                                + kBundledSendWordOps * static_cast<double>(pm.bundledSentWords));
            l1 = (1.0 - params.alphaRaw) * (totE * (1.0 - frac0))
               + params.alphaRaw * (sf * (1.0 - frac0))
               + commWeightEff * (static_cast<double>(pm.unbundledRecvWords)
                                + kBundledRecvWordOps * static_cast<double>(pm.bundledRecvWords));
        }
        else
        {
            // PGO-calibrated emitted-statement ledger (1 emitted compute statement firing = 4.0 units):
            // sender packs/publishes each unique flipping word once; receiver pulls and XOR-scans
            // flipping words plus per-cycle incoming dirty-flag checks.
            constexpr double kFlipScale = static_cast<double>(kFlipRateScale);
            const double actSentWords = static_cast<double>(pm.activeSentWordUnits) / kFlipScale;
            const double actRecvWords = static_cast<double>(pm.activeRecvWordUnits) / kFlipScale;

            l0 = (1.0 - params.alphaRaw) * (totE * frac0)
               + params.alphaRaw * (sf * frac0)
               + params.bankedRowOps * static_cast<double>(pm.banked)
               + params.gammaDpic * dpicBits
               + params.pgoSendCommScale * (4.0 * actSentWords + 0.20 * static_cast<double>(pm.uniqueSentWords));
            l1 = (1.0 - params.alphaRaw) * (totE * (1.0 - frac0))
               + params.alphaRaw * (sf * (1.0 - frac0))
               + params.pgoRecvCommScale * (10.0 * actRecvWords
                                            + 1.8 * static_cast<double>(pm.bundledRecvWords)
                                            + 0.20 * static_cast<double>(pm.unbundledRecvWords));
        }

        s.load0[p] = l0;
        s.load1[p] = l1;
        s.sumAll += (l0 + l1);
        if (idx == 0 || l0 > s.max0) { s.max0 = l0; s.maxPart0 = p; }
        if (idx == 0 || l1 > s.max1) { s.max1 = l1; s.maxPart1 = p; }
        if (idx == 0 || (l0 + l1) > s.maxCombined) { s.maxCombined = l0 + l1; s.maxPartCombined = p; }
        sorted0[idx] = l0;
        sorted1[idx] = l1;
        sortedComb[idx] = l0 + l1;
        ++idx;
    }
    std::sort(sorted0.begin(), sorted0.begin() + ordN, std::greater<double>());
    std::sort(sorted1.begin(), sorted1.begin() + ordN, std::greater<double>());
    std::sort(sortedComb.begin(), sortedComb.begin() + ordN, std::greater<double>());

    double w = 1.0, wSum = 0.0;
    for (uint32_t r = 0; r < ordN; ++r)
    {
        s.env0 += w * sorted0[r];
        s.env1 += w * sorted1[r];
        s.envCombined += w * sortedComb[r];
        wSum += w;
        w *= params.theta;
    }
    if (wSum > 0.0)
    {
        s.env0 /= wSum;
        s.env1 /= wSum;
        s.envCombined /= wSum;
    }
    const double primaryEnv = params.fusedBarrier ? s.envCombined : (s.env0 + s.env1);
    const double commPenalty = params.pgoLedger
        ? (0.15 * (static_cast<double>(activeTotalWordUnits) / static_cast<double>(kFlipRateScale))
           + 0.04 * static_cast<double>(totalCommWords))
        : static_cast<double>(totalCommWords);
    // In fused-barrier PGO mode, cutting any non-replicable negedge latch/state owner away from
    // its consumer destroys single_eval_fused on both partitions and injects a mid-cycle spin-wait.
    const double negCutPenalty = (params.pgoLedger && params.fusedBarrier)
        ? (25000.0 * static_cast<double>(negCutPairs))
        : 0.0;
    s.objective = primaryEnv + params.etaSum * s.sumAll + params.commWeight * commPenalty + negCutPenalty;
    return s;
}

} // namespace postcut
