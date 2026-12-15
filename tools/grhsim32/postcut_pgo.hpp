#pragma once

#include "postcut_model.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace postcut_pgo
{

inline constexpr char kOpTableMagic[16] = {
    'G', 'R', 'H', 'S', 'I', 'M', '_', 'P', 'C', 'O', 'P', '_', 'V', '1', '\0', '\0'};

inline constexpr char kProfileMagic[16] = {
    'G', 'R', 'H', 'S', 'I', 'M', '_', 'P', 'G', 'O', 'P', '_', 'V', '1', '\0', '\0'};

inline constexpr char kProfileMagicV2[16] = {
    'G', 'R', 'H', 'S', 'I', 'M', '_', 'P', 'G', 'O', 'P', '_', 'V', '2', '\0', '\0'};

inline constexpr char kProfileMagicV3[16] = {
    'G', 'R', 'H', 'S', 'I', 'M', '_', 'P', 'G', 'O', 'P', '_', 'V', '3', '\0', '\0'};

inline constexpr uint32_t kBucketRateQ14Scale = 16384u;

inline uint64_t fnv1a64(std::string_view sv) noexcept
{
    uint64_t h = 0xcbf29ce484222325ULL;
    for (unsigned char c : sv)
    {
        h ^= static_cast<uint64_t>(c);
        h *= 0x100000001b3ULL;
    }
    return h;
}

enum class OpPgoClass : uint8_t
{
    kCompute = 0,
    kWriteConstEn = 1,
    kWriteGuarded = 2,
    kWriteSparseConst = 3,
    kWriteSparseGuarded = 4,
    kDpicCall = 5,
};

struct OpTableRecord
{
    uint64_t opSymHash = 0;               // 64-bit FNV-1a of graph.opSymbol(opId)
    uint32_t demandId = 0;                // index in ModelData::demandOffsets
    int32_t condItemIdx = -1;             // -1 => demandFixedExp0/1 via fixedMask; >= 0 => condItems[condItemIdx]
    uint32_t bodyWork = 0;                // compute: fullWork; write: wWords (width words)
    uint32_t staticExpWork = 0;           // exact POSTCUT1 expWork contributed by this op
    uint32_t dataProducerRec = UINT32_MAX;// write: data defOp rec; compute: primary operand producer rec
    uint32_t auxLinkRec = UINT32_MAX;     // write: enable defOp rec; compute: primary consumer rec (inlining parent)
    float staticPrior = 0.0f;             // compute: prior; write: writeEnProb (or dataTau for sparseConst)
    float staticFlip = 0.0f;              // write: writeFlipProb
    float staticAuxTau = 0.0f;            // sparseGuarded / writeGuarded: enTau
    float staticDataTau = 0.0f;           // sparseGuarded / sparseConst: dataTau
    uint16_t enGroup = 1;                 // 1..64 enable-sharing group size
    uint8_t fixedMask = 0;                // bit 0: fixedExp0, bit 1: fixedExp1 (used when condItemIdx == -1)
    uint8_t flags = 0;                    // bits 0..2: OpPgoClass; bit 3: isMem; bit 4: isColdDecoupled
    uint32_t pad0 = 0;
};
static_assert(std::is_trivially_copyable_v<OpTableRecord>);
static_assert(sizeof(OpTableRecord) == 56);

struct ValueTableRecord
{
    uint64_t valSymHash = 0;              // 64-bit FNV-1a of graph.valueSymbol(ValueId{ve.key})
    uint32_t writerOpRec = UINT32_MAX;    // primary write port's OpTableRecord index (if any)
    uint32_t readerOffset = 0;            // offset into OpTableData::valueReaderOpRecs
    uint16_t readerCount = 0;             // up to 16 compute reader OpTableRecord indices
    uint16_t pad0 = 0;
    float staticTau = 0.05f;              // static transition rate sp.valTau[ve.key]
};
static_assert(std::is_trivially_copyable_v<ValueTableRecord>);

struct OpTableData
{
    uint32_t atomCount = 0;
    uint32_t demandCount = 0;
    uint32_t condItemCount = 0;
    uint32_t valueCount = 0;
    std::vector<OpTableRecord> ops;
    std::vector<ValueTableRecord> values;
    std::vector<uint32_t> valueReaderOpRecs;
    std::vector<uint32_t> nonSingleEvalAtoms; // optional sorted unique atom indices blocking single_eval_fused
};

inline void writeOpTable(const OpTableData &t, const std::filesystem::path &path)
{
    if (!path.parent_path().empty())
        std::filesystem::create_directories(path.parent_path());
    std::ofstream os(path, std::ios::binary | std::ios::trunc);
    if (!os) throw std::runtime_error("cannot open postcut op table for write: " + path.string());
    os.write(kOpTableMagic, sizeof(kOpTableMagic));
    postcut::detail_io::writePod(os, t.atomCount);
    postcut::detail_io::writePod(os, t.demandCount);
    postcut::detail_io::writePod(os, t.condItemCount);
    postcut::detail_io::writePod(os, t.valueCount);
    postcut::detail_io::writeVec(os, t.ops);
    postcut::detail_io::writeVec(os, t.values);
    postcut::detail_io::writeVec(os, t.valueReaderOpRecs);
    if (!t.nonSingleEvalAtoms.empty())
    {
        postcut::detail_io::writeVec(os, t.nonSingleEvalAtoms);
    }
    if (!os) throw std::runtime_error("failed writing postcut op table: " + path.string());
}

inline OpTableData readOpTable(const std::filesystem::path &path)
{
    std::ifstream is(path, std::ios::binary);
    if (!is) throw std::runtime_error("cannot open postcut op table: " + path.string());
    char magic[sizeof(kOpTableMagic)]{};
    is.read(magic, sizeof(magic));
    if (!is || std::memcmp(magic, kOpTableMagic, sizeof(kOpTableMagic)) != 0)
        throw std::runtime_error("invalid postcut op table magic: " + path.string());
    OpTableData t;
    t.atomCount = postcut::detail_io::readPod<uint32_t>(is);
    t.demandCount = postcut::detail_io::readPod<uint32_t>(is);
    t.condItemCount = postcut::detail_io::readPod<uint32_t>(is);
    t.valueCount = postcut::detail_io::readPod<uint32_t>(is);
    postcut::detail_io::readVec(is, t.ops);
    postcut::detail_io::readVec(is, t.values);
    postcut::detail_io::readVec(is, t.valueReaderOpRecs);
    if (is.peek() != std::char_traits<char>::eof())
    {
        postcut::detail_io::readVec(is, t.nonSingleEvalAtoms);
    }
    return t;
}

// Aggregated empirical observations mapped from a Stage-1 PGO probe run.
struct MappedOpSample
{
    uint64_t opSymHash = 0;
    uint32_t minFires = 0;   // min fire count across partition copies
    uint32_t maxFires = 0;   // max fire count across partition copies
    uint8_t isCommitEn = 0;  // bit 0: 1 if commit enable guard, 0 if compute supernode; bits 1..7 (when bit 0 == 0): clamped mean supernode op count [1..127] (0 => legacy unknown)
    uint8_t copyCount = 1;
    uint16_t emittedStmtQ4 = 0; // fixed-point (1/16) emitted C++ statement units from Stage-1 sched_*.cpp (0 => fallback)
    uint32_t sumFires = 0;   // sum of fire counts across partition copies (for exact 32-core work conservation)
};
static_assert(std::is_trivially_copyable_v<MappedOpSample>);
static_assert(sizeof(MappedOpSample) == 24);

struct MappedValSliceSample
{
    uint64_t valSymHash = 0;
    uint32_t minFires = 0;   // empirical wakeup count of repcut_in_slice_<val> supernode
    uint32_t pad = 0;
};
static_assert(std::is_trivially_copyable_v<MappedValSliceSample>);
static_assert(sizeof(MappedValSliceSample) == 16);

struct MappedDpiSample
{
    uint64_t opSymHash = 0;  // 64-bit FNV-1a of kDpicCall op symbol
    uint32_t callCount = 0;  // observed dynamic calls during sampled window (mean across copies)
    uint8_t copyCount = 1;
    uint8_t pad0 = 0;
    uint16_t pad1 = 0;
    double totalMs = 0.0;    // measured wall-clock milliseconds during sampled window (mean across copies)
};
static_assert(std::is_trivially_copyable_v<MappedDpiSample>);
static_assert(sizeof(MappedDpiSample) == 24);

struct PgoProfileData
{
    uint64_t warmupCycles = 0;
    uint64_t sampledCycles = 0;
    std::array<double, postcut::kMaxParts> partEvalMs{};
    std::array<double, postcut::kMaxParts> partInputApplyMs{};
    std::array<double, postcut::kMaxParts> partUpdatePushMs{};
    std::vector<MappedOpSample> opSamples;
    std::vector<MappedValSliceSample> valSliceSamples;
    // Optional V2 extensions (per-call-site DPI timing + clean uninstrumented Stage-1 partition timing flag)
    bool hasCleanPartTiming = false;
    std::vector<MappedDpiSample> dpiSamples;
    // Optional V3 steady-state multi-bucket / multi-workload extensions (for barrier_slack reduction)
    uint32_t numWorkloads = 0;
    uint32_t numBuckets = 0;
    uint32_t numRateProfiles = 0;
    std::vector<uint8_t> bucketWorkloadIds;     // size == numBuckets
    std::vector<uint64_t> bucketCycles;         // size == numBuckets
    std::vector<double> bucketWeights;          // size == numBuckets, sum == 1.0
    std::vector<uint16_t> bucketRateTableQ14;   // size == numRateProfiles * numBuckets (16384 == 1.0 fire/cycle)
    std::vector<uint32_t> opBucketProfileIdx;   // size == opSamples.size(), each < numRateProfiles
    std::vector<uint32_t> valBucketProfileIdx;  // size == valSliceSamples.size(), each < numRateProfiles
    std::vector<double> dpiBucketMs;            // size == dpiSamples.size() * numBuckets (scaled to sampledCycles)

    double opBucketRate(std::size_t opIdx, uint32_t b) const noexcept
    {
        const std::size_t pIdx = opBucketProfileIdx[opIdx];
        return static_cast<double>(bucketRateTableQ14[pIdx * numBuckets + b]) /
               static_cast<double>(kBucketRateQ14Scale);
    }

    double valBucketRate(std::size_t valIdx, uint32_t b) const noexcept
    {
        const std::size_t pIdx = valBucketProfileIdx[valIdx];
        return static_cast<double>(bucketRateTableQ14[pIdx * numBuckets + b]) /
               static_cast<double>(kBucketRateQ14Scale);
    }
};

inline void writePgoProfile(const PgoProfileData &prof, const std::filesystem::path &path)
{
    if (!path.parent_path().empty())
        std::filesystem::create_directories(path.parent_path());
    std::ofstream os(path, std::ios::binary | std::ios::trunc);
    if (!os) throw std::runtime_error("cannot open PGO profile for write: " + path.string());
    const bool isV3 = (prof.numBuckets >= 2);
    const bool isV2 = isV3 || prof.hasCleanPartTiming || !prof.dpiSamples.empty();
    os.write(isV3 ? kProfileMagicV3 : (isV2 ? kProfileMagicV2 : kProfileMagic), sizeof(kProfileMagic));
    postcut::detail_io::writePod(os, prof.warmupCycles);
    postcut::detail_io::writePod(os, prof.sampledCycles);
    postcut::detail_io::writePod(os, prof.partEvalMs);
    postcut::detail_io::writePod(os, prof.partInputApplyMs);
    postcut::detail_io::writePod(os, prof.partUpdatePushMs);
    postcut::detail_io::writeVec(os, prof.opSamples);
    postcut::detail_io::writeVec(os, prof.valSliceSamples);
    if (isV2)
    {
        const uint8_t cleanFlag = prof.hasCleanPartTiming ? 1u : 0u;
        postcut::detail_io::writePod(os, cleanFlag);
        postcut::detail_io::writeVec(os, prof.dpiSamples);
    }
    if (isV3)
    {
        postcut::detail_io::writePod(os, prof.numWorkloads);
        postcut::detail_io::writePod(os, prof.numBuckets);
        postcut::detail_io::writePod(os, prof.numRateProfiles);
        postcut::detail_io::writeVec(os, prof.bucketWorkloadIds);
        postcut::detail_io::writeVec(os, prof.bucketCycles);
        postcut::detail_io::writeVec(os, prof.bucketWeights);
        postcut::detail_io::writeVec(os, prof.bucketRateTableQ14);
        postcut::detail_io::writeVec(os, prof.opBucketProfileIdx);
        postcut::detail_io::writeVec(os, prof.valBucketProfileIdx);
        postcut::detail_io::writeVec(os, prof.dpiBucketMs);
    }
    if (!os) throw std::runtime_error("failed writing PGO profile: " + path.string());
}

inline PgoProfileData readPgoProfile(const std::filesystem::path &path)
{
    std::ifstream is(path, std::ios::binary);
    if (!is) throw std::runtime_error("cannot open PGO profile: " + path.string());
    char magic[sizeof(kProfileMagic)]{};
    is.read(magic, sizeof(magic));
    const bool isV1 = is && (std::memcmp(magic, kProfileMagic, sizeof(kProfileMagic)) == 0);
    const bool isV2 = is && (std::memcmp(magic, kProfileMagicV2, sizeof(kProfileMagicV2)) == 0);
    const bool isV3 = is && (std::memcmp(magic, kProfileMagicV3, sizeof(kProfileMagicV3)) == 0);
    if (!isV1 && !isV2 && !isV3)
        throw std::runtime_error("invalid PGO profile magic: " + path.string());
    PgoProfileData prof;
    prof.warmupCycles = postcut::detail_io::readPod<uint64_t>(is);
    prof.sampledCycles = postcut::detail_io::readPod<uint64_t>(is);
    prof.partEvalMs = postcut::detail_io::readPod<std::array<double, postcut::kMaxParts>>(is);
    prof.partInputApplyMs = postcut::detail_io::readPod<std::array<double, postcut::kMaxParts>>(is);
    prof.partUpdatePushMs = postcut::detail_io::readPod<std::array<double, postcut::kMaxParts>>(is);
    postcut::detail_io::readVec(is, prof.opSamples);
    postcut::detail_io::readVec(is, prof.valSliceSamples);
    if (isV2 || isV3)
    {
        const uint8_t cleanFlag = postcut::detail_io::readPod<uint8_t>(is);
        prof.hasCleanPartTiming = (cleanFlag != 0u);
        postcut::detail_io::readVec(is, prof.dpiSamples);
    }
    if (isV3)
    {
        prof.numWorkloads = postcut::detail_io::readPod<uint32_t>(is);
        prof.numBuckets = postcut::detail_io::readPod<uint32_t>(is);
        prof.numRateProfiles = postcut::detail_io::readPod<uint32_t>(is);
        if (prof.numBuckets < 2 || prof.numBuckets > 32 || prof.numWorkloads == 0 || prof.numWorkloads > prof.numBuckets)
            throw std::runtime_error("invalid V3 bucket dimensions in PGO profile: " + path.string());
        postcut::detail_io::readVec(is, prof.bucketWorkloadIds);
        postcut::detail_io::readVec(is, prof.bucketCycles);
        postcut::detail_io::readVec(is, prof.bucketWeights);
        postcut::detail_io::readVec(is, prof.bucketRateTableQ14);
        postcut::detail_io::readVec(is, prof.opBucketProfileIdx);
        postcut::detail_io::readVec(is, prof.valBucketProfileIdx);
        postcut::detail_io::readVec(is, prof.dpiBucketMs);
        const std::size_t b = prof.numBuckets;
        if (prof.bucketWorkloadIds.size() != b ||
            prof.bucketCycles.size() != b ||
            prof.bucketWeights.size() != b ||
            prof.bucketRateTableQ14.size() != static_cast<std::size_t>(prof.numRateProfiles) * b ||
            prof.opBucketProfileIdx.size() != prof.opSamples.size() ||
            prof.valBucketProfileIdx.size() != prof.valSliceSamples.size() ||
            prof.dpiBucketMs.size() != prof.dpiSamples.size() * b)
        {
            throw std::runtime_error("mismatched V3 bucket vector sizes in PGO profile: " + path.string());
        }
        for (uint32_t pIdx : prof.opBucketProfileIdx)
        {
            if (pIdx >= prof.numRateProfiles)
                throw std::runtime_error("out-of-range opBucketProfileIdx in V3 PGO profile: " + path.string());
        }
        for (uint32_t pIdx : prof.valBucketProfileIdx)
        {
            if (pIdx >= prof.numRateProfiles)
                throw std::runtime_error("out-of-range valBucketProfileIdx in V3 PGO profile: " + path.string());
        }
    }
    return prof;
}

inline uint64_t evalOpExpWork(const OpTableRecord &rec, double pPrimary, double pFlip, double pAuxTau) noexcept
{
    constexpr double kScale = 64.0;
    const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
    const bool isMem = (rec.flags & 0x08u) != 0u;
    const uint64_t wWords = rec.bodyWork;

    if (cls == OpPgoClass::kCompute)
    {
        return std::max<uint64_t>(
            1ULL, static_cast<uint64_t>(std::llround(static_cast<double>(64ULL * rec.bodyWork) * pPrimary)));
    }

    double expOps = 0.0;
    if (cls == OpPgoClass::kWriteConstEn)
    {
        expOps = isMem
            ? static_cast<double>(2ULL + wWords)
            : (static_cast<double>(1ULL + 2ULL * wWords) + 3.0 * pFlip);
    }
    else if (cls == OpPgoClass::kWriteGuarded)
    {
        const double enCheckOps = 2.0 / static_cast<double>(std::max<uint16_t>(1u, rec.enGroup));
        expOps = enCheckOps +
                 pPrimary * static_cast<double>(isMem ? (2ULL + wWords) : (1ULL + 2ULL * wWords)) +
                 (isMem ? 0.0 : 3.0 * pFlip);
    }
    else if (cls == OpPgoClass::kWriteSparseConst)
    {
        const double dataTau = std::clamp(pPrimary, 0.0, 1.0);
        const double pChunk = 1.0 - std::pow(1.0 - dataTau, 16);
        expOps = (2.0 / 1024.0) + dataTau +
                 pChunk * static_cast<double>(1ULL + 2ULL * wWords) +
                 3.0 * pFlip;
    }
    else // kWriteSparseGuarded
    {
        const double grp = static_cast<double>(std::max<uint16_t>(1u, rec.enGroup));
        const double dataTau = std::clamp(pAuxTau, 0.0, 1.0);
        const double enTau = std::clamp(static_cast<double>(rec.staticAuxTau), 0.0, 1.0);
        const double execProb = std::min(pPrimary, std::max(dataTau, pFlip));
        expOps = (3.0 / (64.0 * grp)) +
                 (enTau + dataTau) / grp +
                 execProb * static_cast<double>(1ULL + 2ULL * wWords) +
                 3.0 * pFlip;
    }
    return std::max<uint64_t>(1ULL, static_cast<uint64_t>(std::llround(kScale * expOps)));
}

} // namespace postcut_pgo
