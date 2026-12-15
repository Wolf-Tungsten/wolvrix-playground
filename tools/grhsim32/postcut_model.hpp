#pragma once

#include "communication_score.hpp"
#include "transform/repcut_assignment_model.hpp"

#include <algorithm>
#include <array>
#include <cmath>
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
inline constexpr char kMagicV4[16] = {'G', 'R', 'H', 'S', 'I', 'M', '_', 'P',
                                      'O', 'S', 'T', 'C', 'U', 'T', '4', '\0'};
// Canonicalized ReaderSet compact binary variants (byte 15 = 'R', 100% lossless deduplication)
inline constexpr char kMagicR[16] = {'G', 'R', 'H', 'S', 'I', 'M', '_', 'P',
                                     'O', 'S', 'T', 'C', 'U', 'T', '1', 'R'};
inline constexpr char kMagicV2R[16] = {'G', 'R', 'H', 'S', 'I', 'M', '_', 'P',
                                       'O', 'S', 'T', 'C', 'U', 'T', '2', 'R'};
inline constexpr char kMagicV3R[16] = {'G', 'R', 'H', 'S', 'I', 'M', '_', 'P',
                                       'O', 'S', 'T', 'C', 'U', 'T', '3', 'R'};
inline constexpr char kMagicV4R[16] = {'G', 'R', 'H', 'S', 'I', 'M', '_', 'P',
                                       'O', 'S', 'T', 'C', 'U', 'T', '4', 'R'};
inline constexpr uint32_t kMaxParts = 32;
inline constexpr uint32_t kMaxPgoBuckets = 32;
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

    // Normalized directed state/effect values CSR (for exact communication tracking).
    // Either stored flat in legacy (valueReaderOffsets, valueReaderAtoms) OR losslessly deduplicated
    // into canonical reader sets (valueReaderSetId, readerSetOffsets, readerSetAtoms).
    std::vector<ValueEntry> values;
    std::vector<uint32_t> valueReaderOffsets; // legacy flat CSR: size = values.size() + 1
    std::vector<uint32_t> valueReaderAtoms;   // legacy flat CSR
    std::vector<uint32_t> valueReaderSetId;   // canonical: size = values.size()
    std::vector<uint32_t> readerSetOffsets;   // canonical: size = readerSetCount() + 1
    std::vector<uint32_t> readerSetAtoms;     // canonical: unique sorted reader-atom sets

    // Inferred read-only owners (rare; 1 in XiangShan)
    std::vector<wolvrix::lib::transform::RepcutInferredOwner> inferredOwners;

    // Optional PGO-calibrated extensions (POSTCUT2/POSTCUT3; completely omitted in POSTCUT1)
    bool pgoCalibrated = false;
    bool pgoLayoutTransfer = false; // Bitmask costs for a new layout, calibrated with emitted statements.
    bool pgoBitmaskBoundary = false; // P0.1 uint64_t + tzcnt bitmask boundary fast path active
    std::vector<uint8_t> atomNonSingleEval; // optional size == atomCount: 1 if atom materializes non-single-eval op
    double pgoGammaDpic = 6.5;
    double pgoBankedRowOps = 4.0;
    double pgoRecvCommScale = 1.0; // calibrated multiplier on receiver-pull comm cost (POSTCUT3)
    double pgoSendCommScale = 1.0; // calibrated multiplier on sender-publish comm cost (POSTCUT3)
    std::vector<uint16_t> valueFlipRateQ; // size == values.size(), quantized in 1/1024 units [1..1024]

    bool isAtomNonSingleEval(uint32_t a) const noexcept
    {
        return a < atomNonSingleEval.size() && atomNonSingleEval[a] != 0u;
    }

    // Optional POSTCUT4 steady-state multi-bucket / multi-workload extensions
    uint32_t pgoWorkloadCount = 0;
    uint32_t pgoBucketCount = 0;
    std::vector<uint8_t> pgoBucketWorkload; // size == pgoBucketCount
    std::vector<double> pgoBucketWeights;   // size == pgoBucketCount, sum == 1.0
    std::vector<uint32_t> demandBucketExp0; // size == demandCount() * pgoBucketCount (scaled by 64)
    std::vector<uint16_t> valueBucketFlipQ; // size == valueCount() * pgoBucketCount ([1..1024])

    uint32_t demandCount() const { return demandOffsets.empty() ? 0u : static_cast<uint32_t>(demandOffsets.size() - 1); }
    uint32_t ownerSetCount() const { return ownerOffsets.empty() ? 0u : static_cast<uint32_t>(ownerOffsets.size() - 1); }
    uint32_t pieceCount() const { return pieceOffsets.empty() ? 0u : static_cast<uint32_t>(pieceOffsets.size() - 1); }
    uint32_t valueCount() const { return static_cast<uint32_t>(values.size()); }
    bool hasCanonicalReaderSets() const noexcept
    {
        return !readerSetOffsets.empty() && valueReaderSetId.size() == values.size();
    }
    uint32_t readerSetCount() const noexcept
    {
        return readerSetOffsets.empty() ? 0u : static_cast<uint32_t>(readerSetOffsets.size() - 1);
    }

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
    std::span<const uint32_t> readerSetSpan(uint32_t s) const noexcept
    {
        return {readerSetAtoms.data() + readerSetOffsets[s], readerSetOffsets[s + 1] - readerSetOffsets[s]};
    }
    std::span<const uint32_t> valueReaders(uint32_t v) const noexcept
    {
        if (hasCanonicalReaderSets()) return readerSetSpan(valueReaderSetId[v]);
        return {valueReaderAtoms.data() + valueReaderOffsets[v], valueReaderOffsets[v + 1] - valueReaderOffsets[v]};
    }
    uint32_t valueReaderSet(uint32_t v) const noexcept
    {
        return hasCanonicalReaderSets() ? valueReaderSetId[v] : v;
    }

    static inline uint64_t hashAtomSpan(std::span<const uint32_t> sp) noexcept
    {
        uint64_t h = 14695981039346656037ULL ^ (static_cast<uint64_t>(sp.size()) * 0x9e3779b97f4a7c15ULL);
        for (uint32_t a : sp)
            h ^= static_cast<uint64_t>(a) + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
        return h;
    }

    void buildCanonicalReaderSets(std::vector<uint32_t> &outValSetId,
                                  std::vector<uint32_t> &outRsOffsets,
                                  std::vector<uint32_t> &outRsAtoms) const
    {
        const uint32_t nVal = valueCount();
        outValSetId.assign(nVal, 0u);
        outRsOffsets.clear();
        outRsAtoms.clear();
        outRsOffsets.push_back(0u);
        if (nVal == 0) return;

        std::unordered_map<uint64_t, uint32_t> headByHash;
        headByHash.reserve(std::min<std::size_t>(nVal, 262144u));
        std::vector<uint32_t> nextInBucket;
        nextInBucket.reserve(std::min<std::size_t>(nVal, 262144u));

        for (uint32_t v = 0; v < nVal; ++v)
        {
            const auto sp = valueReaders(v);
            const uint64_t h = hashAtomSpan(sp);
            uint32_t found = UINT32_MAX;
            auto it = headByHash.find(h);
            if (it != headByHash.end())
            {
                for (uint32_t sid = it->second; sid != UINT32_MAX; sid = nextInBucket[sid])
                {
                    const uint32_t off = outRsOffsets[sid];
                    const uint32_t len = outRsOffsets[sid + 1] - off;
                    if (len == sp.size() &&
                        (len == 0u || std::memcmp(outRsAtoms.data() + off, sp.data(), len * sizeof(uint32_t)) == 0))
                    {
                        found = sid;
                        break;
                    }
                }
            }
            if (found == UINT32_MAX)
            {
                const uint32_t sid = static_cast<uint32_t>(outRsOffsets.size() - 1);
                outRsAtoms.insert(outRsAtoms.end(), sp.begin(), sp.end());
                outRsOffsets.push_back(static_cast<uint32_t>(outRsAtoms.size()));
                if (it == headByHash.end())
                {
                    nextInBucket.push_back(UINT32_MAX);
                    headByHash.emplace(h, sid);
                }
                else
                {
                    nextInBucket.push_back(it->second);
                    it->second = sid;
                }
                found = sid;
            }
            outValSetId[v] = found;
        }
    }

    void canonicalizeReaderSets()
    {
        if (hasCanonicalReaderSets()) return;
        std::vector<uint32_t> valSetId, rsOffsets, rsAtoms;
        buildCanonicalReaderSets(valSetId, rsOffsets, rsAtoms);
        valueReaderSetId = std::move(valSetId);
        readerSetOffsets = std::move(rsOffsets);
        readerSetAtoms = std::move(rsAtoms);
        std::vector<uint32_t>().swap(valueReaderOffsets);
        std::vector<uint32_t>().swap(valueReaderAtoms);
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
    std::vector<char> ioBuf(1 << 20);
    os.rdbuf()->pubsetbuf(ioBuf.data(), static_cast<std::streamsize>(ioBuf.size()));
    const bool useV4 = m.pgoCalibrated && (m.pgoBucketCount >= 2);
    const bool useV3 = useV4 || (m.pgoCalibrated && (m.pgoRecvCommScale != 1.0 || m.pgoSendCommScale != 1.0 || m.pgoBitmaskBoundary || !m.atomNonSingleEval.empty()));
    os.write(useV4 ? kMagicV4R : (useV3 ? kMagicV3R : (m.pgoCalibrated ? kMagicV2R : kMagicR)), sizeof(kMagic));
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
    if (m.hasCanonicalReaderSets())
    {
        detail_io::writeVec(os, m.valueReaderSetId);
        detail_io::writeVec(os, m.readerSetOffsets);
        detail_io::writeVec(os, m.readerSetAtoms);
    }
    else
    {
        std::vector<uint32_t> valSetId, rsOffsets, rsAtoms;
        m.buildCanonicalReaderSets(valSetId, rsOffsets, rsAtoms);
        detail_io::writeVec(os, valSetId);
        detail_io::writeVec(os, rsOffsets);
        detail_io::writeVec(os, rsAtoms);
    }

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
        if (useV4)
        {
            detail_io::writePod(os, m.pgoWorkloadCount);
            detail_io::writePod(os, m.pgoBucketCount);
            detail_io::writeVec(os, m.pgoBucketWorkload);
            detail_io::writeVec(os, m.pgoBucketWeights);
            detail_io::writeVec(os, m.demandBucketExp0);
            detail_io::writeVec(os, m.valueBucketFlipQ);
        }
        if (m.pgoBitmaskBoundary || !m.atomNonSingleEval.empty())
        {
            const uint8_t extFlags =
                (m.pgoBitmaskBoundary ? 1u : 0u) |
                (m.pgoLayoutTransfer ? 4u : 0u) |
                (!m.atomNonSingleEval.empty() ? 2u : 0u);
            detail_io::writePod(os, extFlags);
            if ((extFlags & 2u) != 0u)
            {
                detail_io::writeVec(os, m.atomNonSingleEval);
            }
        }
    }
    if (!os) throw std::runtime_error("failed writing postcut model: " + path.string());
}

inline ModelData readBinaryModel(const std::filesystem::path &path)
{
    std::ifstream is(path, std::ios::binary);
    if (!is) throw std::runtime_error("cannot open postcut model: " + path.string());
    std::vector<char> ioBuf(1 << 20);
    is.rdbuf()->pubsetbuf(ioBuf.data(), static_cast<std::streamsize>(ioBuf.size()));
    char magic[sizeof(kMagic)]{};
    is.read(magic, sizeof(magic));
    const bool hasCompactRs = is && (magic[15] == 'R');
    const bool isV1 = is && (std::memcmp(magic, hasCompactRs ? kMagicR : kMagic, sizeof(kMagic)) == 0);
    const bool isV2 = is && (std::memcmp(magic, hasCompactRs ? kMagicV2R : kMagicV2, sizeof(kMagic)) == 0);
    const bool isV3 = is && (std::memcmp(magic, hasCompactRs ? kMagicV3R : kMagicV3, sizeof(kMagic)) == 0);
    const bool isV4 = is && (std::memcmp(magic, hasCompactRs ? kMagicV4R : kMagicV4, sizeof(kMagic)) == 0);
    if (!isV1 && !isV2 && !isV3 && !isV4)
        throw std::runtime_error("invalid postcut model magic: " + path.string());

    ModelData m;
    m.pgoCalibrated = isV2 || isV3 || isV4;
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
    if (hasCompactRs)
    {
        detail_io::readVec(is, m.valueReaderSetId);
        detail_io::readVec(is, m.readerSetOffsets);
        detail_io::readVec(is, m.readerSetAtoms);
        if (m.valueReaderSetId.size() != m.values.size() || m.readerSetOffsets.empty())
            throw std::runtime_error("invalid compact reader sets in postcut model: " + path.string());
    }
    else
    {
        detail_io::readVec(is, m.valueReaderOffsets);
        detail_io::readVec(is, m.valueReaderAtoms);
        m.canonicalizeReaderSets();
    }

    const uint64_t infCount = detail_io::readPod<uint64_t>(is);
    m.inferredOwners.resize(static_cast<std::size_t>(infCount));
    for (auto &inf : m.inferredOwners)
    {
        const uint64_t uCount = detail_io::readPod<uint64_t>(is);
        inf.userAtoms.resize(static_cast<std::size_t>(uCount));
        for (auto &ua : inf.userAtoms)
            detail_io::readVec(is, ua);
    }
    if (isV2 || isV3 || isV4)
    {
        m.pgoGammaDpic = detail_io::readPod<double>(is);
        m.pgoBankedRowOps = detail_io::readPod<double>(is);
        detail_io::readVec(is, m.valueFlipRateQ);
        if (!m.valueFlipRateQ.empty() && m.valueFlipRateQ.size() != m.values.size())
            throw std::runtime_error("POSTCUT2/3/4 valueFlipRateQ length mismatch");
        if (isV3 || isV4)
        {
            m.pgoRecvCommScale = detail_io::readPod<double>(is);
            m.pgoSendCommScale = detail_io::readPod<double>(is);
        }
        if (isV4)
        {
            m.pgoWorkloadCount = detail_io::readPod<uint32_t>(is);
            m.pgoBucketCount = detail_io::readPod<uint32_t>(is);
            if (m.pgoBucketCount < 2 || m.pgoBucketCount > kMaxPgoBuckets ||
                m.pgoWorkloadCount == 0 || m.pgoWorkloadCount > m.pgoBucketCount)
            {
                throw std::runtime_error("invalid POSTCUT4 bucket dimensions: " + path.string());
            }
            detail_io::readVec(is, m.pgoBucketWorkload);
            detail_io::readVec(is, m.pgoBucketWeights);
            detail_io::readVec(is, m.demandBucketExp0);
            detail_io::readVec(is, m.valueBucketFlipQ);
            const std::size_t b = m.pgoBucketCount;
            if (m.pgoBucketWorkload.size() != b ||
                m.pgoBucketWeights.size() != b ||
                m.demandBucketExp0.size() != static_cast<std::size_t>(m.demandCount()) * b ||
                m.valueBucketFlipQ.size() != static_cast<std::size_t>(m.valueCount()) * b)
            {
                throw std::runtime_error("POSTCUT4 bucket vector size mismatch: " + path.string());
            }
        }
        if ((isV3 || isV4) && is.peek() != std::char_traits<char>::eof())
        {
            const uint8_t extFlags = detail_io::readPod<uint8_t>(is);
            m.pgoBitmaskBoundary = ((extFlags & 1u) != 0u);
            m.pgoLayoutTransfer = m.pgoBitmaskBoundary && (extFlags & 4u) != 0u;
            if ((extFlags & 2u) != 0u)
            {
                detail_io::readVec(is, m.atomNonSingleEval);
                if (!m.atomNonSingleEval.empty() && m.atomNonSingleEval.size() != m.atomCount)
                    throw std::runtime_error("POSTCUT3/4 atomNonSingleEval length mismatch: " + path.string());
            }
        }
    }
    return m;
}

inline std::vector<uint32_t> computeInferredOwnerParts(const ModelData &m, std::span<const uint32_t> assign)
{
    std::vector<uint32_t> infPart(m.inferredOwners.size(), wolvrix::lib::transform::kRepcutNoAtom);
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
        infPart[idx] = (votes[best] == 0u) ? wolvrix::lib::transform::kRepcutNoAtom : best;
    }
    return infPart;
}

inline std::vector<uint32_t> computeReaderSetMasks(const ModelData &m, std::span<const uint32_t> assign)
{
    const uint32_t nRs = m.readerSetCount();
    std::vector<uint32_t> masks(nRs, 0u);
    for (uint32_t s = 0; s < nRs; ++s)
    {
        uint32_t mask = 0u;
        for (uint32_t r : m.readerSetSpan(s))
            mask |= (1u << assign[r]);
        masks[s] = mask;
    }
    return masks;
}

// Fast exact bundled CutExposure directly from ModelData using canonical reader sets.
// Bit-for-bit identical to grhsim32::cutExposure(buildCommunicationEvaluator(m).evaluate(assign, 32), cap, dummyOrigins)
// without copying reader-atom lists into RepcutAssignmentEvaluator.
inline grhsim32::CutExposure computeBundledExposureFast(const ModelData &m,
                                                        std::span<const uint32_t> assign,
                                                        uint32_t maxBundleBits)
{
    using namespace wolvrix::lib::transform;
    if (assign.size() != m.atomCount)
        throw std::runtime_error("assignment length mismatch");
    const auto infPart = computeInferredOwnerParts(m, assign);
    const bool useRs = m.hasCanonicalReaderSets();
    const auto rsMasks = useRs ? computeReaderSetMasks(m, assign) : std::vector<uint32_t>{};

    struct GroupData
    {
        uint32_t ownerPart = 0;
        uint32_t rmask = 0;
        uint64_t width = 0;
        std::vector<std::pair<uint64_t, uint64_t>> members; // (key, width)
    };
    std::unordered_map<uint64_t, uint32_t> groupIdxByKey;
    groupIdxByKey.reserve(16384);
    std::vector<GroupData> groups;
    groups.reserve(16384);

    for (uint32_t v = 0; v < m.valueCount(); ++v)
    {
        const auto &ve = m.values[v];
        const uint32_t ownerPart = (ve.writerAtom != kRepcutNoAtom)
                                       ? assign[ve.writerAtom]
                                       : infPart.at(ve.inferredOwner);
        uint32_t rmask = 0u;
        if (useRs)
        {
            rmask = rsMasks[m.valueReaderSetId[v]];
        }
        else
        {
            for (uint32_t r : m.valueReaders(v))
                rmask |= (1u << assign[r]);
        }
        if (ownerPart == kRepcutNoAtom)
        {
            if (rmask != 0u)
                throw std::invalid_argument("read-only storage has readers but no owner votes");
            continue;
        }
        rmask &= ~(1u << ownerPart);
        if (!rmask) continue;

        const uint64_t gk = (static_cast<uint64_t>(ownerPart) << 32) | static_cast<uint64_t>(rmask);
        auto [it, inserted] = groupIdxByKey.emplace(gk, static_cast<uint32_t>(groups.size()));
        if (inserted)
        {
            GroupData gd;
            gd.ownerPart = ownerPart;
            gd.rmask = rmask;
            groups.push_back(std::move(gd));
        }
        auto &g = groups[it->second];
        g.width += ve.width;
        g.members.emplace_back(ve.key, ve.width);
    }

    grhsim32::CutExposure result;
    auto &allMod = result.modules["all"];
    std::vector<uint32_t> readerParts;
    std::vector<detail::RepcutBoundaryValueDesc> descs;
    readerParts.reserve(kMaxParts);
    for (auto &g : groups)
    {
        if (g.members.size() > 1 &&
            !std::is_sorted(g.members.begin(), g.members.end(),
                            [](const auto &a, const auto &b) { return a.first < b.first; }))
        {
            std::sort(g.members.begin(), g.members.end(),
                      [](const auto &a, const auto &b) { return a.first < b.first; });
        }
        readerParts.clear();
        uint32_t rm = g.rmask;
        while (rm)
        {
            const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(rm));
            rm &= (rm - 1u);
            readerParts.push_back(rp);
        }
        const uint64_t nReaders = readerParts.size();
        descs.clear();
        descs.reserve(g.members.size());
        for (const auto &[k, w] : g.members)
        {
            descs.push_back({k, g.ownerPart, static_cast<int64_t>(w), readerParts});
            ++allMod.values;
            allMod.bits += w;
            allMod.deliveredBits += w * nReaders;
        }
        result.cutValues += descs.size();
        result.logicalBits += g.width;
        result.deliveredBits += g.width * nReaders;
        const auto account = [&](uint64_t width) {
            const uint64_t words = width / 64 + (width % 64 != 0);
            const uint64_t wide = width > 64 ? words : 0;
            ++result.sources;
            result.deliveries += nReaders;
            result.words += words * nReaders;
            result.wideWords += wide * nReaders;
            result.sent[g.ownerPart] += words * nReaders;
            result.wideSent[g.ownerPart] += wide * nReaders;
            for (const uint32_t dst : readerParts)
            {
                result.received[dst] += words;
                result.wideReceived[dst] += wide;
            }
        };
        const auto bundled = detail::buildRepcutBoundaryBundles(descs, maxBundleBits);
        if (bundled.groups.empty())
        {
            if (descs.size() != 1)
                throw std::logic_error("missing transfer group");
            account(g.width);
        }
        else
        {
            for (const auto &bg : bundled.groups)
            {
                account(bg.totalWidth);
                if (bg.sourceLowBit >= 0)
                {
                    ++result.sourceSlices;
                    if (bg.sourceLowBit == 0)
                        result.receiverJoins += nReaders;
                }
                else if (bg.members.size() > 1)
                {
                    ++result.sourceConcats;
                    result.receiverSlices += bg.members.size() * nReaders;
                }
            }
        }
    }
    if (groups.empty()) result.modules.clear();
    return result;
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
    uint32_t nonSingleEvalAtoms = 0;
    uint64_t unbundledSentWords = 0;
    uint64_t unbundledRecvWords = 0;
    uint64_t bundledSentWords = 0;
    uint64_t bundledRecvWords = 0;
    uint64_t uniqueSentWords = 0;
    uint64_t activeSentWordUnits = 0; // scaled by kFlipRateScale (1024), unique per sender
    uint64_t activeRecvWordUnits = 0; // scaled by kFlipRateScale (1024), per receiver
    std::array<uint64_t, 6> dilutedHgr{};
    std::array<uint64_t, kMaxPgoBuckets> bucketExp0{};
    std::array<uint64_t, kMaxPgoBuckets> bucketActSentUnits{};
    std::array<uint64_t, kMaxPgoBuckets> bucketActRecvUnits{};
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
        if (m.isAtomNonSingleEval(a)) ++pm.nonSingleEvalAtoms;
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
    const uint32_t nBuck = (m.pgoCalibrated && m.pgoBucketCount >= 2 &&
                            m.demandBucketExp0.size() == static_cast<std::size_t>(nDem) * m.pgoBucketCount)
                               ? m.pgoBucketCount
                               : 0u;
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
        const uint32_t *bExp = (nBuck >= 2)
                                   ? (m.demandBucketExp0.data() + static_cast<std::size_t>(d) * nBuck)
                                   : nullptr;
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
            if (bExp != nullptr)
            {
                for (uint32_t b = 0; b < nBuck; ++b)
                    pm.bucketExp0[b] += bExp[b];
            }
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
                if (nBuck >= 2 && ci.expWork > 0)
                {
                    for (uint32_t b = 0; b < nBuck; ++b)
                        pm.bucketExp0[b] += ci.expWork;
                }
            }
            if (fire1)
            {
                pm.exp1 += ci.expWork;
                pm.raw1 += ci.rawWork;
                pm.leg1 += ci.legWork;
                if (nBuck >= 2 && ci.expWork > 0)
                {
                    for (uint32_t b = 0; b < nBuck; ++b)
                        pm.bucketExp0[b] += ci.expWork;
                }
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

    // Inferred owners & canonical reader-set partition bitmasks
    const auto infPart = computeInferredOwnerParts(m, assign);
    const bool useRs = m.hasCanonicalReaderSets();
    const auto rsMasks = useRs ? computeReaderSetMasks(m, assign) : std::vector<uint32_t>{};

    // Unbundled & bundled value word exposure
    const bool hasValBuckets = (nBuck >= 2 &&
                                m.valueBucketFlipQ.size() == static_cast<std::size_t>(m.valueCount()) * nBuck);
    std::unordered_map<uint64_t, uint64_t> transferBits;
    transferBits.reserve(16384);
    for (uint32_t v = 0; v < m.valueCount(); ++v)
    {
        const auto &ve = m.values[v];
        const uint32_t ownerPart = (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
                                       ? assign[ve.writerAtom]
                                       : infPart.at(ve.inferredOwner);
        uint32_t rmask = 0u;
        if (useRs)
        {
            rmask = rsMasks[m.valueReaderSetId[v]];
        }
        else
        {
            for (uint32_t r : m.valueReaders(v))
                rmask |= (1u << assign[r]);
        }
        if (ownerPart == wolvrix::lib::transform::kRepcutNoAtom) continue;
        rmask &= ~(1u << ownerPart);
        if (!rmask) continue;
        transferBits[(static_cast<uint64_t>(ownerPart) << 32) | static_cast<uint64_t>(rmask)] += ve.width;
        const uint64_t words = (ve.width + 63u) / 64u;
        const uint32_t deg = static_cast<uint32_t>(__builtin_popcount(rmask));
        const uint64_t flipQ = (v < m.valueFlipRateQ.size()) ? static_cast<uint64_t>(m.valueFlipRateQ[v]) : 256ULL;
        const uint64_t actUnits = words * flipQ;
        const uint16_t *bFlip = hasValBuckets
                                    ? (m.valueBucketFlipQ.data() + static_cast<std::size_t>(v) * nBuck)
                                    : nullptr;
        out.unbundledTotalWords += words * deg;
        out.parts[ownerPart].unbundledSentWords += words * deg;
        out.parts[ownerPart].uniqueSentWords += words;
        out.parts[ownerPart].activeSentWordUnits += actUnits;
        if (bFlip != nullptr)
        {
            for (uint32_t b = 0; b < nBuck; ++b)
                out.parts[ownerPart].bucketActSentUnits[b] += words * static_cast<uint64_t>(bFlip[b]);
        }
        out.activeTotalWordUnits += actUnits * (1ULL + static_cast<uint64_t>(deg));
        while (rmask)
        {
            const uint32_t rp = static_cast<uint32_t>(__builtin_ctz(rmask));
            rmask &= (rmask - 1u);
            out.parts[rp].unbundledRecvWords += words;
            out.parts[rp].activeRecvWordUnits += actUnits;
            if (bFlip != nullptr)
            {
                for (uint32_t b = 0; b < nBuck; ++b)
                    out.parts[rp].bucketActRecvUnits[b] += words * static_cast<uint64_t>(bFlip[b]);
            }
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
    bool pgoLayoutTransfer = false; // Bitmask costs for a new layout, calibrated with emitted statements.
    bool pgoBitmaskBoundary = false; // P0.1 bitmask-gated boundary skips cold bundledRecvWords via 64-word tzcnt
    int ccxHostLane = -1;         // physical host/DiffTest co-tenant lane (< 0 => disabled)
    double pgoRecvCommScale = 1.0;// calibrated multiplier on receiver-pull comm cost in PGO ledger
    double pgoSendCommScale = 1.0;// calibrated multiplier on sender-publish comm cost in PGO ledger
    uint32_t pgoWorkloadCount = 0;
    uint32_t pgoBucketCount = 0;
    double pgoWorkloadMinimaxMix = 0.25; // weight on worst normalized workload barrier envelope when W >= 2
    std::array<uint8_t, kMaxPgoBuckets> pgoBucketWorkload{};
    std::array<double, kMaxPgoBuckets> pgoBucketWeights{};
};

inline ObjectiveParams defaultObjectiveParamsForModel(const ModelData &m)
{
    ObjectiveParams p;
    if (m.pgoCalibrated)
    {
        p.pgoLedger = true;
        p.pgoBitmaskBoundary = m.pgoBitmaskBoundary;
        p.pgoLayoutTransfer = m.pgoLayoutTransfer;
        p.alphaRaw = 0.01;
        p.etaSum = (m.pgoBucketCount >= 2) ? 0.040 : 0.008;
        p.theta = (m.pgoBucketCount >= 2) ? 0.65 : 0.72;
        p.gammaDpic = m.pgoGammaDpic;
        p.bankedRowOps = m.pgoBankedRowOps;
        p.pgoRecvCommScale = m.pgoRecvCommScale;
        p.pgoSendCommScale = m.pgoSendCommScale;
        if (m.pgoBucketCount >= 2 && m.pgoBucketCount <= kMaxPgoBuckets &&
            m.pgoBucketWeights.size() == m.pgoBucketCount &&
            m.pgoBucketWorkload.size() == m.pgoBucketCount)
        {
            p.pgoWorkloadCount = std::max<uint32_t>(1u, m.pgoWorkloadCount);
            p.pgoBucketCount = m.pgoBucketCount;
            for (uint32_t b = 0; b < m.pgoBucketCount; ++b)
            {
                p.pgoBucketWorkload[b] = m.pgoBucketWorkload[b];
                p.pgoBucketWeights[b] = m.pgoBucketWeights[b];
            }
        }
    }
    return p;
}

struct PhaseScores
{
    std::array<double, kMaxParts> load0{};
    std::array<double, kMaxParts> load1{};
    std::array<double, kMaxParts> effCombined{};
    double max0 = 0.0;
    double max1 = 0.0;
    double maxCombined = 0.0;
    double env0 = 0.0;
    double env1 = 0.0;
    double envCombined = 0.0;
    double scalarEnvCombined = 0.0;
    double bucketEnvMean = 0.0;
    double workloadWorstNormEnv = 0.0;
    double sumAll = 0.0;
    double objective = 0.0;
    uint32_t maxPart0 = 0;
    uint32_t maxPart1 = 0;
    uint32_t maxPartCombined = 0;
    uint32_t hostCandPart = kMaxParts;
    double hostOverheadUnits = 0.0;
};

inline double pgoStaticRecvBasis(uint64_t bundledRecvWords,
                                 uint64_t unbundledRecvWords,
                                 bool bitmaskBoundary = false,
                                 bool layoutTransfer = false) noexcept
{
    // Active words price the copy. Even with sparse masks, fan-in also
    // predicts cache footprint and work triggered at the receiving partition.
    // The transfer model uses a separate empirical slope for that residual.
    const double recvSlope = layoutTransfer ? 1.25 : 0.04;
    return bitmaskBoundary
        ? (0.25 * static_cast<double>(bundledRecvWords) + recvSlope * static_cast<double>(unbundledRecvWords))
        : (1.80 * static_cast<double>(bundledRecvWords) + 0.20 * static_cast<double>(unbundledRecvWords));
}

inline constexpr double kPgoTwoEvalDispatchFrac = 0.011; // ~2,300 units (~140 ms) dual-phase dispatch on 200k-op partition

inline double pgoTwoEvalOverheadUnits(const PartMetrics &pm,
                                      double ordMeanStatic,
                                      bool pgoLedger) noexcept
{
    if (!pgoLedger || pm.nonSingleEvalAtoms == 0u) return 0.0;
    const double refSf = (ordMeanStatic > 1.0) ? ordMeanStatic : static_cast<double>(pm.staticFull);
    return std::max(50.0, kPgoTwoEvalDispatchFrac * refSf);
}

inline double pgoBankedOverflowHinge(uint64_t bankedRows, double ordMeanStatic) noexcept
{
    if (ordMeanStatic < 50000.0 || bankedRows <= 1800ULL) return 0.0;
    return 1.10 * static_cast<double>(bankedRows - 1800ULL);
}

inline double pgoBundledRecvOverflowHinge(uint64_t bundledRecvWords,
                                          double ordMeanStatic,
                                          bool bitmaskBoundary = false) noexcept
{
    if (ordMeanStatic < 50000.0) return 0.0;
    if (bitmaskBoundary)
    {
        return (bundledRecvWords > 3800ULL)
            ? (0.80 * static_cast<double>(bundledRecvWords - 3800ULL))
            : 0.0;
    }
    if (bundledRecvWords <= 2300ULL) return 0.0;
    // >2300 incoming bundled words generate >1.7 MiB of _model_eval.cpp unpack/dispatch code,
    // spilling Zen 4's 32 KiB L1I and 1 MiB L2 I-cache every cycle (e.g. bunR=3100 -> 2.3 MiB eval.cpp).
    return 2.5 * static_cast<double>(bundledRecvWords - 2300ULL);
}

inline double pgoStaticFootprintOverflowHinge(uint64_t staticFull,
                                              double ordMeanStatic,
                                              uint64_t partExpScaled = 0ULL,
                                              double ordMeanExpScaled = 0.0) noexcept
{
    if (ordMeanStatic < 50000.0) return 0.0;
    // Active partitions above ~1.55x chip-mean static footprint (>2 MiB hot compute .text) spill Zen 4's
    // 1 MiB private L2 cache every cycle, whereas cold-heavy partitions (e.g. decoupled .text.unlikely
    // assertion sinks with partExp << ordMeanExp) never fetch cold code into L1I/L2.
    const double thresh = 1.55 * ordMeanStatic;
    const double sf = static_cast<double>(staticFull);
    if (sf <= thresh) return 0.0;
    const double actGate = (ordMeanExpScaled > 64.0)
        ? std::clamp((static_cast<double>(partExpScaled) / ordMeanExpScaled - 0.55) / 0.30, 0.0, 1.0)
        : 1.0;
    return actGate * 0.045 * (sf - thresh);
}

inline std::array<double, kMaxParts> computeHostCandidateScores(
    const std::array<PartMetrics, kMaxParts> &parts,
    const std::array<double, kMaxParts> &load0,
    const std::array<double, kMaxParts> &load1,
    uint32_t isolatedCount,
    const ObjectiveParams &params,
    std::array<double, kMaxParts> *outBlendedPartLoad = nullptr) noexcept
{
    std::array<double, kMaxParts> hostScore{};
    hostScore.fill(1e30);
    const uint32_t ordN = (isolatedCount < kMaxParts) ? (kMaxParts - isolatedCount) : 0u;
    const bool hasBuckets = params.pgoLedger &&
                            params.pgoBucketCount >= 2u &&
                            params.pgoBucketCount <= kMaxPgoBuckets;
    const uint32_t nBuck = hasBuckets ? params.pgoBucketCount : 0u;
    const uint32_t nWl = hasBuckets
        ? std::min<uint32_t>(kMaxPgoBuckets, std::max<uint32_t>(1u, params.pgoWorkloadCount))
        : 0u;
    std::array<double, kMaxPgoBuckets> wlWeightSum{};
    for (uint32_t b = 0; b < nBuck; ++b)
    {
        const uint32_t wl = std::min<uint32_t>(nWl - 1u, params.pgoBucketWorkload[b]);
        wlWeightSum[wl] += std::max(0.0, params.pgoBucketWeights[b]);
    }
    double sumStaticOrd = 0.0;
    double sumExpOrd = 0.0;
    double sumLoadOrd = 0.0;
    for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
    {
        sumStaticOrd += static_cast<double>(parts[p].staticFull);
        sumExpOrd += static_cast<double>(parts[p].exp0 + parts[p].exp1);
        sumLoadOrd += (load0[p] + load1[p]);
    }
    const double meanStaticOrd = (ordN > 0u) ? (sumStaticOrd / static_cast<double>(ordN)) : 0.0;
    const double meanExpOrd = (ordN > 0u) ? (sumExpOrd / static_cast<double>(ordN)) : 0.0;
    const double meanLoadOrd = (ordN > 0u) ? (sumLoadOrd / static_cast<double>(ordN)) : 0.0;
    const double loadPerSf = (meanStaticOrd > 1.0 && meanLoadOrd > 1.0)
        ? (meanLoadOrd / meanStaticOrd)
        : 0.25;
    for (uint32_t p = 0; p < kMaxParts; ++p)
    {
        const auto &pm = parts[p];
        const double sf = static_cast<double>(pm.staticFull);
        const double baseLoad = load0[p] + load1[p];
        double worstLoad = baseLoad;
        double blendedLoad = baseLoad;
        if (hasBuckets)
        {
            const double dpicBits = static_cast<double>(pm.dpicOperandBits + pm.dpicResultBits);
            const double staticFloor = params.alphaRaw * sf
                                     + pgoStaticFootprintOverflowHinge(pm.staticFull, meanStaticOrd, pm.exp0 + pm.exp1, meanExpOrd)
                                     + pgoTwoEvalOverheadUnits(pm, meanStaticOrd, params.pgoLedger)
                                     + pgoBundledRecvOverflowHinge(pm.bundledRecvWords,
                                                                   meanStaticOrd,
                                                                   params.pgoBitmaskBoundary)
                                     + params.bankedRowOps * static_cast<double>(pm.banked)
                                     + pgoBankedOverflowHinge(pm.banked, meanStaticOrd)
                                     + params.gammaDpic * dpicBits
                                     + params.pgoSendCommScale * (0.20 * static_cast<double>(pm.uniqueSentWords))
                                     + params.pgoRecvCommScale * pgoStaticRecvBasis(pm.bundledRecvWords,
                                                                                    pm.unbundledRecvWords,
                                                                                    params.pgoBitmaskBoundary,
                                                                                    params.pgoLayoutTransfer);
            std::array<double, kMaxPgoBuckets> wlAcc{};
            for (uint32_t b = 0; b < nBuck; ++b)
            {
                const double wb = std::max(0.0, params.pgoBucketWeights[b]);
                if (wb <= 0.0) continue;
                const uint32_t wl = std::min<uint32_t>(nWl - 1u, params.pgoBucketWorkload[b]);
                const double eB = static_cast<double>(pm.bucketExp0[b]) / 64.0;
                const double sentB = static_cast<double>(pm.bucketActSentUnits[b]) / static_cast<double>(kFlipRateScale);
                const double recvB = static_cast<double>(pm.bucketActRecvUnits[b]) / static_cast<double>(kFlipRateScale);
                const double lB = staticFloor
                                + (1.0 - params.alphaRaw) * eB
                                + params.pgoSendCommScale * (4.0 * sentB)
                                + params.pgoRecvCommScale * (10.0 * recvB);
                wlAcc[wl] += wb * lB;
            }
            for (uint32_t wl = 0; wl < nWl; ++wl)
            {
                if (wlWeightSum[wl] > 1e-9)
                    worstLoad = std::max(worstLoad, wlAcc[wl] / wlWeightSum[wl]);
            }
            blendedLoad = 0.50 * baseLoad + 0.50 * worstLoad;
        }
        if (outBlendedPartLoad != nullptr) (*outBlendedPartLoad)[p] = blendedLoad;
        if (p < isolatedCount) continue;
        // Host lane shares its physical core (L1I/L2 + execution units) with the driver / NEMU DiffTest thread:
        // avoid stateful C++ DPI CModels, two-eval partitions, and giant .text monsters.
        const double pureDynWorstLoad = worstLoad - params.alphaRaw * sf;
        const double dpicHostPen =
            2.0 * static_cast<double>(pm.dpicOperandBits + pm.dpicResultBits) +
            400.0 * static_cast<double>(pm.dpicCalls);
        const double nseHostPen = (pm.nonSingleEvalAtoms > 0u) ? (0.50 * meanLoadOrd + 20000.0) : 0.0;
        const double sfHostPen =
            loadPerSf * (0.04 * sf + 0.25 * std::max(0.0, sf - 1.50 * meanStaticOrd));
        hostScore[p] = pureDynWorstLoad + (params.pgoLedger ? (sfHostPen + dpicHostPen + nseHostPen) : 0.0);
    }
    return hostScore;
}

using BucketLoads = std::array<std::array<double, kMaxPgoBuckets>, kMaxParts>;

// Each column is an independent ranking. Merge adjacent descending runs by
// comparing mirrored pairs, then halving the stride inside each run. All
// comparators put the greater load on the left, so an omitted tail behaves
// exactly like padding with negative infinity.
inline void rankBucketLoads(BucketLoads &loads, uint32_t rows, uint32_t buckets)
{
    static_assert((kMaxParts & (kMaxParts - 1)) == 0);
    for (uint32_t width = 2; width <= kMaxParts; width *= 2)
    {
        for (uint32_t step = width / 2; step; step /= 2)
        {
            const auto partnerMask = (step == width / 2) ? width - 1 : step;
            for (uint32_t i = 0; i < rows; ++i)
            {
                const uint32_t j = i ^ partnerMask;
                if (j <= i || j >= rows) continue;
                for (uint32_t b = 0; b < buckets; ++b)
                {
                    const double a = loads[i][b], c = loads[j][b];
                    loads[i][b] = std::max(a, c);
                    loads[j][b] = std::min(c, a);
                }
            }
        }
    }
}

inline double pieceObjectiveWeight(const ObjectiveParams &params)
{
    return params.pgoLedger && params.fusedBarrier ? 0.00025 : 0.0;
}

inline PhaseScores computePhaseScores(const std::array<PartMetrics, kMaxParts> &parts,
                                      uint64_t totalCommWords,
                                      uint32_t isolatedCount,
                                      const ObjectiveParams &params,
                                      uint64_t activeTotalWordUnits = 0,
                                      uint64_t negCutPairs = 0,
                                      uint64_t pieceKm1 = 0)
{
    PhaseScores s;
    const uint32_t ordN = kMaxParts - isolatedCount;
    double ordMeanStatic = 0.0;
    double ordMeanStaticForHinge = 0.0;
    double ordMeanExpScaled = 0.0;
    if (params.pgoLedger && ordN > 0u)
    {
        double sumSf = 0.0;
        double sumExp = 0.0;
        for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
        {
            sumSf += static_cast<double>(parts[p].staticFull);
            sumExp += static_cast<double>(parts[p].exp0 + parts[p].exp1);
        }
        ordMeanStatic = sumSf / static_cast<double>(ordN);
        ordMeanExpScaled = sumExp / static_cast<double>(ordN);
        if (ordN >= 16u) ordMeanStaticForHinge = ordMeanStatic;
    }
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
               + pgoBankedOverflowHinge(pm.banked, ordMeanStaticForHinge)
               + params.gammaDpic * dpicBits
               + params.pgoSendCommScale * (4.0 * actSentWords + 0.20 * static_cast<double>(pm.uniqueSentWords));
            l1 = (1.0 - params.alphaRaw) * (totE * (1.0 - frac0))
               + params.alphaRaw * (sf * (1.0 - frac0))
               + pgoStaticFootprintOverflowHinge(pm.staticFull, ordMeanStaticForHinge, pm.exp0 + pm.exp1, ordMeanExpScaled)
               + pgoTwoEvalOverheadUnits(pm, ordMeanStatic, params.pgoLedger)
               + pgoBundledRecvOverflowHinge(pm.bundledRecvWords, ordMeanStaticForHinge, params.pgoBitmaskBoundary)
               + params.pgoRecvCommScale * (10.0 * actRecvWords
                                            + pgoStaticRecvBasis(pm.bundledRecvWords,
                                                                 pm.unbundledRecvWords,
                                                                 params.pgoBitmaskBoundary,
                                                                 params.pgoLayoutTransfer));
        }

        s.load0[p] = l0;
        s.load1[p] = l1;
        s.effCombined[p] = l0 + l1;
        s.sumAll += (l0 + l1);
        if (idx == 0 || l0 > s.max0) { s.max0 = l0; s.maxPart0 = p; }
        if (idx == 0 || l1 > s.max1) { s.max1 = l1; s.maxPart1 = p; }
        sorted0[idx] = l0;
        sorted1[idx] = l1;
        ++idx;
    }
    if (params.pgoLedger && params.fusedBarrier &&
        params.ccxHostLane >= 0 && static_cast<uint32_t>(params.ccxHostLane) < kMaxParts &&
        ordN >= 16u && s.sumAll > 0.0)
    {
        const auto hScores = computeHostCandidateScores(parts, s.load0, s.load1, isolatedCount, params);
        uint32_t bestHostP = isolatedCount;
        for (uint32_t p = isolatedCount + 1u; p < kMaxParts; ++p)
        {
            if (hScores[p] + 1e-9 < hScores[bestHostP]) bestHostP = p;
        }
        s.hostCandPart = bestHostP;
        s.hostOverheadUnits = 0.36 * (s.sumAll / static_cast<double>(ordN));
        s.effCombined[bestHostP] += s.hostOverheadUnits;
    }
    for (uint32_t r = 0; r < ordN; ++r)
    {
        const uint32_t p = isolatedCount + r;
        const double effC = s.effCombined[p];
        if (r == 0 || effC > s.maxCombined)
        {
            s.maxCombined = effC;
            s.maxPartCombined = p;
        }
        sortedComb[r] = effC;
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
    s.scalarEnvCombined = s.envCombined;

    // POSTCUT4 steady-state bucketed barrier envelope objective:
    // Minimizes sum_b omega_b * env_b(L_{.,b}) + multi-workload normalized minimax,
    // directly penalizing co-bursting partitions and rewarding phase-complementary co-location.
    if (params.pgoLedger && params.fusedBarrier &&
        params.pgoBucketCount >= 2 && params.pgoBucketCount <= kMaxPgoBuckets && ordN > 0 && wSum > 0.0)
    {
        constexpr double kExpScale = 64.0;
        constexpr double kFlipScale = static_cast<double>(kFlipRateScale);
        const uint32_t nBuck = params.pgoBucketCount;
        const uint32_t nWl = std::min<uint32_t>(kMaxPgoBuckets, std::max<uint32_t>(1u, params.pgoWorkloadCount));

        std::array<double, kMaxParts> partStaticFloor{};
        for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
        {
            const auto &pm = parts[p];
            const double sf = static_cast<double>(pm.staticFull);
            const double dpicBits = static_cast<double>(pm.dpicOperandBits + pm.dpicResultBits);
            partStaticFloor[p] = params.alphaRaw * sf
                               + pgoStaticFootprintOverflowHinge(pm.staticFull, ordMeanStaticForHinge, pm.exp0 + pm.exp1, ordMeanExpScaled)
                               + pgoTwoEvalOverheadUnits(pm, ordMeanStatic, params.pgoLedger)
                               + pgoBundledRecvOverflowHinge(pm.bundledRecvWords,
                                                             ordMeanStaticForHinge,
                                                             params.pgoBitmaskBoundary)
                               + params.bankedRowOps * static_cast<double>(pm.banked)
                               + pgoBankedOverflowHinge(pm.banked, ordMeanStaticForHinge)
                               + params.gammaDpic * dpicBits
                               + params.pgoSendCommScale * (0.20 * static_cast<double>(pm.uniqueSentWords))
                               + params.pgoRecvCommScale * pgoStaticRecvBasis(pm.bundledRecvWords,
                                                                              pm.unbundledRecvWords,
                                                                              params.pgoBitmaskBoundary,
                                                                              params.pgoLayoutTransfer);
        }

        double bEnvMean = 0.0;
        double muAll = 0.0;
        std::array<double, kMaxPgoBuckets> wlWeightSum{};
        std::array<double, kMaxPgoBuckets> wlEnvSum{};
        std::array<double, kMaxPgoBuckets> wlMeanSum{};
        BucketLoads loads;
        std::array<double, kMaxPgoBuckets> sums{}, envelopes{};
        for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
        {
            const auto &pm = parts[p];
            for (uint32_t b = 0; b < nBuck; ++b)
            {
                const double eB = static_cast<double>(pm.bucketExp0[b]) / kExpScale;
                const double sentB = static_cast<double>(pm.bucketActSentUnits[b]) / kFlipScale;
                const double recvB = static_cast<double>(pm.bucketActRecvUnits[b]) / kFlipScale;
                const double lB = partStaticFloor[p]
                                + (1.0 - params.alphaRaw) * eB
                                + params.pgoSendCommScale * (4.0 * sentB)
                                + params.pgoRecvCommScale * (10.0 * recvB)
                                + ((p == s.hostCandPart) ? s.hostOverheadUnits : 0.0);
                loads[p - isolatedCount][b] = lB;
                sums[b] += lB;
            }
        }
        rankBucketLoads(loads, ordN, nBuck);
        double tw = 1.0;
        for (uint32_t r = 0; r < ordN; ++r)
        {
            for (uint32_t b = 0; b < nBuck; ++b)
                envelopes[b] += tw * loads[r][b];
            tw *= params.theta;
        }
        for (uint32_t b = 0; b < nBuck; ++b)
        {
            const double wb = params.pgoBucketWeights[b];
            if (wb <= 0.0) continue;
            const double envB = envelopes[b] / wSum;
            const double muB = sums[b] / static_cast<double>(ordN);
            bEnvMean += wb * envB;
            muAll += wb * muB;
            const uint32_t wl = std::min<uint32_t>(nWl - 1u, params.pgoBucketWorkload[b]);
            wlWeightSum[wl] += wb;
            wlEnvSum[wl] += wb * envB;
            wlMeanSum[wl] += wb * muB;
        }

        s.bucketEnvMean = bEnvMean;
        double worstRatio = 0.0;
        uint32_t activeWls = 0;
        for (uint32_t wl = 0; wl < nWl; ++wl)
        {
            if (wlWeightSum[wl] > 1e-9 && wlMeanSum[wl] > 1e-6)
            {
                ++activeWls;
                const double wEnv = wlEnvSum[wl] / wlWeightSum[wl];
                const double wMu = wlMeanSum[wl] / wlWeightSum[wl];
                worstRatio = std::max(worstRatio, wEnv / wMu);
            }
        }
        s.workloadWorstNormEnv = (activeWls >= 1 && muAll > 0.0) ? (muAll * worstRatio) : bEnvMean;
        if (activeWls >= 2 && params.pgoWorkloadMinimaxMix > 0.0)
        {
            const double mix = std::clamp(params.pgoWorkloadMinimaxMix, 0.0, 1.0);
            s.envCombined = (1.0 - mix) * bEnvMean + mix * s.workloadWorstNormEnv;
        }
        else
        {
            s.envCombined = bEnvMean;
        }
    }
    else
    {
        s.bucketEnvMean = s.envCombined;
        s.workloadWorstNormEnv = s.envCombined;
    }

    const double primaryEnv = params.fusedBarrier ? s.envCombined : (s.env0 + s.env1);
    const double commPenalty = params.pgoLedger
        ? (0.17 * (static_cast<double>(activeTotalWordUnits) / static_cast<double>(kFlipRateScale))
           + 0.045 * static_cast<double>(totalCommWords))
        : static_cast<double>(totalCommWords);
    // In fused-barrier mode, cutting any non-replicable negedge latch/state owner or localized
    // derived-clock event trigger away from its consumer destroys single_eval_fused and injects
    // mid-cycle spin-wait barriers.
    const double negCutPenalty = params.fusedBarrier
        ? (25000.0 * static_cast<double>(negCutPairs))
        : 0.0;
    // Prevent cold-heavy static-saturated partitions (normalized static share far exceeding dynamic share)
    // from locking a worker core below 0.85x mean dynamic load, which otherwise shifts 1/32 of active bursts
    // onto the remaining 31 cores and inflates cycle-by-cycle barrier spin slack.
    double starvedPenalty = 0.0;
    if (params.pgoLedger && params.fusedBarrier && ordN >= 16u && s.sumAll > 0.0)
    {
        double sumStatic = 0.0;
        for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
            sumStatic += static_cast<double>(parts[p].staticFull);
        const double ordMean = s.sumAll / static_cast<double>(ordN);
        const double ordMeanStatic = sumStatic / static_cast<double>(ordN);
        if (ordMeanStatic > 0.0)
        {
            for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
            {
                if (p == s.hostCandPart) continue;
                const double combP = s.load0[p] + s.load1[p];
                const double deficit = 0.85 * ordMean - combP;
                if (deficit <= 0.0) continue;
                const double sfRatio = static_cast<double>(parts[p].staticFull) / ordMeanStatic;
                const double combRatio = combP / ordMean;
                const double coldExcess = sfRatio - combRatio;
                const double coldGate = std::clamp((coldExcess - 0.50) / 0.50, 0.0, 1.0);
                starvedPenalty += 1.25 * coldGate * deficit;
            }
        }
    }
    const double km1ObjPenalty = pieceObjectiveWeight(params) * static_cast<double>(pieceKm1);
    s.objective = primaryEnv + params.etaSum * s.sumAll + params.commWeight * commPenalty +
                  negCutPenalty + starvedPenalty + km1ObjPenalty;
    return s;
}

} // namespace postcut
