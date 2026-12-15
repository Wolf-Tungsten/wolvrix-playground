#include "postcut_model.hpp"
#include "postcut_pgo.hpp"
#include "state_cut.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <climits>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <future>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <numeric>
#include <span>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace
{

using namespace postcut;
using namespace postcut_pgo;

std::vector<uint32_t> readAssignmentText(const std::filesystem::path &path, uint32_t expectedAtoms)
{
    std::ifstream is(path);
    if (!is) throw std::runtime_error("cannot open assignment file: " + path.string());
    std::vector<uint32_t> assign;
    assign.reserve(expectedAtoms);
    uint32_t v = 0;
    while (is >> v)
    {
        if (v >= kMaxParts) throw std::runtime_error("invalid partition label in " + path.string());
        assign.push_back(v);
    }
    if (assign.size() != expectedAtoms)
    {
        throw std::runtime_error("assignment atom count mismatch in " + path.string() +
                                 ": got " + std::to_string(assign.size()) +
                                 ", expected " + std::to_string(expectedAtoms));
    }
    return assign;
}

void verifyOpTableConservation(const ModelData &m, const OpTableData &opTable)
{
    if (opTable.atomCount != m.atomCount ||
        opTable.demandCount != m.demandCount() ||
        opTable.condItemCount != m.condItems.size() ||
        opTable.valueCount != m.valueCount() ||
        opTable.values.size() != m.values.size())
    {
        throw std::runtime_error("op_table dimensions do not match postcut_model.bin");
    }

    std::vector<uint64_t> exp0(m.demandCount(), 0ULL);
    std::vector<uint64_t> exp1(m.demandCount(), 0ULL);
    std::vector<uint64_t> condExp(m.condItems.size(), 0ULL);

    for (const auto &rec : opTable.ops)
    {
        if (rec.demandId >= exp0.size())
            throw std::runtime_error("op_table record demandId out of range");
        if (rec.condItemIdx < 0)
        {
            if (rec.fixedMask & 1u) exp0[rec.demandId] += rec.staticExpWork;
            if (rec.fixedMask & 2u) exp1[rec.demandId] += rec.staticExpWork;
        }
        else
        {
            const auto ci = static_cast<std::size_t>(rec.condItemIdx);
            if (ci >= condExp.size())
                throw std::runtime_error("op_table record condItemIdx out of range");
            condExp[ci] += rec.staticExpWork;
        }
    }

    for (uint32_t d = 0; d < m.demandCount(); ++d)
    {
        if (exp0[d] != m.demandFixedExp0[d] || exp1[d] != m.demandFixedExp1[d])
        {
            throw std::runtime_error("op_table static conservation mismatch at demand " + std::to_string(d));
        }
    }
    for (std::size_t ci = 0; ci < m.condItems.size(); ++ci)
    {
        if (condExp[ci] != m.condItems[ci].expWork)
        {
            throw std::runtime_error("op_table static conservation mismatch at condItem " + std::to_string(ci));
        }
    }
}

double pearsonCorr(std::span<const double> xs, std::span<const double> ys)
{
    if (xs.size() != ys.size() || xs.size() < 2) return 0.0;
    const double n = static_cast<double>(xs.size());
    const double mx = std::accumulate(xs.begin(), xs.end(), 0.0) / n;
    const double my = std::accumulate(ys.begin(), ys.end(), 0.0) / n;
    double num = 0.0, dx2 = 0.0, dy2 = 0.0;
    for (std::size_t i = 0; i < xs.size(); ++i)
    {
        const double dx = xs[i] - mx;
        const double dy = ys[i] - my;
        num += dx * dy;
        dx2 += dx * dx;
        dy2 += dy * dy;
    }
    if (dx2 <= 1e-18 || dy2 <= 1e-18) return 0.0;
    return num / std::sqrt(dx2 * dy2);
}

std::vector<double> averageRanks(std::span<const double> vals)
{
    const std::size_t n = vals.size();
    std::vector<std::size_t> idx(n);
    std::iota(idx.begin(), idx.end(), 0);
    std::sort(idx.begin(), idx.end(), [&](std::size_t a, std::size_t b) {
        if (vals[a] != vals[b]) return vals[a] < vals[b];
        return a < b;
    });
    std::vector<double> ranks(n, 0.0);
    std::size_t i = 0;
    while (i < n)
    {
        std::size_t j = i + 1;
        while (j < n && vals[idx[j]] == vals[idx[i]]) ++j;
        const double avgRank = 0.5 * static_cast<double>(i + j - 1) + 1.0;
        for (std::size_t k = i; k < j; ++k) ranks[idx[k]] = avgRank;
        i = j;
    }
    return ranks;
}

double spearmanCorr(std::span<const double> xs, std::span<const double> ys)
{
    if (xs.size() != ys.size() || xs.size() < 2) return 0.0;
    const auto rx = averageRanks(xs);
    const auto ry = averageRanks(ys);
    return pearsonCorr(rx, ry);
}

struct CalibrateOptions
{
    std::filesystem::path activityModelPath;
    bool transfer = false;
    double lambda = 0.05;
    double bankedRowOps = 0.5;
    bool autoBankedRowOps = true; // empirically calibrate pgoBankedRowOps via joint bounded ridge regression
    bool autoGammaDpic = true;
    double fixedGammaDpic = 1.4;
    double gammaEmp = 0.75; // bounded Stage-1 empirical CPI transfer weight [0.0, 1.0] (auto-damped to 0 on noisy hosts via noiseTrust)
    double rhoMin = 0.80;   // lower clamp for Stage-1 empirical CPI transfer (avoids deep downward guilt-by-association discounts)
    double rhoMax = 1.40;   // upper clamp for Stage-1 empirical CPI transfer
    bool autoCommScale = true; // empirically calibrate pgoRecvCommScale & pgoSendCommScale via joint bounded ridge regression
    bool bitmaskBoundary = false; // P0.1 uint64_t + tzcnt bitmask boundary fast path active
};

template <std::size_t N>
bool solveLinearSystem(std::array<std::array<double, N>, N> A,
                       std::array<double, N> b,
                       std::array<double, N> &out)
{
    for (std::size_t col = 0; col < N; ++col)
    {
        std::size_t piv = col;
        for (std::size_t r = col + 1; r < N; ++r)
            if (std::abs(A[r][col]) > std::abs(A[piv][col])) piv = r;
        if (std::abs(A[piv][col]) < 1e-18) return false;
        if (piv != col)
        {
            std::swap(A[col], A[piv]);
            std::swap(b[col], b[piv]);
        }
        for (std::size_t r = col + 1; r < N; ++r)
        {
            const double f = A[r][col] / A[col][col];
            for (std::size_t c = col; c < N; ++c) A[r][c] -= f * A[col][c];
            b[r] -= f * b[col];
        }
    }
    for (std::size_t r = N; r-- > 0;)
    {
        double s = b[r];
        for (std::size_t c = r + 1; c < N; ++c) s -= A[r][c] * out[c];
        out[r] = s / A[r][r];
        if (!std::isfinite(out[r])) return false;
    }
    return true;
}

bool solve3x3(std::array<std::array<double, 3>, 3> A, std::array<double, 3> b, std::array<double, 3> &out)
{
    return solveLinearSystem<3>(A, b, out);
}

struct CalibrateStats
{
    uint64_t opsTotal = 0;
    uint64_t opsComputeDirect = 0;
    uint64_t opsComputeConsProp = 0;
    uint64_t opsComputeProdProp = 0;
    uint64_t opsWriteDirect = 0;
    uint64_t opsWriteProp = 0;
    uint64_t opsDpicTotal = 0;
    uint64_t opsDpicTimed = 0;
    uint64_t opsColdDecoupled = 0;
    uint64_t opsStaticFallback = 0;
    uint64_t valsTotal = 0;
    uint64_t valsCutDirect = 0;
    uint64_t valsReaderBounded = 0;
    uint64_t valsWriterBounded = 0;
    uint64_t valsStaticFallback = 0;
    bool usedDirectDpiTiming = false;
    bool usedCleanPartTiming = false;
    bool usedCalibratedCommScale = false;
    bool usedRidgeCommRegression = false;
    bool usedCalibratedBankedOps = false;
    double baseRtlPearsonR = 0.0;
    double dpiTotalMs = 0.0;
    double dpiTotalWorkAdded = 0.0;
    double dpiKappaUnitsPerMs = 0.0;
    double fittedGammaDpic = 2.0;
    double fittedRecvCommScale = 1.0;
    double fittedSendCommScale = 1.0;
    double staticPearsonR = 0.0;
    double staticSpearmanRho = 0.0;
    double pgoPearsonR = 0.0;
    double pgoSpearmanRho = 0.0;
};

ModelData calibratePostcutModel(const ModelData &inModel,
                                const OpTableData &opTable,
                                const PgoProfileData &prof,
                                std::span<const uint32_t> stage1Assign,
                                uint32_t isolatedCount,
                                uint32_t maxBundleBits,
                                const CalibrateOptions &opts,
                                CalibrateStats *outStats = nullptr)
{
    verifyOpTableConservation(inModel, opTable);
    if (opts.lambda < 0.0 || opts.lambda > 1.0)
        throw std::runtime_error("lambda must be in [0.0, 1.0]");

    ModelData out = inModel;
    out.pgoCalibrated = true;
    out.pgoBitmaskBoundary = opts.bitmaskBoundary;
    if (!opTable.nonSingleEvalAtoms.empty())
    {
        out.atomNonSingleEval.assign(out.atomCount, 0u);
        for (uint32_t a : opTable.nonSingleEvalAtoms)
        {
            if (a < out.atomCount) out.atomNonSingleEval[a] = 1u;
        }
    }
    out.pgoBankedRowOps = opts.bankedRowOps;
    out.pgoGammaDpic = opts.autoGammaDpic ? 2.0 : opts.fixedGammaDpic;

    const double invSampled = 1.0 / static_cast<double>(std::max<uint64_t>(1ULL, prof.sampledCycles));
    const uint32_t numBuckets = (prof.numBuckets >= 2 && prof.numBuckets <= kMaxPgoBuckets) ? prof.numBuckets : 0u;
    // Keep all observations of one operation together. Compute and commit
    // samples can share a symbol but have different rate limits.
    struct Emission
    {
        uint16_t stmtQ4 = 3 * 16;
        uint8_t snCode = 0;
    };
    struct Observation
    {
        double rate = 0;
        uint32_t bucket = UINT32_MAX;
        Emission emission;
    };
    std::unordered_map<uint64_t, Observation> compute, commit;
    compute.reserve(prof.opSamples.size());
    commit.reserve(prof.opSamples.size() / 4);
    bool hasEmittedStmts = false;
    for (std::size_t sIdx = 0; sIdx < prof.opSamples.size(); ++sIdx)
    {
        const auto &s = prof.opSamples[sIdx];
        const bool isCommit = (s.isCommitEn & 1u) != 0u;
        auto &obs = (isCommit ? commit : compute)[s.opSymHash];
        const double copies = static_cast<double>(std::max<uint8_t>(1u, s.copyCount));
        const double meanFires = (s.sumFires > 0)
            ? (static_cast<double>(s.sumFires) / copies)
            : static_cast<double>(s.minFires);
        obs.rate = std::clamp(meanFires * invSampled, 0.0, isCommit ? 1.0 : 4.0);
        if (numBuckets >= 2 && sIdx < prof.opBucketProfileIdx.size())
            obs.bucket = prof.opBucketProfileIdx[sIdx];
        if (!isCommit)
        {
            const uint8_t snCode = static_cast<uint8_t>(s.isCommitEn >> 1u);
            if (snCode > 0u) obs.emission.snCode = snCode;
            if (s.emittedStmtQ4 > 0)
            {
                obs.emission.stmtQ4 = s.emittedStmtQ4;
                hasEmittedStmts = true;
            }
        }
    }

    std::unordered_map<uint64_t, double> valSliceRateByHash;
    std::unordered_map<uint64_t, uint32_t> valSliceProfIdxByHash;
    valSliceRateByHash.reserve(prof.valSliceSamples.size() + 16);
    if (numBuckets >= 2)
        valSliceProfIdxByHash.reserve(prof.valSliceSamples.size() + 16);
    for (std::size_t vIdx = 0; vIdx < prof.valSliceSamples.size(); ++vIdx)
    {
        const auto &vs = prof.valSliceSamples[vIdx];
        valSliceRateByHash[vs.valSymHash] =
            std::clamp(static_cast<double>(vs.minFires) * invSampled, 0.0, 1.0);
        if (numBuckets >= 2 && vIdx < prof.valBucketProfileIdx.size())
            valSliceProfIdxByHash[vs.valSymHash] = prof.valBucketProfileIdx[vIdx];
    }

    std::unordered_map<uint64_t, double> dpiTimeMsByHash;
    std::unordered_map<uint64_t, std::size_t> dpiSampleIdxByHash;
    dpiTimeMsByHash.reserve(prof.dpiSamples.size() + 16);
    dpiSampleIdxByHash.reserve(prof.dpiSamples.size() + 16);
    for (std::size_t dIdx = 0; dIdx < prof.dpiSamples.size(); ++dIdx)
    {
        const auto &ds = prof.dpiSamples[dIdx];
        if (ds.totalMs > 0.0)
            dpiTimeMsByHash[ds.opSymHash] = ds.totalMs;
        dpiSampleIdxByHash[ds.opSymHash] = dIdx;
    }

    enum class RateSrc : uint8_t
    {
        kNone = 0,
        kDirect = 1,
        kConsProp = 2,
        kProdProp = 3,
        kConstEn = 4,
    };

    const std::size_t numOps = opTable.ops.size();
    std::vector<double> rawRate(numOps, 0.0);
    std::vector<RateSrc> src(numOps, RateSrc::kNone);
    std::vector<uint8_t> consHop(numOps, 0u);
    std::vector<uint32_t> opRateProfIdx(numBuckets >= 2 ? numOps : 0u, UINT32_MAX);

    std::vector<Emission> emitted(hasEmittedStmts ? numOps : 0u);
    // 1a. Direct empirical observations
    for (std::size_t i = 0; i < numOps; ++i)
    {
        const auto &rec = opTable.ops[i];
        if ((rec.flags & 0x10u) != 0u) continue; // decoupled cold-only cone
        const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
        if (cls == OpPgoClass::kDpicCall) continue;
        const auto &observed = cls == OpPgoClass::kCompute ? compute : commit;
        if (const auto it = observed.find(rec.opSymHash); it != observed.end())
        {
            rawRate[i] = it->second.rate;
            src[i] = RateSrc::kDirect;
            if (numBuckets >= 2) opRateProfIdx[i] = it->second.bucket;
            if (hasEmittedStmts) emitted[i] = it->second.emission;
        }
        else if (cls == OpPgoClass::kWriteConstEn)
        {
            rawRate[i] = 1.0;
            src[i] = RateSrc::kConstEn;
        }
    }
    compute.clear();
    commit.clear();

    // 1b. Layered consumer-to-producer propagation for expression-inlined / PLA-folded compute ops
    for (unsigned sweep = 1u; sweep <= 24u; ++sweep)
    {
        bool changed = false;
        for (std::size_t i = 0; i < numOps; ++i)
        {
            if (src[i] != RateSrc::kNone) continue;
            const auto &rec = opTable.ops[i];
            if ((rec.flags & 0x10u) != 0u) continue;
            const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
            if (cls != OpPgoClass::kCompute) continue;
            const uint32_t c = rec.auxLinkRec;
            if (c < numOps && src[c] != RateSrc::kNone && consHop[c] == sweep - 1u)
            {
                rawRate[i] = rawRate[c];
                src[i] = RateSrc::kConsProp;
                consHop[i] = static_cast<uint8_t>(sweep);
                if (numBuckets >= 2) opRateProfIdx[i] = opRateProfIdx[c];
                changed = true;
            }
        }
        if (!changed) break;
    }

    // 1c. Producer-to-consumer propagation for packed scalar slices & RegToMem-folded writes
    for (unsigned sweep = 0; sweep < 24u; ++sweep)
    {
        bool changed = false;
        for (std::size_t i = 0; i < numOps; ++i)
        {
            if (src[i] != RateSrc::kNone) continue;
            const auto &rec = opTable.ops[i];
            if ((rec.flags & 0x10u) != 0u) continue;
            const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
            if (cls == OpPgoClass::kDpicCall) continue;
            if (cls == OpPgoClass::kCompute || cls == OpPgoClass::kWriteSparseConst)
            {
                const uint32_t p = rec.dataProducerRec;
                if (p < numOps && src[p] != RateSrc::kNone)
                {
                    rawRate[i] = rawRate[p];
                    src[i] = RateSrc::kProdProp;
                    if (numBuckets >= 2) opRateProfIdx[i] = opRateProfIdx[p];
                    changed = true;
                }
            }
            else
            {
                const uint32_t e = rec.auxLinkRec;
                const uint32_t p = rec.dataProducerRec;
                if (e < numOps && src[e] != RateSrc::kNone)
                {
                    rawRate[i] = rawRate[e];
                    src[i] = RateSrc::kProdProp;
                    if (numBuckets >= 2) opRateProfIdx[i] = opRateProfIdx[e];
                    changed = true;
                }
                else if (p < numOps && src[p] != RateSrc::kNone)
                {
                    rawRate[i] = rawRate[p];
                    src[i] = RateSrc::kProdProp;
                    if (numBuckets >= 2) opRateProfIdx[i] = opRateProfIdx[p];
                    changed = true;
                }
            }
        }
        if (!changed) break;
    }

    // 2. Calibrate per-ValueEntry empirical transition rates & record observed flip rates per writer op
    CalibrateStats stats{};
    stats.opsTotal = numOps;
    stats.valsTotal = opTable.values.size();

    std::vector<double> writerObsFlip(numOps, -1.0);
    out.valueFlipRateQ.resize(opTable.values.size(), 256u);

    for (std::size_t vi = 0; vi < opTable.values.size(); ++vi)
    {
        const auto &vrec = opTable.values[vi];
        double empTau = -1.0;
        if (const auto it = valSliceRateByHash.find(vrec.valSymHash); it != valSliceRateByHash.end())
        {
            empTau = it->second;
            ++stats.valsCutDirect;
        }
        else
        {
            double minReaderRate = 2.0;
            for (uint16_t k = 0; k < vrec.readerCount; ++k)
            {
                const uint32_t rRec = opTable.valueReaderOpRecs[vrec.readerOffset + k];
                if (rRec < numOps && src[rRec] != RateSrc::kNone)
                    minReaderRate = std::min(minReaderRate, rawRate[rRec]);
            }
            if (minReaderRate <= 1.0)
            {
                empTau = minReaderRate;
                if (vrec.writerOpRec < numOps && src[vrec.writerOpRec] != RateSrc::kNone)
                    empTau = std::min(empTau, rawRate[vrec.writerOpRec]);
                ++stats.valsReaderBounded;
            }
            else if (vrec.writerOpRec < numOps && src[vrec.writerOpRec] != RateSrc::kNone)
            {
                empTau = 0.5 * rawRate[vrec.writerOpRec];
                ++stats.valsWriterBounded;
            }
            else
            {
                ++stats.valsStaticFallback;
            }
        }

        const double staticTau = std::clamp(static_cast<double>(vrec.staticTau), 0.001, 1.0);
        const double blendedTau = (empTau >= 0.0)
            ? ((1.0 - opts.lambda) * empTau + opts.lambda * staticTau)
            : staticTau;
        const int q = std::clamp<int>(static_cast<int>(std::lround(blendedTau * static_cast<double>(kFlipRateScale))),
                                      1,
                                      static_cast<int>(kFlipRateScale));
        out.valueFlipRateQ[vi] = static_cast<uint16_t>(q);

        if (empTau >= 0.0 && vrec.writerOpRec < numOps)
        {
            if (writerObsFlip[vrec.writerOpRec] < 0.0)
                writerObsFlip[vrec.writerOpRec] = empTau;
            else
                writerObsFlip[vrec.writerOpRec] = std::max(writerObsFlip[vrec.writerOpRec], empTau);
        }
    }

    // 3. Re-accumulate calibrated per-op expected work into demandFixedExp0/1 and condItems[ci].expWork
    std::fill(out.demandFixedExp0.begin(), out.demandFixedExp0.end(), 0ULL);
    std::fill(out.demandFixedExp1.begin(), out.demandFixedExp1.end(), 0ULL);
    for (auto &ci : out.condItems) ci.expWork = 0ULL;

    constexpr double kPgoMinRateFloor = 0.001;
    const bool pureStaticTest = (opts.lambda >= 1.0);

    // A packed activation tag identifies one dispatch shared by the emitted
    // statements in a supernode. When moving cones, instruction-level work
    // shrinks through inlining, but the shared dispatch and branch remain.
    // Use exactly the same decomposition in the scalar and bucket ledgers.
    const bool transfer = opts.transfer && opts.bitmaskBoundary && hasEmittedStmts && !pureStaticTest;
    out.pgoLayoutTransfer = transfer;
    if (!opts.activityModelPath.empty() && (!transfer || numBuckets < 2))
        throw std::runtime_error("activity model requires bucketed bitmask PGO with emitted statement costs and layout transfer");
    // Inline expressions share their consumer's dispatch. The number of
    // emitted statements misses work inside a statement. Charge a fraction
    // of the normalized body at the consumer rate, with no dispatch fee.
    const auto inlineUnits = [](const OpTableRecord &op, double rate) {
        return 0.125 * static_cast<double>(op.bodyWork) * rate;
    };
    const auto computeRateUnits = [transfer](double statements, uint8_t groupSize) {
        if (!groupSize) return 1.15 * statements;
        const double body = (groupSize >= 12u && statements > 20.0)
            ? 20.0 + 0.60 * (statements - 20.0) : statements;
        return transfer ? 0.50 * body + 40.0 / groupSize : 0.85 * body + 20.0 / groupSize;
    };

    // Physically grounded PGO execution cost for commit-batch write ops (zero symbol/module hardcoding):
    // - Non-sparse kMemoryWritePort (`isMem`) emits an ungrouped every-cycle enable load+branch inside
    //   hot_event_posedge_ commit batches (paying static guard/I-cache check + Bernoulli 4*p*(1-p)
    //   branch-misprediction/BTB cost + random-row masked multi-word SRAM bank write when taken).
    // - Non-sparse kRegisterWritePort/kLatchWritePort (`!isMem`) shares enable/same-reader commit groups,
    //   paying a lightweight per-cycle check scaled by 1/enGroup or const-enable compare plus width-scaled fire cost.
    // - Sparse-dirty-eligible writes (`kWriteSparse*`) pay only 1/64 bitmask check when idle.
    auto computeWriteOpPgoUnits = [&](const OpTableRecord &rec,
                                      OpPgoClass cls,
                                      bool hasDirectRate,
                                      bool hasAnyRate,
                                      bool isConstEn,
                                      double empRate,
                                      double empDataTau) noexcept -> double {
        constexpr double kMemGuardOps = 2.00;
        constexpr double kMemMispredOps = 7.50;
        constexpr double kMemFireOps = 8.50;
        const double effWriteLambda = (!pureStaticTest && prof.numWorkloads >= 2u) ? (0.35 * opts.lambda) : opts.lambda;

        const bool isMem = (rec.flags & 0x08u) != 0u;
        if (!isMem)
        {
            if (isConstEn || cls == OpPgoClass::kWriteConstEn)
            {
                const double pData = std::clamp(
                    (1.0 - effWriteLambda) * empDataTau + effWriteLambda * static_cast<double>(rec.staticDataTau),
                    kPgoMinRateFloor,
                    1.0);
                // A permanently enabled write still loads and compares the
                // old value even if the data is unchanged.
                return transfer && cls == OpPgoClass::kWriteConstEn
                    ? 0.25 + 3.0 * pData : 0.60 * pData;
            }
            const double enGroup = static_cast<double>(std::max<uint16_t>(1u, rec.enGroup));
            // Non-sparse kWriteGuarded registers pay a light predicted-not-taken enable guard check
            // plus Bernoulli 4*p*(1-p) branch-misprediction cost amortized over same-enable commit
            // batching (enGroup). Sparse-dirty-eligible writes skip idle rows via 1/64 dirty-word bitmasks.
            const double guardCheck = (cls == OpPgoClass::kWriteGuarded) ? (0.25 / enGroup) : 0.0;
            if (hasDirectRate)
            {
                const double p = std::clamp(
                    (1.0 - effWriteLambda) * empRate + effWriteLambda * static_cast<double>(rec.staticPrior),
                    0.0,
                    1.0);
                const double guardMispred = (cls == OpPgoClass::kWriteGuarded)
                    ? ((2.20 / enGroup) * 4.0 * p * (1.0 - p))
                    : 0.0;
                return guardCheck + guardMispred + (transfer ? 1.50 : 0.60) * p;
            }
            const double p = hasAnyRate
                ? std::clamp((1.0 - effWriteLambda) * empRate + effWriteLambda * static_cast<double>(rec.staticPrior), 0.0, 1.0)
                : std::clamp(static_cast<double>(rec.staticPrior), kPgoMinRateFloor, 1.0);
            const double guardMispred = (cls == OpPgoClass::kWriteGuarded)
                ? ((2.20 / enGroup) * 4.0 * p * (1.0 - p))
                : 0.0;
            return guardCheck + guardMispred + (transfer ? 0.50 : 0.20) * p;
        }

        const double wWords = static_cast<double>(std::max<uint32_t>(1u, rec.bodyWork));
        const double enGroup = static_cast<double>(std::max<uint16_t>(1u, rec.enGroup));
        const double wScaleMem = 1.0 + 0.50 * wWords;
        if (isConstEn || cls == OpPgoClass::kWriteConstEn)
        {
            return kMemFireOps * wScaleMem;
        }
        const double p = hasAnyRate
            ? std::clamp((1.0 - effWriteLambda) * empRate + effWriteLambda * static_cast<double>(rec.staticPrior), 0.0, 1.0)
            : std::clamp(static_cast<double>(rec.staticPrior), kPgoMinRateFloor, 1.0);
        const double bern = 4.0 * p * (1.0 - p);
        return (kMemGuardOps / enGroup) + (kMemMispredOps / enGroup) * bern + p * kMemFireOps * wScaleMem;
    };

    for (std::size_t i = 0; i < numOps; ++i)
    {
        const auto &rec = opTable.ops[i];
        const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
        if (cls == OpPgoClass::kDpicCall)
        {
            ++stats.opsDpicTotal;
            continue;
        }
        const bool isColdDecoupled = (rec.flags & 0x10u) != 0u;

        if (isColdDecoupled) ++stats.opsColdDecoupled;
        else if (cls == OpPgoClass::kCompute)
        {
            if (src[i] == RateSrc::kDirect) ++stats.opsComputeDirect;
            else if (src[i] == RateSrc::kConsProp) ++stats.opsComputeConsProp;
            else if (src[i] == RateSrc::kProdProp) ++stats.opsComputeProdProp;
            else ++stats.opsStaticFallback;
        }
        else
        {
            if (src[i] == RateSrc::kDirect || src[i] == RateSrc::kConstEn) ++stats.opsWriteDirect;
            else if (src[i] != RateSrc::kNone) ++stats.opsWriteProp;
            else ++stats.opsStaticFallback;
        }

        if (pureStaticTest)
        {
            const uint64_t newExpWork = rec.staticExpWork;
            if (rec.condItemIdx < 0)
            {
                if (rec.fixedMask & 1u) out.demandFixedExp0[rec.demandId] += newExpWork;
                if (rec.fixedMask & 2u) out.demandFixedExp1[rec.demandId] += newExpWork;
            }
            else
            {
                out.condItems[static_cast<std::size_t>(rec.condItemIdx)].expWork += newExpWork;
            }
            continue;
        }

        // Emitted-statement PGO cost model:
        // When Stage-1 per-op emitted C++ statement sizes (emittedStmtQ4) are present, price every
        // directly-emitted op by its exact generated C++ statement weight (automatically capturing
        // wide priority-mux chains, PLA LUT collapse, and expression-inlined cones without double-counting).
        // Otherwise fall back to the flat 4.0-unit + consHop model for legacy V1 profiles.
        const double effComputeLambda = (!pureStaticTest && prof.numWorkloads >= 2u) ? (0.35 * opts.lambda) : opts.lambda;
        double units = 0.0;
        if (!isColdDecoupled)
        {
            if (cls == OpPgoClass::kCompute)
            {
                if (src[i] == RateSrc::kDirect)
                {
                    const double p = std::clamp(
                        (1.0 - effComputeLambda) * rawRate[i] + effComputeLambda * static_cast<double>(rec.staticPrior),
                        kPgoMinRateFloor,
                        4.0);
                    if (hasEmittedStmts)
                    {
                        units = computeRateUnits(emitted[i].stmtQ4 / 16.0, emitted[i].snCode) * p + 0.02;
                    }
                    else
                    {
                        // 4.0 per fired statement + 0.16 static emitted-statement .text / dispatch floor
                        units = 4.0 * p + 0.16;
                    }
                }
                else if (src[i] == RateSrc::kConsProp)
                {
                    if (transfer) units = inlineUnits(rec, rawRate[i]);
                    else if (!hasEmittedStmts)
                    {
                        const double p = std::clamp(
                            (1.0 - effComputeLambda) * rawRate[i] + effComputeLambda * static_cast<double>(rec.staticPrior),
                            kPgoMinRateFloor,
                            4.0);
                        // Shallow expression-inlined register ALU vs deeper / PLA-LUT-folded chains
                        const double w = (consHop[i] <= 3u) ? 1.0 : 0.60;
                        units = w * p;
                    }
                }
                else if (src[i] == RateSrc::kProdProp)
                {
                    if (!hasEmittedStmts)
                    {
                        const double p = std::clamp(
                            (1.0 - effComputeLambda) * rawRate[i] + effComputeLambda * static_cast<double>(rec.staticPrior),
                            kPgoMinRateFloor,
                            4.0);
                        units = 0.20 * p;
                    }
                }
                else
                {
                    const double p = std::clamp(static_cast<double>(rec.staticPrior), kPgoMinRateFloor, 1.0);
                    units = 0.20 * p;
                }
            }
            else
            {
                const double empDataTau =
                    (rec.dataProducerRec < numOps && src[rec.dataProducerRec] != RateSrc::kNone)
                        ? rawRate[rec.dataProducerRec]
                        : static_cast<double>(rec.staticDataTau);
                units = computeWriteOpPgoUnits(
                    rec,
                    cls,
                    src[i] == RateSrc::kDirect,
                    src[i] != RateSrc::kNone,
                    src[i] == RateSrc::kConstEn,
                    rawRate[i],
                    empDataTau);
            }
        }

        const uint64_t newExpWork = (units > 0.0)
            ? std::max<uint64_t>(1ULL, static_cast<uint64_t>(std::llround(64.0 * units)))
            : 0ULL;
        out.demandFixedExp0[rec.demandId] += newExpWork;
    }

    // 4. Empirically calibrate pgoGammaDpic & compute static vs PGO rank correlation against Stage-1 eval_ms
    const auto bundled = computeBundledExposureFast(inModel, stage1Assign, maxBundleBits);

    const auto staticSum = evaluateFull(inModel, stage1Assign, isolatedCount);
    const auto staticObj = defaultObjectiveParamsForModel(inModel);
    const auto staticScores = computePhaseScores(staticSum.parts, bundled.words, isolatedCount, staticObj, staticSum.activeTotalWordUnits);

    const auto pgoSum = evaluateFull(out, stage1Assign, isolatedCount);
    std::vector<uint64_t> dpiDemandExp(out.demandCount(), 0ULL);
    stats.usedCleanPartTiming = prof.hasCleanPartTiming;

    // Precompute per-partition timed DPI milliseconds and Stage-1 phase timing sums
    std::array<double, kMaxParts> partDpiMs{};
    partDpiMs.fill(0.0);
    double totalUniqueDpiMs = 0.0;
    if (!pureStaticTest && !dpiTimeMsByHash.empty() && stats.opsDpicTotal > 0)
    {
        for (const auto &rec : opTable.ops)
        {
            const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
            if (cls != OpPgoClass::kDpicCall) continue;
            const auto it = dpiTimeMsByHash.find(rec.opSymHash);
            if (it == dpiTimeMsByHash.end() || it->second <= 0.0) continue;
            const double ms = it->second;
            totalUniqueDpiMs += ms;
            uint32_t mask = 0u;
            for (uint32_t a : out.demandSpan(rec.demandId))
                mask |= (1u << stage1Assign[a]);
            while (mask)
            {
                const uint32_t p = static_cast<uint32_t>(__builtin_ctz(mask));
                mask &= (mask - 1u);
                partDpiMs[p] += ms;
            }
        }
    }

    double sumEvalMs = 0.0;
    double sumIaMs = 0.0;
    double sumUpMs = 0.0;
    for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
    {
        sumEvalMs += prof.partEvalMs[p];
        sumIaMs += prof.partInputApplyMs[p];
        sumUpMs += prof.partUpdatePushMs[p];
    }

    double sumBanked = 0.0;
    for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
    {
        if (prof.partEvalMs[p] > 0.0)
            sumBanked += static_cast<double>(pgoSum.parts[p].banked);
    }

    const bool fitBanked = !pureStaticTest && opts.autoBankedRowOps && sumBanked > 0.0;
    ObjectiveParams zeroDpiCompParams = defaultObjectiveParamsForModel(out);
    zeroDpiCompParams.gammaDpic = 0.0;
    if (fitBanked)
    {
        zeroDpiCompParams.bankedRowOps = 0.0;
    }
    if (opts.autoCommScale)
    {
        zeroDpiCompParams.pgoRecvCommScale = 0.0;
        zeroDpiCompParams.pgoSendCommScale = 0.0;
    }
    const auto zeroDpiCompScores = computePhaseScores(
        pgoSum.parts, bundled.words, isolatedCount, zeroDpiCompParams, pgoSum.activeTotalWordUnits);

    // 4a. Joint bounded non-negative ridge regression of Stage-1 total non-DPI time
    //     (rtl_eval_ms + input_apply_ms + update_push_ms) onto [rtlComp, rawRecvComm, rawSendComm, bankedRows].
    //     Captures explicit input_apply/update_push cost, indirect eval-side L2/L3 cache-line coherency,
    //     and true empirical accumulate-bank per-row cost (dense or sparse), while yielding pure-compute
    //     kappaPureScaleFactor for direct DPI calibration.
    constexpr double kFlipScale = static_cast<double>(kFlipRateScale);
    std::vector<double> baseX0, baseYRtl;
    double sumX0 = 0.0, sumX1 = 0.0, sumX2 = 0.0, sumX3 = 0.0, sumYRtl = 0.0;
    uint32_t validOrdParts = 0;
    for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
    {
        if (prof.partEvalMs[p] <= 0.0) continue;
        const auto &pm = pgoSum.parts[p];
        const double x0 = zeroDpiCompScores.load0[p] + zeroDpiCompScores.load1[p];
        const double actRecv = static_cast<double>(pm.activeRecvWordUnits) / kFlipScale;
        const double actSent = static_cast<double>(pm.activeSentWordUnits) / kFlipScale;
        const double x1 = 10.0 * actRecv + pgoStaticRecvBasis(pm.bundledRecvWords,
                                                              pm.unbundledRecvWords,
                                                              opts.bitmaskBoundary,
                                                              transfer);
        const double x2 = 4.0 * actSent + 0.20 * static_cast<double>(pm.uniqueSentWords);
        const double x3 = static_cast<double>(pm.banked);
        const double yRtl = std::max(0.0, prof.partEvalMs[p] - partDpiMs[p]);
        baseX0.push_back(x0 + (fitBanked ? opts.bankedRowOps * x3 : 0.0));
        baseYRtl.push_back(yRtl);
        sumX0 += x0;
        sumX1 += x1;
        sumX2 += x2;
        sumX3 += x3;
        sumYRtl += yRtl;
        ++validOrdParts;
    }
    const double rBase = (baseX0.size() >= 3) ? pearsonCorr(baseX0, baseYRtl) : 1.0;
    stats.baseRtlPearsonR = rBase;
    double kappaPureScaleFactor = 1.0;

    if (!pureStaticTest && opts.autoCommScale && sumEvalMs > 1e-6 && (sumIaMs > 1e-6 || sumUpMs > 1e-6) &&
        sumX0 > 1.0 && sumYRtl > 1e-3)
    {
        const double prRecv = (sumIaMs > 1e-6 && sumX1 > 1.0)
            ? std::clamp((sumIaMs / sumEvalMs) * (sumX0 / sumX1), 0.10, 1.00)
            : 1.0;
        const double prSend = (sumUpMs > 1e-6 && sumX2 > 1.0)
            ? std::clamp((sumUpMs / sumEvalMs) * (sumX0 / sumX2), 0.10, 1.50)
            : 1.0;
        const double prBanked = opts.autoBankedRowOps
            ? 0.68
            : std::clamp(opts.bankedRowOps, 0.05, 6.00);

        bool solvedRidge = false;
        if (validOrdParts >= 8)
        {
            const double kappa0 = sumX0 / sumYRtl;
            // Empirical Bayes MAP regression on mean-centered (x0, x1, x2, x3, yU):
            //   beta_j ~ N(mu_j, tau_j^2), observation noise ~ N(0, sigma2) -> lambda_j = sigma2 / tau_j^2.
            // Unlike feature-variance-scaled penalties (alpha * ss_j), exact Bayesian lambda_j = sigma2 / tau_j^2
            // automatically applies stronger shrinkage to low-SNR / small-variance predictors (send, banked) under
            // real hardware CPI noise while recovering exact OLS on noise-free systems (sigma2 -> 0).
            struct RidgeRow { double x0, x1, x2, x3, yU, yRtl; };
            std::vector<RidgeRow> rRows;
            rRows.reserve(validOrdParts);
            double mx0 = 0.0, mx1 = 0.0, mx2 = 0.0, mx3 = 0.0, myU = 0.0;
            std::vector<double> vecX3, vecYRtl;
            vecX3.reserve(validOrdParts);
            vecYRtl.reserve(validOrdParts);
            for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
            {
                if (prof.partEvalMs[p] <= 0.0) continue;
                const auto &pm = pgoSum.parts[p];
                const double x0 = zeroDpiCompScores.load0[p] + zeroDpiCompScores.load1[p];
                const double actRecv = static_cast<double>(pm.activeRecvWordUnits) / kFlipScale;
                const double actSent = static_cast<double>(pm.activeSentWordUnits) / kFlipScale;
                const double x1 = 10.0 * actRecv + pgoStaticRecvBasis(pm.bundledRecvWords,
                                                                      pm.unbundledRecvWords,
                                                                      opts.bitmaskBoundary,
                                                                      transfer);
                const double x2 = 4.0 * actSent + 0.20 * static_cast<double>(pm.uniqueSentWords);
                const double x3 = static_cast<double>(pm.banked);
                const double yRtl = std::max(0.0, prof.partEvalMs[p] - partDpiMs[p]);
                const double yU = (yRtl + prof.partInputApplyMs[p] + prof.partUpdatePushMs[p]) * kappa0;
                rRows.push_back({x0, x1, x2, x3, yU, yRtl});
                vecX3.push_back(x3);
                vecYRtl.push_back(yRtl);
                mx0 += x0; mx1 += x1; mx2 += x2; mx3 += x3; myU += yU;
            }
            const double invN = 1.0 / static_cast<double>(rRows.size());
            mx0 *= invN; mx1 *= invN; mx2 *= invN; mx3 *= invN; myU *= invN;
            double ss0 = 0.0, ss1 = 0.0, ss2 = 0.0, ss3 = 0.0;
            for (const auto &rr : rRows)
            {
                const double d0 = rr.x0 - mx0;
                const double d1 = rr.x1 - mx1;
                const double d2 = rr.x2 - mx2;
                const double d3 = rr.x3 - mx3;
                ss0 += d0 * d0;
                ss1 += d1 * d1;
                ss2 += d2 * d2;
                ss3 += d3 * d3;
            }
            constexpr double kTau0 = 0.15;
            // Exact 1-step shared-mode-normalized correlated Gaussian prior on indirect eval-side comm costs:
            //   u1 = (beta_1 - prRecv) / kTau1,  u2 = (beta_2 - prSend) / kTau2
            //   Penalty: 0.5 * (u1^2 + u2^2) + 0.5 * (rho / (1 - rho)) * (u1 - u2)^2
            //          = 0.5 * u^T * [ (1 / (1 - rho)) * [[1, -rho], [-rho, 1]] ] * u
            // Standardized precision eigenvalues:
            //   - Shared (+, +) mode: lambda = 1.0 (exact same shrinkage as independent ridge; never weakens by
            //     1 + rho when both recv & send drift high simultaneously under Stage-1 noise).
            //   - Difference (+, -) mode: lambda = (1 + rho) / (1 - rho), yielding conditional expectation
            //     E[u2 | u1] = rho * u1 (forward slope rho*(t2/t1) = 0.86, backward slope rho*(t1/t2) = 0.42).
            //   - Strictly convex 1-step MAP with zero data-peeking; recovers exact OLS as sigma2 -> 0, and
            //     shrinks cleanly to (prRecv, prSend) when indirect eval-side coherency cost is zero.
            constexpr double kTau1 = 0.35;
            constexpr double kTau2 = 0.50;
            constexpr double kCommPriorCorr = 0.60;
            constexpr double kTau3 = 0.40;
            auto addHierarchicalCommPrior = [&](auto &mat, auto &rhsVec, double sigma2, double ss1v, double ss2v) {
                if (sigma2 > 0.0)
                {
                    const double invOneMinusRho = 1.0 / (1.0 - kCommPriorCorr);
                    const double p11 = sigma2 * invOneMinusRho / (kTau1 * kTau1);
                    const double p22 = sigma2 * invOneMinusRho / (kTau2 * kTau2);
                    const double p12 = -sigma2 * kCommPriorCorr * invOneMinusRho / (kTau1 * kTau2);
                    mat[1][1] += p11;
                    mat[2][2] += p22;
                    mat[1][2] += p12;
                    mat[2][1] += p12;
                    rhsVec[1] += p11 * prRecv + p12 * prSend;
                    rhsVec[2] += p12 * prRecv + p22 * prSend;
                }
                else
                {
                    const double l1 = 1e-9 * std::max(1.0, ss1v);
                    const double l2 = 1e-9 * std::max(1.0, ss2v);
                    mat[1][1] += l1;
                    rhsVec[1] += l1 * prRecv;
                    mat[2][2] += l2;
                    rhsVec[2] += l2 * prSend;
                }
            };

            if (fitBanked && rRows.size() >= 10 && ss0 > 1.0 && ss1 > 1.0 && ss2 > 1.0 && ss3 > 1.0)
            {
                std::array<std::array<double, 4>, 4> A4Base{};
                std::array<double, 4> rhs4Base{};
                for (const auto &rr : rRows)
                {
                    const double dx[4] = {rr.x0 - mx0, rr.x1 - mx1, rr.x2 - mx2, rr.x3 - mx3};
                    const double dy = rr.yU - myU;
                    for (std::size_t r = 0; r < 4; ++r)
                    {
                        rhs4Base[r] += dx[r] * dy;
                        for (std::size_t c = 0; c < 4; ++c) A4Base[r][c] += dx[r] * dx[c];
                    }
                }
                const std::array<double, 4> ssVec{ss0, ss1, ss2, ss3};
                // Estimate residual variance sigma2 via weakly stabilized OLS 4x4
                auto A4Ols = A4Base;
                for (std::size_t k = 0; k < 4; ++k) A4Ols[k][k] += 1e-6 * std::max(1.0, ssVec[k]);
                double sigma2 = 0.0;
                std::array<double, 4> bOls{};
                if (solveLinearSystem<4>(A4Ols, rhs4Base, bOls))
                {
                    double rss = 0.0;
                    for (const auto &rr : rRows)
                    {
                        const double dx[4] = {rr.x0 - mx0, rr.x1 - mx1, rr.x2 - mx2, rr.x3 - mx3};
                        const double pred = bOls[0] * dx[0] + bOls[1] * dx[1] + bOls[2] * dx[2] + bOls[3] * dx[3];
                        const double err = (rr.yU - myU) - pred;
                        rss += err * err;
                    }
                    const double dof = std::max(1.0, static_cast<double>(rRows.size()) - 5.0);
                    sigma2 = rss / dof;
                }

                // Single-step Hierarchical Bayes MAP (zero data-peeking):
                // diagonal prior on beta_0, beta_3 + exact 2x2 correlated coherency prior on (beta_1, beta_2).
                auto A4 = A4Base;
                auto rhs4 = rhs4Base;
                const double lam0 = (sigma2 > 0.0) ? (sigma2 / (kTau0 * kTau0)) : (1e-9 * std::max(1.0, ssVec[0]));
                const double lam3 = (sigma2 > 0.0) ? (sigma2 / (kTau3 * kTau3)) : (1e-9 * std::max(1.0, ssVec[3]));
                A4[0][0] += lam0;
                rhs4[0] += lam0 * 1.0;
                A4[3][3] += lam3;
                rhs4[3] += lam3 * prBanked;
                addHierarchicalCommPrior(A4, rhs4, sigma2, ssVec[1], ssVec[2]);

                std::array<double, 4> beta4{};
                if (solveLinearSystem<4>(A4, rhs4, beta4) && beta4[0] > 0.30)
                {
                    const double b0Clamped = std::clamp(beta4[0], 0.55, 1.25);
                    kappaPureScaleFactor = 1.0 / b0Clamped;
                    out.pgoRecvCommScale = std::clamp(beta4[1] / beta4[0], std::max(0.15, prRecv), 1.00);
                    out.pgoSendCommScale = std::clamp(beta4[2] / beta4[0], std::max(0.20, prSend), 2.25);
                    double effBnk = beta4[3] / beta4[0];
                    // Suppressor-variable guard on upward bankedRowOps inflation under real noise:
                    // Stage-1 static balance makes banked negatively correlated with x0; when banked has
                    // near-zero marginal correlation with yRtl under non-trivial noise, damp spurious upward
                    // inflation back toward prBanked while leaving genuine dense banks (high r3y) and
                    // downward sparse shrinkage (effBnk <= prBanked) untouched.
                    const double noiseFloor = 1e-6 * (myU * myU / std::max(1.0, static_cast<double>(rRows.size())));
                    if (effBnk > prBanked && sigma2 > noiseFloor)
                    {
                        const double r3y = pearsonCorr(vecX3, vecYRtl);
                        const double posEv = std::clamp((r3y - 0.05) / 0.25, 0.0, 1.0);
                        effBnk = prBanked + posEv * (effBnk - prBanked);
                    }
                    out.pgoBankedRowOps = std::clamp(effBnk, 0.05, 6.00);
                    stats.usedCalibratedCommScale = true;
                    stats.usedRidgeCommRegression = true;
                    stats.usedCalibratedBankedOps = true;
                    solvedRidge = true;
                }
            }
            if (!solvedRidge && rRows.size() >= 8 && ss0 > 1.0 && ss1 > 1.0 && ss2 > 1.0)
            {
                std::array<std::array<double, 3>, 3> ABase{};
                std::array<double, 3> rhsBase{};
                const double bnkPrior = fitBanked ? opts.bankedRowOps : 0.0;
                const double mx0b = mx0 + bnkPrior * mx3;
                double ss0b = 0.0;
                for (const auto &rr : rRows)
                {
                    const double dx[3] = {(rr.x0 + bnkPrior * rr.x3) - mx0b, rr.x1 - mx1, rr.x2 - mx2};
                    const double dy = rr.yU - myU;
                    ss0b += dx[0] * dx[0];
                    for (int r = 0; r < 3; ++r)
                    {
                        rhsBase[r] += dx[r] * dy;
                        for (int c = 0; c < 3; ++c) ABase[r][c] += dx[r] * dx[c];
                    }
                }
                const std::array<double, 3> ssVec3{ss0b, ss1, ss2};
                auto AOls = ABase;
                for (std::size_t k = 0; k < 3; ++k) AOls[k][k] += 1e-6 * std::max(1.0, ssVec3[k]);
                double sigma2 = 0.0;
                std::array<double, 3> bOls{};
                if (solve3x3(AOls, rhsBase, bOls))
                {
                    double rss = 0.0;
                    for (const auto &rr : rRows)
                    {
                        const double dx[3] = {(rr.x0 + bnkPrior * rr.x3) - mx0b, rr.x1 - mx1, rr.x2 - mx2};
                        const double pred = bOls[0] * dx[0] + bOls[1] * dx[1] + bOls[2] * dx[2];
                        const double err = (rr.yU - myU) - pred;
                        rss += err * err;
                    }
                    const double dof = std::max(1.0, static_cast<double>(rRows.size()) - 4.0);
                    sigma2 = rss / dof;
                }

                auto A = ABase;
                auto rhs = rhsBase;
                const double lam0 = (sigma2 > 0.0) ? (sigma2 / (kTau0 * kTau0)) : (1e-9 * std::max(1.0, ssVec3[0]));
                A[0][0] += lam0;
                rhs[0] += lam0 * 1.0;
                addHierarchicalCommPrior(A, rhs, sigma2, ssVec3[1], ssVec3[2]);

                std::array<double, 3> beta{};
                if (solve3x3(A, rhs, beta) && beta[0] > 0.30)
                {
                    const double b0Clamped = std::clamp(beta[0], 0.55, 1.25);
                    kappaPureScaleFactor = 1.0 / b0Clamped;
                    out.pgoRecvCommScale = std::clamp(beta[1] / beta[0], std::max(0.15, prRecv), 1.00);
                    out.pgoSendCommScale = std::clamp(beta[2] / beta[0], std::max(0.20, prSend), 2.25);
                    stats.usedCalibratedCommScale = true;
                    stats.usedRidgeCommRegression = true;
                    solvedRidge = true;
                }
            }
        }
        if (!solvedRidge)
        {
            if (sumIaMs > 1e-6 && sumX1 > 1.0)
            {
                out.pgoRecvCommScale = prRecv;
                stats.usedCalibratedCommScale = true;
            }
            if (sumUpMs > 1e-6 && sumX2 > 1.0)
            {
                out.pgoSendCommScale = prSend;
                stats.usedCalibratedCommScale = true;
            }
        }
    }
    else if (fitBanked && validOrdParts >= 10 && sumX0 > 1.0 && sumX3 > 1.0 && sumYRtl > 1e-3)
    {
        const double kappa0 = sumX0 / sumYRtl;
        const double alphaRidgeBanked = (rBase >= 0.72) ? 0.10 : 0.50;
        const double prBanked = opts.autoBankedRowOps
            ? 0.68
            : std::clamp(opts.bankedRowOps, 0.05, 6.00);
        struct Row2 { double x0, x3, yU; };
        std::vector<Row2> rows2;
        rows2.reserve(validOrdParts);
        double mx0 = 0.0, mx3 = 0.0, myU = 0.0;
        for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
        {
            if (prof.partEvalMs[p] <= 0.0) continue;
            const auto &pm = pgoSum.parts[p];
            const double x0 = zeroDpiCompScores.load0[p] + zeroDpiCompScores.load1[p];
            const double x3 = static_cast<double>(pm.banked);
            const double yU = std::max(0.0, prof.partEvalMs[p] - partDpiMs[p]) * kappa0;
            rows2.push_back({x0, x3, yU});
            mx0 += x0; mx3 += x3; myU += yU;
        }
        const double invN = 1.0 / static_cast<double>(rows2.size());
        mx0 *= invN; mx3 *= invN; myU *= invN;
        std::array<std::array<double, 2>, 2> A2{};
        std::array<double, 2> rhs2{};
        double ss3 = 0.0;
        for (const auto &rr : rows2)
        {
            const double dx0 = rr.x0 - mx0;
            const double dx3 = rr.x3 - mx3;
            const double dy = rr.yU - myU;
            A2[0][0] += dx0 * dx0;
            A2[0][1] += dx0 * dx3;
            A2[1][0] += dx3 * dx0;
            A2[1][1] += dx3 * dx3;
            rhs2[0] += dx0 * dy;
            rhs2[1] += dx3 * dy;
            ss3 += dx3 * dx3;
        }
        if (ss3 > 1.0)
        {
            A2[1][1] += alphaRidgeBanked * ss3;
            rhs2[1] += alphaRidgeBanked * ss3 * prBanked;
            std::array<double, 2> beta2{};
            if (solveLinearSystem<2>(A2, rhs2, beta2) && beta2[0] > 0.30)
            {
                out.pgoBankedRowOps = std::clamp(beta2[1] / beta2[0], 0.05, 6.00);
                stats.usedCalibratedBankedOps = true;
            }
        }
    }
    stats.fittedRecvCommScale = out.pgoRecvCommScale;
    stats.fittedSendCommScale = out.pgoSendCommScale;

    // 4b. Direct per-site DPI calibration (using pure-compute kappaPure) or fallback bit-width gammaDpic
    double fittedKappaClean = 0.0;
    double fittedInvOneMinusAlpha = 1.0;
    if (opts.autoGammaDpic)
    {
        bool appliedDirectDpi = false;
        if (!pureStaticTest && totalUniqueDpiMs > 0.0 && sumYRtl > 1e-3 && sumX0 > 1.0)
        {
            const double probeBias = prof.hasCleanPartTiming ? 1.0 : 1.25;
            const double kappaClean = probeBias * (sumX0 / sumYRtl) * kappaPureScaleFactor;
            const double invOneMinusAlpha = 1.0 / std::max(0.5, 1.0 - zeroDpiCompParams.alphaRaw);
            fittedKappaClean = kappaClean;
            fittedInvOneMinusAlpha = invOneMinusAlpha;
            for (const auto &rec : opTable.ops)
            {
                const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
                if (cls != OpPgoClass::kDpicCall) continue;
                const auto it = dpiTimeMsByHash.find(rec.opSymHash);
                if (it == dpiTimeMsByHash.end() || it->second <= 0.0) continue;
                const double wDpi = kappaClean * it->second;
                const uint64_t addExp = std::max<uint64_t>(
                    1ULL, static_cast<uint64_t>(std::llround(64.0 * wDpi * invOneMinusAlpha)));
                out.demandFixedExp0[rec.demandId] += addExp;
                dpiDemandExp[rec.demandId] += addExp;
                ++stats.opsDpicTimed;
                stats.dpiTotalWorkAdded += wDpi;
            }
            out.pgoGammaDpic = 0.0;
            stats.usedDirectDpiTiming = true;
            stats.dpiTotalMs = totalUniqueDpiMs;
            stats.dpiKappaUnitsPerMs = kappaClean;
            appliedDirectDpi = true;
        }

        if (!appliedDirectDpi)
        {
            double noDpiWorkSum = 0.0, noDpiMsSum = 0.0;
            double dpiExcessWorkSum = 0.0, dpiBitsSum = 0.0;
            for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
            {
                const uint64_t dBits = pgoSum.parts[p].dpicOperandBits + pgoSum.parts[p].dpicResultBits;
                const double ms = prof.partEvalMs[p];
                if (dBits <= 64ULL && ms > 0.0)
                {
                    noDpiWorkSum += (zeroDpiCompScores.load0[p] + zeroDpiCompScores.load1[p]);
                    noDpiMsSum += ms;
                }
            }
            if (noDpiMsSum > 1e-3 && noDpiWorkSum > 1.0)
            {
                const double kappa = noDpiWorkSum / noDpiMsSum;
                for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
                {
                    const uint64_t dBits = pgoSum.parts[p].dpicOperandBits + pgoSum.parts[p].dpicResultBits;
                    if (dBits > 64ULL && prof.partEvalMs[p] > 0.0)
                    {
                        const double baseLoad = zeroDpiCompScores.load0[p] + zeroDpiCompScores.load1[p];
                        dpiExcessWorkSum += std::max(0.0, kappa * prof.partEvalMs[p] - baseLoad);
                        dpiBitsSum += static_cast<double>(dBits);
                    }
                }
                if (dpiBitsSum > 0.0)
                {
                    const double hatGamma = dpiExcessWorkSum / dpiBitsSum;
                    out.pgoGammaDpic = std::clamp(0.85 * hatGamma + 0.15 * 1.4, 0.05, 6.5);
                }
            }
        }
    }
    stats.fittedGammaDpic = out.pgoGammaDpic;

    // 4c. Bounded Stage-1 empirical hardware-efficiency transfer (captures residual non-comm
    //     CPI differences across RTL cones after comm regression, with noisy-host damping).
    const double noiseTrust = (validOrdParts >= 8) ? std::clamp((rBase - 0.60) / 0.20, 0.0, 1.0) : 1.0;
    const double effGammaEmp = std::clamp(opts.gammaEmp, 0.0, 1.0) * noiseTrust;
    std::vector<double> demRhoVec(out.demandCount(), 1.0);
    if (!pureStaticTest && effGammaEmp > 1e-6 && sumEvalMs > 1e-6)
    {
        const auto pgoSumWithDpi = stats.usedDirectDpiTiming
            ? evaluateFull(out, stage1Assign, isolatedCount)
            : pgoSum;
        const auto baseObj = defaultObjectiveParamsForModel(out);
        const auto baseScores = computePhaseScores(
            pgoSumWithDpi.parts, bundled.words, isolatedCount, baseObj, pgoSumWithDpi.activeTotalWordUnits);
        const double ordN = static_cast<double>(std::max<uint32_t>(1u, kMaxParts - isolatedCount));
        double sumBasePred = 0.0;
        double sumTargetMs = 0.0;
        for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
        {
            sumBasePred += (baseScores.load0[p] + baseScores.load1[p]);
            sumTargetMs += prof.partEvalMs[p] +
                (stats.usedCalibratedCommScale ? (prof.partInputApplyMs[p] + prof.partUpdatePushMs[p]) : 0.0);
        }
        const double meanMs = sumTargetMs / ordN;
        const double meanPred = sumBasePred / ordN;
        if (meanMs > 1e-6 && meanPred > 1.0)
        {
            std::array<double, kMaxParts> partRho{};
            partRho.fill(1.0);
            for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
            {
                const double pr = baseScores.load0[p] + baseScores.load1[p];
                const double tMs = prof.partEvalMs[p] +
                    (stats.usedCalibratedCommScale ? (prof.partInputApplyMs[p] + prof.partUpdatePushMs[p]) : 0.0);
                if (pr > 1.0 && tMs > 0.0)
                {
                    const double rawRho = (tMs / meanMs) / (pr / meanPred);
                    const double lo = std::clamp(opts.rhoMin, 0.50, 1.0);
                    const double hi = std::max(lo, std::clamp(opts.rhoMax, 1.0, 2.0));
                    partRho[p] = std::clamp((1.0 - effGammaEmp) * 1.0 + effGammaEmp * rawRho, lo, hi);
                }
            }
            for (uint32_t d = 0; d < out.demandCount(); ++d)
            {
                const auto atoms = out.demandSpan(d);
                if (atoms.empty()) continue;
                double rhoSum = 0.0;
                for (uint32_t a : atoms) rhoSum += partRho[stage1Assign[a]];
                const double demRho = rhoSum / static_cast<double>(atoms.size());
                demRhoVec[d] = demRho;
                const uint64_t totalExp = out.demandFixedExp0[d];
                const uint64_t dpiExp = dpiDemandExp[d];
                const uint64_t rtlExp = (totalExp > dpiExp) ? (totalExp - dpiExp) : 0ULL;
                if (rtlExp == 0ULL) continue;
                const uint64_t scaledRtlExp = std::max<uint64_t>(
                    1ULL, static_cast<uint64_t>(std::llround(static_cast<double>(rtlExp) * demRho)));
                out.demandFixedExp0[d] = dpiExp + scaledRtlExp;
            }
        }
    }

    // Keep the Stage-1 regression for calibration above. When transferring to
    // a new bitmask layout, retain one unit per banked update and the nominal
    // sender cost. Sparse receiver pulls skip most of the old word scan.
    if (transfer)
    {
        if (opts.autoBankedRowOps) out.pgoBankedRowOps = std::max(1.0, out.pgoBankedRowOps);
        if (opts.autoCommScale)
        {
            out.pgoSendCommScale = std::max(1.0, out.pgoSendCommScale);
            out.pgoRecvCommScale = std::min(0.45, out.pgoRecvCommScale);
        }
    }

    // 4d. Populate POSTCUT4 steady-state multi-bucket / multi-workload vectors and reconcile
    //     scalar demandFixedExp0 & valueFlipRateQ to exact weighted-mean conservation.
    if (!pureStaticTest && numBuckets >= 2)
    {
        const uint32_t B = numBuckets;
        const std::size_t nDem = out.demandCount();
        const std::size_t nVal = opTable.values.size();
        out.pgoWorkloadCount = std::max<uint32_t>(1u, prof.numWorkloads);
        out.pgoBucketCount = B;
        out.pgoBucketWorkload = prof.bucketWorkloadIds;
        out.pgoBucketWeights = prof.bucketWeights;
        double wTotal = 0.0;
        for (double wb : out.pgoBucketWeights) wTotal += std::max(0.0, wb);
        if (wTotal > 0.0)
        {
            for (double &wb : out.pgoBucketWeights) wb = std::max(0.0, wb) / wTotal;
        }
        else
        {
            out.pgoBucketWeights.assign(B, 1.0 / static_cast<double>(B));
        }

        auto rateAt = [&](uint32_t profIdx, uint32_t b) noexcept -> double {
            if (profIdx >= prof.numRateProfiles) return 0.0;
            return static_cast<double>(prof.bucketRateTableQ14[static_cast<std::size_t>(profIdx) * B + b]) /
                   static_cast<double>(kBucketRateQ14Scale);
        };

        // Per-bucket value flip rates
        const double effBucketLambda = (!pureStaticTest && prof.numWorkloads >= 2u) ? (0.35 * opts.lambda) : opts.lambda;
        out.valueBucketFlipQ.assign(nVal * B, 256u);
        for (std::size_t vi = 0; vi < nVal; ++vi)
        {
            const auto &vrec = opTable.values[vi];
            const double staticTau = std::clamp(static_cast<double>(vrec.staticTau), 0.001, 1.0);
            const auto directIt = valSliceProfIdxByHash.find(vrec.valSymHash);
            double meanFlipQ = 0.0;
            for (uint32_t b = 0; b < B; ++b)
            {
                double empTauB = -1.0;
                if (directIt != valSliceProfIdxByHash.end())
                {
                    empTauB = std::clamp(rateAt(directIt->second, b), 0.0, 1.0);
                }
                else
                {
                    double minReaderRate = 2.0;
                    for (uint16_t k = 0; k < vrec.readerCount; ++k)
                    {
                        const uint32_t rRec = opTable.valueReaderOpRecs[vrec.readerOffset + k];
                        if (rRec < numOps && src[rRec] != RateSrc::kNone)
                        {
                            const double rr = (opRateProfIdx[rRec] != UINT32_MAX)
                                                  ? rateAt(opRateProfIdx[rRec], b)
                                                  : ((src[rRec] == RateSrc::kConstEn) ? 1.0 : rawRate[rRec]);
                            minReaderRate = std::min(minReaderRate, rr);
                        }
                    }
                    if (minReaderRate <= 1.0)
                    {
                        empTauB = minReaderRate;
                        if (vrec.writerOpRec < numOps && src[vrec.writerOpRec] != RateSrc::kNone)
                        {
                            const double wr = (opRateProfIdx[vrec.writerOpRec] != UINT32_MAX)
                                                  ? rateAt(opRateProfIdx[vrec.writerOpRec], b)
                                                  : ((src[vrec.writerOpRec] == RateSrc::kConstEn) ? 1.0 : rawRate[vrec.writerOpRec]);
                            empTauB = std::min(empTauB, wr);
                        }
                    }
                    else if (vrec.writerOpRec < numOps && src[vrec.writerOpRec] != RateSrc::kNone)
                    {
                        const double wr = (opRateProfIdx[vrec.writerOpRec] != UINT32_MAX)
                                              ? rateAt(opRateProfIdx[vrec.writerOpRec], b)
                                              : ((src[vrec.writerOpRec] == RateSrc::kConstEn) ? 1.0 : rawRate[vrec.writerOpRec]);
                        empTauB = 0.5 * wr;
                    }
                }
                const double blendedB = (empTauB >= 0.0)
                                            ? ((1.0 - opts.lambda) * empTauB + opts.lambda * staticTau)
                                            : staticTau;
                const int qB = std::clamp<int>(
                    static_cast<int>(std::lround(blendedB * static_cast<double>(kFlipRateScale))),
                    1,
                    static_cast<int>(kFlipRateScale));
                out.valueBucketFlipQ[vi * B + b] = static_cast<uint16_t>(qB);
                meanFlipQ += out.pgoBucketWeights[b] * static_cast<double>(qB);
            }
            out.valueFlipRateQ[vi] = static_cast<uint16_t>(std::clamp<int>(
                static_cast<int>(std::lround(meanFlipQ)), 1, static_cast<int>(kFlipRateScale)));
        }

        // Per-bucket RTL op work -> demandBucketExp0 (scaled by 64, matching scalar ledger)
        std::vector<uint64_t> demRtlBucketExp(nDem * B, 0ULL);
        for (std::size_t i = 0; i < numOps; ++i)
        {
            const auto &rec = opTable.ops[i];
            if ((rec.flags & 0x10u) != 0u) continue; // cold decoupled
            const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
            if (cls == OpPgoClass::kDpicCall) continue;

            const Emission cost = hasEmittedStmts ? emitted[i] : Emission{};
            const double opRateUnit = computeRateUnits(cost.stmtQ4 / 16.0, cost.snCode);
            uint64_t *dstRow = demRtlBucketExp.data() + static_cast<std::size_t>(rec.demandId) * B;
            for (uint32_t b = 0; b < B; ++b)
            {
                auto opRateB = [&](std::size_t opIdx) noexcept -> double {
                    return (opRateProfIdx[opIdx] != UINT32_MAX)
                               ? rateAt(opRateProfIdx[opIdx], b)
                               : ((src[opIdx] == RateSrc::kConstEn) ? 1.0 : rawRate[opIdx]);
                };
                double units = 0.0;
                if (cls == OpPgoClass::kCompute)
                {
                    if (src[i] == RateSrc::kDirect)
                    {
                        const double rB = opRateB(i);
                        const double p = std::clamp(
                            (1.0 - effBucketLambda) * rB + effBucketLambda * static_cast<double>(rec.staticPrior),
                            kPgoMinRateFloor,
                            4.0);
                        units = hasEmittedStmts ? (opRateUnit * p + 0.02) : (4.0 * p + 0.16);
                    }
                    else if (src[i] == RateSrc::kConsProp)
                    {
                        if (transfer) units = inlineUnits(rec, opRateB(i));
                        else if (!hasEmittedStmts)
                        {
                            const double p = std::clamp(
                                (1.0 - effBucketLambda) * opRateB(i) + effBucketLambda * static_cast<double>(rec.staticPrior),
                                kPgoMinRateFloor,
                                4.0);
                            units = ((consHop[i] <= 3u) ? 1.0 : 0.60) * p;
                        }
                    }
                    else if (src[i] == RateSrc::kProdProp)
                    {
                        if (!hasEmittedStmts)
                        {
                            const double p = std::clamp(
                                (1.0 - effBucketLambda) * opRateB(i) + effBucketLambda * static_cast<double>(rec.staticPrior),
                                kPgoMinRateFloor,
                                4.0);
                            units = 0.20 * p;
                        }
                    }
                    else
                    {
                        const double p = std::clamp(static_cast<double>(rec.staticPrior), kPgoMinRateFloor, 1.0);
                        units = 0.20 * p;
                    }
                }
                else
                {
                    const double empDataTau =
                        (rec.dataProducerRec < numOps && src[rec.dataProducerRec] != RateSrc::kNone)
                            ? opRateB(rec.dataProducerRec)
                            : static_cast<double>(rec.staticDataTau);
                    units = computeWriteOpPgoUnits(
                        rec,
                        cls,
                        src[i] == RateSrc::kDirect,
                        src[i] != RateSrc::kNone,
                        src[i] == RateSrc::kConstEn,
                        opRateB(i),
                        empDataTau);
                }
                if (units > 0.0)
                {
                    dstRow[b] += std::max<uint64_t>(1ULL, static_cast<uint64_t>(std::llround(64.0 * units)));
                }
            }
        }

        // A small timing delta can change a discrete cut and all subsequent
        // moves. Generate and refine candidates from the same activation
        // counts, before applying measured CPI ratios and DPI latency. Keep
        // the timed model below for comparing solutions and assigning CCXs.
        if (!opts.activityModelPath.empty())
        {
            ModelData activity = out;
            activity.pgoGammaDpic = opts.fixedGammaDpic;
            activity.pgoBankedRowOps = 1.0;
            activity.pgoSendCommScale = 1.0;
            activity.pgoRecvCommScale = 0.25; // nominal sparse receiver slope
            activity.demandBucketExp0.resize(demRtlBucketExp.size());
            for (std::size_t d = 0; d < nDem; ++d)
            {
                double mean = 0.0;
                for (uint32_t b = 0; b < B; ++b)
                {
                    const auto idx = d * B + b;
                    const auto units = std::min<uint64_t>(UINT32_MAX, demRtlBucketExp[idx]);
                    activity.demandBucketExp0[idx] = static_cast<uint32_t>(units);
                    mean += out.pgoBucketWeights[b] * static_cast<double>(units);
                }
                activity.demandFixedExp0[d] = static_cast<uint64_t>(std::llround(mean));
            }
            writeBinaryModel(activity, opts.activityModelPath);
        }

        // Per-bucket direct DPI work
        std::vector<uint64_t> demDpiBucketExp(nDem * B, 0ULL);
        if (stats.usedDirectDpiTiming && fittedKappaClean > 0.0 &&
            prof.dpiBucketMs.size() == prof.dpiSamples.size() * B)
        {
            for (const auto &rec : opTable.ops)
            {
                const auto cls = static_cast<OpPgoClass>(rec.flags & 0x07u);
                if (cls != OpPgoClass::kDpicCall) continue;
                const auto dit = dpiSampleIdxByHash.find(rec.opSymHash);
                if (dit == dpiSampleIdxByHash.end()) continue;
                const std::size_t dIdx = dit->second;
                uint64_t *dpiRow = demDpiBucketExp.data() + static_cast<std::size_t>(rec.demandId) * B;
                for (uint32_t b = 0; b < B; ++b)
                {
                    const double msB = prof.dpiBucketMs[dIdx * B + b];
                    if (msB <= 0.0) continue;
                    const double wDpiB = fittedKappaClean * msB;
                    dpiRow[b] += std::max<uint64_t>(
                        1ULL, static_cast<uint64_t>(std::llround(64.0 * wDpiB * fittedInvOneMinusAlpha)));
                }
            }
        }

        out.demandBucketExp0.assign(nDem * B, 0u);
        for (std::size_t d = 0; d < nDem; ++d)
        {
            const double rho = demRhoVec[d];
            double meanExp = 0.0;
            for (uint32_t b = 0; b < B; ++b)
            {
                const uint64_t rawRtl = demRtlBucketExp[d * B + b];
                const uint64_t scaledRtl = (rawRtl > 0ULL)
                    ? std::max<uint64_t>(1ULL, static_cast<uint64_t>(std::llround(static_cast<double>(rawRtl) * rho)))
                    : 0ULL;
                const uint64_t totB = std::min<uint64_t>(UINT32_MAX, scaledRtl + demDpiBucketExp[d * B + b]);
                out.demandBucketExp0[d * B + b] = static_cast<uint32_t>(totB);
                meanExp += out.pgoBucketWeights[b] * static_cast<double>(totB);
            }
            out.demandFixedExp0[d] = static_cast<uint64_t>(std::llround(meanExp));
        }
    }

    const auto finalPgoSum = evaluateFull(out, stage1Assign, isolatedCount);
    const auto pgoObj = defaultObjectiveParamsForModel(out);
    const auto pgoScores = computePhaseScores(finalPgoSum.parts, bundled.words, isolatedCount, pgoObj, finalPgoSum.activeTotalWordUnits);

    std::vector<double> ordEvalMs, ordStaticLoad, ordPgoLoad;
    for (uint32_t p = isolatedCount; p < kMaxParts; ++p)
    {
        const double partTotalMs = prof.partEvalMs[p] +
            (stats.usedCalibratedCommScale ? (prof.partInputApplyMs[p] + prof.partUpdatePushMs[p]) : 0.0);
        ordEvalMs.push_back(partTotalMs);
        ordStaticLoad.push_back(staticScores.load0[p] + staticScores.load1[p]);
        ordPgoLoad.push_back(pgoScores.load0[p] + pgoScores.load1[p]);
    }
    if (sumEvalMs > 1e-6)
    {
        stats.staticPearsonR = pearsonCorr(ordStaticLoad, ordEvalMs);
        stats.staticSpearmanRho = spearmanCorr(ordStaticLoad, ordEvalMs);
        stats.pgoPearsonR = pearsonCorr(ordPgoLoad, ordEvalMs);
        stats.pgoSpearmanRho = spearmanCorr(ordPgoLoad, ordEvalMs);
    }

    if (outStats != nullptr) *outStats = stats;
    return out;
}

void writeCalibrationReport(const std::filesystem::path &reportPath,
                            const ModelData &staticModel,
                            const ModelData &pgoModel,
                            const PgoProfileData &prof,
                            std::span<const uint32_t> stage1Assign,
                            uint32_t isolatedCount,
                            uint32_t maxBundleBits,
                            const CalibrateOptions &opts,
                            const CalibrateStats &stats)
{
    if (!reportPath.parent_path().empty())
        std::filesystem::create_directories(reportPath.parent_path());

    const auto bundled = computeBundledExposureFast(staticModel, stage1Assign, maxBundleBits);

    const auto staticSum = evaluateFull(staticModel, stage1Assign, isolatedCount);
    const auto staticScores = computePhaseScores(
        staticSum.parts, bundled.words, isolatedCount, defaultObjectiveParamsForModel(staticModel), staticSum.activeTotalWordUnits);

    const auto pgoSum = evaluateFull(pgoModel, stage1Assign, isolatedCount);
    const auto pgoScores = computePhaseScores(
        pgoSum.parts, bundled.words, isolatedCount, defaultObjectiveParamsForModel(pgoModel), pgoSum.activeTotalWordUnits);

    std::ofstream os(reportPath, std::ios::trunc);
    if (!os) throw std::runtime_error("cannot write calibration report: " + reportPath.string());
    os << std::fixed << std::setprecision(4);
    os << "{\n";
    os << "  \"warmup_cycles\": " << prof.warmupCycles << ",\n";
    os << "  \"sampled_cycles\": " << prof.sampledCycles << ",\n";
    os << "  \"layout_transfer_requested\": " << (opts.transfer ? "true" : "false") << ",\n";
    os << "  \"layout_transfer_active\": " << (pgoModel.pgoLayoutTransfer ? "true" : "false") << ",\n";
    os << "  \"pgo_workload_count\": " << pgoModel.pgoWorkloadCount << ",\n";
    os << "  \"pgo_bucket_count\": " << pgoModel.pgoBucketCount << ",\n";
    os << "  \"lambda\": " << opts.lambda << ",\n";
    os << "  \"pgo_banked_row_ops\": " << pgoModel.pgoBankedRowOps << ",\n";
    os << "  \"pgo_gamma_dpic\": " << pgoModel.pgoGammaDpic << ",\n";
    os << "  \"pgo_recv_comm_scale\": " << pgoModel.pgoRecvCommScale << ",\n";
    os << "  \"pgo_send_comm_scale\": " << pgoModel.pgoSendCommScale << ",\n";
    os << "  \"pgo_bitmask_boundary\": " << (pgoModel.pgoBitmaskBoundary ? "true" : "false") << ",\n";
    os << "  \"used_calibrated_comm_scale\": " << (stats.usedCalibratedCommScale ? "true" : "false") << ",\n";
    os << "  \"used_ridge_comm_regression\": " << (stats.usedRidgeCommRegression ? "true" : "false") << ",\n";
    os << "  \"used_calibrated_banked_ops\": " << (stats.usedCalibratedBankedOps ? "true" : "false") << ",\n";
    os << "  \"base_rtl_pearson_r\": " << stats.baseRtlPearsonR << ",\n";
    os << "  \"used_direct_dpi_timing\": " << (stats.usedDirectDpiTiming ? "true" : "false") << ",\n";
    os << "  \"used_clean_part_timing\": " << (stats.usedCleanPartTiming ? "true" : "false") << ",\n";
    os << "  \"ops_dpic_total\": " << stats.opsDpicTotal << ",\n";
    os << "  \"ops_dpic_timed\": " << stats.opsDpicTimed << ",\n";
    os << "  \"dpi_total_ms\": " << stats.dpiTotalMs << ",\n";
    os << "  \"dpi_total_work_added\": " << stats.dpiTotalWorkAdded << ",\n";
    os << "  \"dpi_kappa_units_per_ms\": " << stats.dpiKappaUnitsPerMs << ",\n";
    os << "  \"ops_total\": " << stats.opsTotal << ",\n";
    os << "  \"ops_compute_direct\": " << stats.opsComputeDirect << ",\n";
    os << "  \"ops_compute_cons_prop\": " << stats.opsComputeConsProp << ",\n";
    os << "  \"ops_compute_prod_prop\": " << stats.opsComputeProdProp << ",\n";
    os << "  \"ops_write_direct\": " << stats.opsWriteDirect << ",\n";
    os << "  \"ops_write_prop\": " << stats.opsWriteProp << ",\n";
    os << "  \"ops_cold_decoupled\": " << stats.opsColdDecoupled << ",\n";
    os << "  \"ops_static_fallback\": " << stats.opsStaticFallback << ",\n";
    os << "  \"vals_total\": " << stats.valsTotal << ",\n";
    os << "  \"vals_cut_direct\": " << stats.valsCutDirect << ",\n";
    os << "  \"vals_reader_bounded\": " << stats.valsReaderBounded << ",\n";
    os << "  \"vals_writer_bounded\": " << stats.valsWriterBounded << ",\n";
    os << "  \"vals_static_fallback\": " << stats.valsStaticFallback << ",\n";
    os << "  \"static_vs_probe_pearson_r\": " << stats.staticPearsonR << ",\n";
    os << "  \"static_vs_probe_spearman_rho\": " << stats.staticSpearmanRho << ",\n";
    os << "  \"pgo_vs_probe_pearson_r\": " << stats.pgoPearsonR << ",\n";
    os << "  \"pgo_vs_probe_spearman_rho\": " << stats.pgoSpearmanRho << ",\n";
    os << "  \"parts\": [\n";
    for (uint32_t p = 0; p < kMaxParts; ++p)
    {
        const auto &sp = staticSum.parts[p];
        const auto &pp = pgoSum.parts[p];
        os << "    {\"part\": " << p
           << ", \"probe_eval_ms\": " << prof.partEvalMs[p]
           << ", \"probe_input_apply_ms\": " << prof.partInputApplyMs[p]
           << ", \"probe_update_push_ms\": " << prof.partUpdatePushMs[p]
           << ", \"static_combined\": " << (staticScores.load0[p] + staticScores.load1[p])
           << ", \"pgo_combined\": " << (pgoScores.load0[p] + pgoScores.load1[p])
           << ", \"static_exp\": " << (static_cast<double>(sp.exp0 + sp.exp1) / 64.0)
           << ", \"pgo_exp\": " << (static_cast<double>(pp.exp0 + pp.exp1) / 64.0)
           << ", \"static_full\": " << pp.staticFull
           << ", \"dpic_bits\": " << (pp.dpicOperandBits + pp.dpicResultBits)
           << ", \"active_sent_words\": " << (static_cast<double>(pp.activeSentWordUnits) / static_cast<double>(kFlipRateScale))
           << ", \"active_recv_words\": " << (static_cast<double>(pp.activeRecvWordUnits) / static_cast<double>(kFlipRateScale))
           << "}" << (p + 1 < kMaxParts ? "," : "") << "\n";
    }
    os << "  ]\n";
    os << "}\n";
}

class FastHgrWriter
{
    FILE *fp_ = nullptr;
    static constexpr std::size_t kCapacity = 4 * 1024 * 1024;
    std::vector<char> buf_;
    std::size_t used_ = 0;

public:
    struct Pin
    {
        // The leading space is part of each one-based pin label.
        char text[std::numeric_limits<uint32_t>::digits10 + 2]{' '};
        uint8_t length = 0;
        explicit Pin(uint32_t id)
        {
            length = static_cast<uint8_t>(std::to_chars(text + 1, text + sizeof(text), id).ptr - text);
        }
    };
    void putPin(const Pin &pin)
    {
        ensure(sizeof(pin.text));
        std::memcpy(buf_.data() + used_, pin.text, sizeof(pin.text));
        used_ += pin.length;
    }

    explicit FastHgrWriter(const std::filesystem::path &path) : buf_(kCapacity)
    {
        if (!path.parent_path().empty())
            std::filesystem::create_directories(path.parent_path());
        fp_ = std::fopen(path.c_str(), "wb");
        if (!fp_) throw std::runtime_error("failed to open output HGR: " + path.string());
    }
    ~FastHgrWriter()
    {
        if (fp_)
        {
            if (used_ != 0) (void)std::fwrite(buf_.data(), 1, used_, fp_);
            std::fclose(fp_);
        }
    }
    FastHgrWriter(const FastHgrWriter &) = delete;
    FastHgrWriter &operator=(const FastHgrWriter &) = delete;

    void flush()
    {
        if (used_ != 0)
        {
            if (std::fwrite(buf_.data(), 1, used_, fp_) != used_)
                throw std::runtime_error("buffered HGR write failed");
            used_ = 0;
        }
    }
    void ensure(std::size_t n)
    {
        if (used_ + n > kCapacity) flush();
    }
    void putChar(char c)
    {
        ensure(1);
        buf_[used_++] = c;
    }
    void putStr(std::string_view s)
    {
        if (s.size() > kCapacity)
        {
            flush();
            if (std::fwrite(s.data(), 1, s.size(), fp_) != s.size())
                throw std::runtime_error("buffered HGR write failed");
            return;
        }
        ensure(s.size());
        std::memcpy(buf_.data() + used_, s.data(), s.size());
        used_ += s.size();
    }
    void putUint(uint64_t v)
    {
        // Format directly into unused storage. Resizing a vector for each
        // integer would zero-fill the same spare bytes for every pin.
        constexpr std::size_t digits = std::numeric_limits<uint64_t>::digits10 + 1;
        ensure(digits);
        char *begin = buf_.data() + used_;
        used_ += static_cast<std::size_t>(std::to_chars(begin, begin + digits, v).ptr - begin);
    }
    void seekAndWrite(long offset, std::string_view data)
    {
        flush();
        if (std::fseek(fp_, offset, SEEK_SET) != 0)
            throw std::runtime_error("buffered HGR seek failed");
        if (std::fwrite(data.data(), 1, data.size(), fp_) != data.size())
            throw std::runtime_error("buffered HGR overwrite failed");
    }
    void close()
    {
        if (fp_)
        {
            flush();
            const int rc = std::fclose(fp_);
            fp_ = nullptr;
            if (rc != 0) throw std::runtime_error("buffered HGR close failed");
        }
    }
};

std::vector<uint32_t> selectOversizedNodesPgo(const std::vector<std::array<uint64_t, 6>> &weights,
                                              uint32_t partitions,
                                              uint64_t epsNum,
                                              uint64_t epsDen,
                                              const std::vector<uint32_t> &forceIsolated)
{
    if (partitions <= 1 || partitions > weights.size() || epsDen == 0)
        throw std::runtime_error("invalid partition count or imbalance for PGO oversized isolation");

    std::vector<uint8_t> removed(weights.size(), 0u);
    std::vector<uint32_t> isolated;
    std::array<uint64_t, 6> totals{};
    for (const auto &row : weights)
        for (std::size_t d = 0; d < 6; ++d) totals[d] += row[d];

    for (uint32_t node : forceIsolated)
    {
        if (node >= weights.size())
            throw std::runtime_error("forced isolated atom out of range: " + std::to_string(node));
        if (removed[node]) continue;
        if (partitions - isolated.size() <= 1) break;
        isolated.push_back(node);
        removed[node] = 1u;
        for (std::size_t d = 0; d < 6; ++d) totals[d] -= weights[node][d];
    }

    while (partitions - isolated.size() > 1)
    {
        const uint64_t lanes = partitions - isolated.size();
        std::array<unsigned __int128, 6> capNum{};
        for (std::size_t d = 0; d < 6; ++d)
        {
            const unsigned __int128 ceilAvg = (static_cast<unsigned __int128>(totals[d]) + lanes - 1u) / lanes;
            capNum[d] = ceilAvg * static_cast<unsigned __int128>(epsDen + epsNum);
        }

        auto bestAxisRatio = [&](std::size_t node) -> std::pair<unsigned __int128, unsigned __int128> {
            unsigned __int128 bestNum = 0, bestDen = 1;
            for (std::size_t d = 0; d < 6; ++d)
            {
                if (capNum[d] == 0) continue;
                const unsigned __int128 curNum = static_cast<unsigned __int128>(weights[node][d]) * epsDen;
                const unsigned __int128 curDen = capNum[d];
                if (curNum * bestDen > bestNum * curDen)
                {
                    bestNum = curNum;
                    bestDen = curDen;
                }
            }
            return {bestNum, bestDen};
        };

        std::size_t largest = SIZE_MAX;
        unsigned __int128 bestNum = 0, bestDen = 1;
        for (std::size_t node = 0; node < weights.size(); ++node)
        {
            if (removed[node]) continue;
            const auto [curNum, curDen] = bestAxisRatio(node);
            if (largest == SIZE_MAX || curNum * bestDen > bestNum * curDen)
            {
                largest = node;
                bestNum = curNum;
                bestDen = curDen;
            }
        }
        if (largest == SIZE_MAX || bestNum <= bestDen) break;
        isolated.push_back(static_cast<uint32_t>(largest));
        removed[largest] = 1u;
        for (std::size_t d = 0; d < 6; ++d) totals[d] -= weights[largest][d];
    }
    return isolated;
}

std::vector<uint32_t> readIsolatedFromJson(const std::filesystem::path &path)
{
    std::ifstream is(path);
    if (!is) throw std::runtime_error("cannot open isolation JSON: " + path.string());
    std::string content((std::istreambuf_iterator<char>(is)), std::istreambuf_iterator<char>());
    const auto keyPos = content.find("\"isolated\"");
    if (keyPos == std::string::npos)
        throw std::runtime_error("missing \"isolated\" key in " + path.string());
    const auto lb = content.find('[', keyPos);
    const auto rb = content.find(']', lb);
    if (lb == std::string::npos || rb == std::string::npos)
        throw std::runtime_error("malformed \"isolated\" array in " + path.string());
    std::vector<uint32_t> out;
    std::string inner = content.substr(lb + 1, rb - lb - 1);
    for (char &c : inner)
        if (c == ',') c = ' ';
    std::istringstream ss(inner);
    uint32_t id = 0;
    while (ss >> id) out.push_back(id);
    return out;
}

struct ReweightHgrOptions
{
    bool transfer = false;
    uint32_t partitions = 32;
    uint64_t epsilonNum = 5;
    uint64_t epsilonDen = 100;
    double alphaRaw = 0.01;
    double staticBlend = 0.45;
    double hotBlend = 0.45;
    double commBlend = 0.45;
    double pieceStaticFloor = 0.25;
    double stateEdgeScale = 16.0;
    double stateStaticFloor = 0.08;
    std::vector<uint32_t> forceIsolated;
    std::filesystem::path outModelPath;
};

// A discounted PGO axis can hide a large shared cone. For bitmask
// boundaries, use the existing chunk budget for the first chunk too.
constexpr uint32_t contractionChunkCount(double capacityRatio, bool bitmaskBoundary)
{
    constexpr double chunkTarget = 0.55;
    const double wholeLimit = bitmaskBoundary ? chunkTarget : 0.80;
    return capacityRatio <= wholeLimit ? 1u :
        static_cast<uint32_t>(std::ceil(capacityRatio / chunkTarget));
}

struct ReweightHgrStats
{
    uint32_t nodes = 0;
    std::size_t edges = 0;
    std::size_t pieceEdges = 0;
    std::size_t stateEdges = 0;
    uint32_t remainingNodes = 0;
    std::size_t remainingEdges = 0;
    uint32_t contractedAtoms = 0;
    uint32_t contractedGroups = 0;
    double effectiveStaticBlend = 0.45;
    std::vector<uint32_t> isolated;
    std::array<uint64_t, 6> axisTotals{};
    std::array<uint64_t, 6> axisMax{};
};

// Build the same six-axis partitioning view before Stage-1 using only
// structural priors. Keep the original POSTCUT1 file for real calibration.
void applyStaticPrior(ModelData &model, const OpTableData &ops, bool bitmaskBoundary)
{
    if (model.pgoCalibrated) throw std::runtime_error("static prior requires a pre-profile model");
    verifyOpTableConservation(model, ops);
    model.pgoCalibrated = true; // use the activity-weighted ledger, without any workload buckets
    model.pgoBitmaskBoundary = bitmaskBoundary;
    model.pgoGammaDpic = CalibrateOptions{}.fixedGammaDpic;
    model.pgoBankedRowOps = CalibrateOptions{}.bankedRowOps;
    model.valueFlipRateQ.reserve(ops.values.size());
    for (const auto &value : ops.values)
    {
        if (!std::isfinite(value.staticTau))
            throw std::runtime_error("non-finite static state activity");
        const auto tau = std::clamp(static_cast<double>(value.staticTau), 0.0, 1.0);
        model.valueFlipRateQ.push_back(static_cast<uint16_t>(
            std::max<long>(1, std::lround(tau * kFlipRateScale))));
    }
    if (!ops.nonSingleEvalAtoms.empty())
    {
        model.atomNonSingleEval.assign(model.atomCount, 0u);
        for (const auto a : ops.nonSingleEvalAtoms)
            model.atomNonSingleEval.at(a) = 1u;
    }
}

ReweightHgrStats reweightHgrFromPgoModel(const ModelData &m,
                                         const std::filesystem::path &outDir,
                                         const ReweightHgrOptions &opts,
                                         ModelData *timedModel = nullptr)
{
    if (timedModel && (!m.pgoLayoutTransfer || !timedModel->pgoLayoutTransfer ||
        m.atomCount != timedModel->atomCount || m.demandOffsets != timedModel->demandOffsets ||
        m.demandAtoms != timedModel->demandAtoms || m.pgoBucketCount != timedModel->pgoBucketCount ||
        m.pgoBucketWeights != timedModel->pgoBucketWeights || m.valueBucketFlipQ != timedModel->valueBucketFlipQ))
        throw std::runtime_error("activity and timed models do not describe the same profiled graph");
    if (!m.pgoCalibrated)
        throw std::runtime_error("reweight-hgr requires a PGO-calibrated POSTCUT2 model");
    if (m.atomCount < opts.partitions || opts.partitions <= 1)
        throw std::runtime_error("invalid atomCount or partitions for reweight-hgr");

    const uint32_t nAtoms = m.atomCount;
    const uint32_t nDem = m.demandCount();

    // 1. Aggregate per-demand calibrated dynamic work and static materialized work
    std::vector<uint64_t> demCondExp(nDem, 0ULL);
    std::vector<uint64_t> demCondRaw(nDem, 0ULL);
    for (const auto &ci : m.condItems)
    {
        if (ci.demandId < nDem)
        {
            demCondExp[ci.demandId] += ci.expWork;
            demCondRaw[ci.demandId] += ci.rawWork;
        }
    }

    constexpr double kVertScale = 16.0;
    std::vector<uint64_t> atomDyn(nAtoms, 0ULL);
    std::vector<uint64_t> atomStatic(nAtoms, 0ULL);
    std::vector<uint64_t> atomHot(nAtoms, 0ULL);
    std::vector<uint64_t> atomComm(nAtoms, 0ULL);

    // Direct per-atom DPI & banked work (exact POSTCUT2 coefficients)
    for (uint32_t a = 0; a < nAtoms; ++a)
    {
        const double dpicBits = static_cast<double>(m.atomDpicOperandBits[a] + m.atomDpicResultBits[a]);
        const double direct = m.pgoGammaDpic * dpicBits + m.pgoBankedRowOps * static_cast<double>(m.atomBankedCount[a]);
        const uint64_t scaled = static_cast<uint64_t>(std::llround(std::max(0.0, direct) * kVertScale));
        atomDyn[a] += scaled;
        atomHot[a] += scaled;
    }

    auto diluteAdd = [](std::vector<uint64_t> &dst, std::span<const uint32_t> atoms, uint64_t val, uint32_t seedIdx) {
        if (val == 0 || atoms.empty()) return;
        const std::size_t n = atoms.size();
        const uint64_t q = val / n;
        const uint64_t r = val % n;
        for (std::size_t i = 0; i < n; ++i)
            dst[atoms[(seedIdx + i) % n]] += q + (i < r ? 1ULL : 0ULL);
    };

    for (uint32_t d = 0; d < nDem; ++d)
    {
        const auto atoms = m.demandSpan(d);
        if (atoms.empty()) continue;
        const uint64_t demRawSum = m.demandFixedRaw0[d] + m.demandFixedRaw1[d] + demCondRaw[d];
        const uint64_t demExpSum = m.demandFixedExp0[d] + m.demandFixedExp1[d] + demCondExp[d];
        const uint64_t demSf = m.demandStaticFull[d];
        const bool preDeduped = (m.demandFixedExp1[d] == 0ULL && demCondExp[d] == 0ULL);
        const double dedup = (!preDeduped && demSf > 0 && demRawSum > demSf)
            ? (static_cast<double>(demSf) / static_cast<double>(demRawSum))
            : 1.0;
        const double demDyn = (static_cast<double>(demExpSum) / 64.0) * dedup;
        const uint64_t scaledDyn = static_cast<uint64_t>(std::llround(std::max(0.0, demDyn) * kVertScale));
        const uint64_t scaledSf = static_cast<uint64_t>(std::llround(static_cast<double>(demSf) * kVertScale));

        diluteAdd(atomDyn, atoms, scaledDyn, d);
        diluteAdd(atomStatic, atoms, scaledSf, d);

        const double rate = demDyn / std::max(1.0, static_cast<double>(demSf));
        if (rate >= 0.35)
            diluteAdd(atomHot, atoms, scaledDyn, d);
    }

    // Per-atom active state-bandwidth exposure (non-fanout-amplified, aggregated by canonical reader set)
    if (m.hasCanonicalReaderSets())
    {
        std::vector<uint64_t> rsActW(m.readerSetCount(), 0ULL);
        for (uint32_t vi = 0; vi < m.valueCount(); ++vi)
        {
            const auto &ve = m.values[vi];
            const uint32_t sid = m.valueReaderSetId[vi];
            if (ve.writerAtom == wolvrix::lib::transform::kRepcutNoAtom || m.readerSetSpan(sid).empty()) continue;
            const double words = static_cast<double>((ve.width + 63ULL) / 64ULL);
            const double tau = (vi < m.valueFlipRateQ.size())
                ? (static_cast<double>(m.valueFlipRateQ[vi]) / static_cast<double>(kFlipRateScale))
                : 0.25;
            const uint64_t actW = std::max<uint64_t>(
                1ULL, static_cast<uint64_t>(std::llround(kVertScale * words * (0.05 + 0.95 * tau))));
            atomComm[ve.writerAtom] += actW;
            rsActW[sid] += actW;
        }
        for (uint32_t sid = 0; sid < m.readerSetCount(); ++sid)
        {
            if (rsActW[sid] > 0ULL)
                diluteAdd(atomComm, m.readerSetSpan(sid), rsActW[sid], sid);
        }
    }
    else
    {
        for (uint32_t vi = 0; vi < m.valueCount(); ++vi)
        {
            const auto &ve = m.values[vi];
            const auto readers = m.valueReaders(vi);
            if (ve.writerAtom == wolvrix::lib::transform::kRepcutNoAtom || readers.empty()) continue;
            const double words = static_cast<double>((ve.width + 63ULL) / 64ULL);
            const double tau = (vi < m.valueFlipRateQ.size())
                ? (static_cast<double>(m.valueFlipRateQ[vi]) / static_cast<double>(kFlipRateScale))
                : 0.25;
            const uint64_t actW = std::max<uint64_t>(
                1ULL, static_cast<uint64_t>(std::llround(kVertScale * words * (0.05 + 0.95 * tau))));
            atomComm[ve.writerAtom] += actW;
            diluteAdd(atomComm, readers, actW, vi);
        }
    }

    // 2. Construct 6-axis vertex weights (guarding against int32_t total-weight overflow in Mt-KaHyPar)
    std::vector<uint64_t> axis0(nAtoms, 0ULL);
    uint64_t sum0 = 0, sumStatic = 0, sumHot = 0, sumComm = 0;
    for (uint32_t a = 0; a < nAtoms; ++a)
    {
        const double v0 = (1.0 - opts.alphaRaw) * static_cast<double>(atomDyn[a]) +
                          opts.alphaRaw * static_cast<double>(atomStatic[a]);
        axis0[a] = static_cast<uint64_t>(std::llround(std::max(0.0, v0)));
        sum0 += axis0[a];
        sumStatic += atomStatic[a];
        sumHot += atomHot[a];
        sumComm += atomComm[a];
    }

    std::vector<std::array<uint64_t, 6>> weights(nAtoms);
    auto fillBlendedAxis = [&](std::size_t ax, const std::vector<uint64_t> &aux, uint64_t sumAux, double blend) {
        if (blend <= 0.0 || sumAux == 0 || sum0 == 0)
        {
            for (uint32_t a = 0; a < nAtoms; ++a) weights[a][ax] = axis0[a];
            return;
        }
        const double scale = static_cast<double>(sum0) / static_cast<double>(sumAux);
        for (uint32_t a = 0; a < nAtoms; ++a)
        {
            const double val = (1.0 - blend) * static_cast<double>(axis0[a]) +
                               blend * scale * static_cast<double>(aux[a]);
            weights[a][ax] = static_cast<uint64_t>(std::llround(std::max(0.0, val)));
        }
    };

    // Detect twin-atom clusters sharing heavy high-degree cones (deg >= 1000 && staticFull >= 1000,
    // matching Mt-KaHyPar's default maxnet-ignore=1000 horizon). When large (>= 1000-atom) heavy
    // twin-atom clusters exist, adaptively relax staticBlend so a cold giant cluster fits inside a
    // single super-vertex without starving dynamic capacity on Axis 1.
    constexpr std::size_t kMinHeavyConeDeg = 1000u;
    constexpr uint64_t kMinHeavyConeSf = 1000ULL;
    constexpr std::size_t kMinContractClusterAtoms = 1000u;
    struct DedupSpanHash {
        std::size_t operator()(std::span<const uint32_t> s) const noexcept {
            uint64_t h = 14695981039346656037ULL ^ (static_cast<uint64_t>(s.size()) * 0x9e3779b97f4a7c15ULL);
            for (uint32_t v : s)
                h ^= static_cast<uint64_t>(v) + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
            return static_cast<std::size_t>(h);
        }
    };
    struct DedupSpanEq {
        bool operator()(std::span<const uint32_t> a, std::span<const uint32_t> b) const noexcept {
            return a.size() == b.size() &&
                   (a.empty() || std::memcmp(a.data(), b.data(), a.size() * sizeof(uint32_t)) == 0);
        }
    };
    std::vector<std::vector<uint32_t>> rawHeavyClusters;
    {
        std::vector<uint8_t> isForceIsoPre(nAtoms, 0u);
        for (uint32_t node : opts.forceIsolated)
            if (node < nAtoms) isForceIsoPre[node] = 1u;
        std::unordered_map<std::span<const uint32_t>, uint32_t, DedupSpanHash, DedupSpanEq> seenHeavy;
        std::vector<std::span<const uint32_t>> uniqueHeavy;
        for (uint32_t d = 0; d < nDem; ++d)
        {
            const auto sp = m.demandSpan(d);
            if (sp.size() < kMinHeavyConeDeg || m.demandStaticFull[d] < kMinHeavyConeSf) continue;
            auto [it, ins] = seenHeavy.emplace(sp, static_cast<uint32_t>(uniqueHeavy.size()));
            if (ins) uniqueHeavy.push_back(sp);
        }
        if (!uniqueHeavy.empty())
        {
            std::vector<std::vector<uint32_t>> atomSig(nAtoms);
            for (uint32_t hid = 0; hid < uniqueHeavy.size(); ++hid)
            {
                for (uint32_t a : uniqueHeavy[hid])
                {
                    if (a < nAtoms && !isForceIsoPre[a]) atomSig[a].push_back(hid);
                }
            }
            std::map<std::vector<uint32_t>, std::vector<uint32_t>> bySig;
            for (uint32_t a = 0; a < nAtoms; ++a)
            {
                if (!atomSig[a].empty()) bySig[atomSig[a]].push_back(a);
            }
            for (auto &[sig, atoms] : bySig)
            {
                if (atoms.size() >= kMinContractClusterAtoms)
                    rawHeavyClusters.push_back(std::move(atoms));
            }
        }
    }
    const double effectiveStaticBlend = !rawHeavyClusters.empty()
        ? std::min(std::clamp(opts.staticBlend, 0.0, 1.0), 0.15)
        : std::clamp(opts.staticBlend, 0.0, 1.0);

    for (uint32_t a = 0; a < nAtoms; ++a)
    {
        weights[a][0] = axis0[a];
        weights[a][4] = axis0[a];
        weights[a][5] = axis0[a];
    }
    fillBlendedAxis(1, atomStatic, sumStatic, effectiveStaticBlend);
    fillBlendedAxis(2, atomHot, sumHot, std::clamp(opts.hotBlend, 0.0, 1.0));
    fillBlendedAxis(3, atomComm, sumComm, std::clamp(opts.commBlend, 0.0, 1.0));

    // 2b. POSTCUT4 orthogonal multi-workload & SVD burst-deviation balance axes:
    //     Replaces redundant duplicate axes [4, 5] (and [2] when W >= 2) so Mt-KaHyPar globally mixes
    //     workload-complementary cones (e.g. CoreMark vs Linux OS/MMU) and anti-correlated burst phases.
    if (m.pgoBucketCount >= 2 && m.pgoBucketCount <= kMaxPgoBuckets &&
        m.demandBucketExp0.size() == static_cast<std::size_t>(nDem) * m.pgoBucketCount &&
        m.pgoBucketWeights.size() == m.pgoBucketCount &&
        m.pgoBucketWorkload.size() == m.pgoBucketCount && sum0 > 0)
    {
        const uint32_t B = m.pgoBucketCount;
        const uint32_t W = std::min<uint32_t>(kMaxPgoBuckets, std::max<uint32_t>(1u, m.pgoWorkloadCount));
        std::vector<uint8_t> isForceIso(nAtoms, 0u);
        for (uint32_t node : opts.forceIsolated)
        {
            if (node < nAtoms) isForceIso[node] = 1u;
        }

        std::vector<double> atomBucketDyn(static_cast<std::size_t>(nAtoms) * B, 0.0);
        for (uint32_t a = 0; a < nAtoms; ++a)
        {
            const double dpicBits = static_cast<double>(m.atomDpicOperandBits[a] + m.atomDpicResultBits[a]);
            const double direct = (m.pgoGammaDpic * dpicBits +
                                   m.pgoBankedRowOps * static_cast<double>(m.atomBankedCount[a])) * kVertScale;
            if (direct > 0.0)
            {
                double *row = atomBucketDyn.data() + static_cast<std::size_t>(a) * B;
                for (uint32_t b = 0; b < B; ++b) row[b] += direct;
            }
        }
        for (uint32_t d = 0; d < nDem; ++d)
        {
            const auto atoms = m.demandSpan(d);
            if (atoms.empty()) continue;
            const double invDeg = kVertScale / (64.0 * static_cast<double>(atoms.size()));
            const uint32_t *bExp = m.demandBucketExp0.data() + static_cast<std::size_t>(d) * B;
            const double condE = static_cast<double>(demCondExp[d]);
            for (uint32_t a : atoms)
            {
                double *row = atomBucketDyn.data() + static_cast<std::size_t>(a) * B;
                for (uint32_t b = 0; b < B; ++b)
                    row[b] += (static_cast<double>(bExp[b]) + condE) * invDeg;
            }
        }

        std::array<double, kMaxPgoBuckets> wlWeightSum{};
        for (uint32_t b = 0; b < B; ++b)
        {
            const uint32_t wl = std::min<uint32_t>(W - 1u, m.pgoBucketWorkload[b]);
            wlWeightSum[wl] += std::max(0.0, m.pgoBucketWeights[b]);
        }

        std::vector<double> atomWlMean(static_cast<std::size_t>(nAtoms) * W, 0.0);
        for (uint32_t a = 0; a < nAtoms; ++a)
        {
            const double *bRow = atomBucketDyn.data() + static_cast<std::size_t>(a) * B;
            double *wRow = atomWlMean.data() + static_cast<std::size_t>(a) * W;
            for (uint32_t b = 0; b < B; ++b)
            {
                const uint32_t wl = std::min<uint32_t>(W - 1u, m.pgoBucketWorkload[b]);
                if (wlWeightSum[wl] > 1e-12)
                    wRow[wl] += (std::max(0.0, m.pgoBucketWeights[b]) / wlWeightSum[wl]) * bRow[b];
            }
        }

        if (W >= 2 && wlWeightSum[0] > 1e-9 && wlWeightSum[1] > 1e-9)
        {
            std::vector<uint64_t> atomWl0(nAtoms, 0ULL), atomWl1(nAtoms, 0ULL);
            uint64_t sumWl0 = 0, sumWl1 = 0;
            for (uint32_t a = 0; a < nAtoms; ++a)
            {
                const double *wRow = atomWlMean.data() + static_cast<std::size_t>(a) * W;
                double w1Max = wRow[1];
                for (uint32_t wl = 2; wl < W; ++wl) w1Max = std::max(w1Max, wRow[wl]);
                atomWl0[a] = static_cast<uint64_t>(std::llround(std::max(0.0, wRow[0])));
                atomWl1[a] = static_cast<uint64_t>(std::llround(std::max(0.0, w1Max)));
                sumWl0 += atomWl0[a];
                sumWl1 += atomWl1[a];
            }
            fillBlendedAxis(2, atomWl0, sumWl0, 0.65);
            fillBlendedAxis(4, atomWl1, sumWl1, 0.65);
        }

        // Compute intra-workload centered burst residual covariance C (B x B) over non-isolated atoms
        std::array<double, kMaxPgoBuckets> sqrtWb{};
        for (uint32_t b = 0; b < B; ++b) sqrtWb[b] = std::sqrt(std::max(0.0, m.pgoBucketWeights[b]));

        std::vector<double> delta(static_cast<std::size_t>(nAtoms) * B, 0.0);
        std::array<std::array<double, kMaxPgoBuckets>, kMaxPgoBuckets> cov{};
        for (uint32_t a = 0; a < nAtoms; ++a)
        {
            const double *bRow = atomBucketDyn.data() + static_cast<std::size_t>(a) * B;
            const double *wRow = atomWlMean.data() + static_cast<std::size_t>(a) * W;
            double *dRow = delta.data() + static_cast<std::size_t>(a) * B;
            for (uint32_t b = 0; b < B; ++b)
            {
                const uint32_t wl = std::min<uint32_t>(W - 1u, m.pgoBucketWorkload[b]);
                dRow[b] = sqrtWb[b] * (bRow[b] - wRow[wl]);
            }
            if (isForceIso[a]) continue;
            for (uint32_t i = 0; i < B; ++i)
            {
                const double di = dRow[i];
                if (di == 0.0) continue;
                for (uint32_t j = i; j < B; ++j)
                    cov[i][j] += di * dRow[j];
            }
        }
        for (uint32_t i = 0; i < B; ++i)
            for (uint32_t j = 0; j < i; ++j)
                cov[i][j] = cov[j][i];

        auto extractBurstPc = [&](const auto &mat, std::array<double, kMaxPgoBuckets> &evec) -> double {
            evec.fill(0.0);
            uint32_t bestDiag = 0;
            double maxDiag = 0.0;
            for (uint32_t b = 0; b < B; ++b)
            {
                if (mat[b][b] > maxDiag)
                {
                    maxDiag = mat[b][b];
                    bestDiag = b;
                }
            }
            if (maxDiag <= 1e-12) return 0.0;
            for (uint32_t b = 0; b < B; ++b) evec[b] = mat[b][bestDiag];
            double norm = 0.0;
            for (uint32_t b = 0; b < B; ++b) norm += evec[b] * evec[b];
            if (norm <= 1e-24) return 0.0;
            norm = std::sqrt(norm);
            for (uint32_t b = 0; b < B; ++b) evec[b] /= norm;

            double eval = 0.0;
            for (int iter = 0; iter < 48; ++iter)
            {
                std::array<double, kMaxPgoBuckets> nxt{};
                double n2 = 0.0;
                for (uint32_t i = 0; i < B; ++i)
                {
                    double acc = 0.0;
                    for (uint32_t j = 0; j < B; ++j) acc += mat[i][j] * evec[j];
                    nxt[i] = acc;
                    n2 += acc * acc;
                }
                if (n2 <= 1e-24) return 0.0;
                eval = std::sqrt(n2);
                for (uint32_t i = 0; i < B; ++i) evec[i] = nxt[i] / eval;
            }
            // Canonicalize eigenvector sign deterministically
            for (uint32_t i = 0; i < B; ++i)
            {
                if (std::abs(evec[i]) > 1e-9)
                {
                    if (evec[i] < 0.0)
                        for (uint32_t j = 0; j < B; ++j) evec[j] = -evec[j];
                    break;
                }
            }
            return eval;
        };

        auto fillCenteredBurstAxis = [&](std::size_t ax, const std::array<double, kMaxPgoBuckets> &evec) {
            std::vector<double> z(nAtoms, 0.0);
            double ordAbsZ = 0.0;
            double ordSum0 = 0.0;
            for (uint32_t a = 0; a < nAtoms; ++a)
            {
                if (isForceIso[a]) continue;
                const double *dRow = delta.data() + static_cast<std::size_t>(a) * B;
                double proj = 0.0;
                for (uint32_t b = 0; b < B; ++b) proj += evec[b] * dRow[b];
                z[a] = proj;
                ordAbsZ += std::abs(proj);
                ordSum0 += static_cast<double>(axis0[a]);
            }
            if (ordAbsZ <= 1e-9 || ordSum0 <= 1.0) return;
            const double gain = 0.50 * (ordSum0 / ordAbsZ);
            std::vector<double> off(nAtoms, 0.0);
            double sumOff = 0.0;
            for (uint32_t a = 0; a < nAtoms; ++a)
            {
                if (isForceIso[a]) continue;
                const double base = static_cast<double>(axis0[a]);
                off[a] = std::clamp(gain * z[a], -0.75 * base, 0.75 * base);
                sumOff += off[a];
            }
            const double meanShift = sumOff / ordSum0;
            for (uint32_t a = 0; a < nAtoms; ++a)
            {
                if (isForceIso[a])
                {
                    weights[a][ax] = axis0[a];
                    continue;
                }
                const double base = static_cast<double>(axis0[a]);
                const double adj = std::clamp(off[a] - meanShift * base, -0.85 * base, 0.85 * base);
                weights[a][ax] = static_cast<uint64_t>(std::llround(std::max(0.0, base + adj)));
            }
        };

        std::array<double, kMaxPgoBuckets> pc1{};
        const double ev1 = extractBurstPc(cov, pc1);
        if (W >= 2 && wlWeightSum[0] > 1e-9 && wlWeightSum[1] > 1e-9)
        {
            if (ev1 > 1e-12) fillCenteredBurstAxis(5, pc1);
        }
        else if (ev1 > 1e-12)
        {
            fillCenteredBurstAxis(4, pc1);
            auto cov2 = cov;
            for (uint32_t i = 0; i < B; ++i)
                for (uint32_t j = 0; j < B; ++j)
                    cov2[i][j] -= ev1 * pc1[i] * pc1[j];
            std::array<double, kMaxPgoBuckets> pc2{};
            const double ev2 = extractBurstPc(cov2, pc2);
            if (ev2 > 1e-12) fillCenteredBurstAxis(5, pc2);
        }
    }

    // Keep the full mean-work constraint. The remaining axes are correlated
    // estimates. Requiring each of them to fit epsilon independently forces
    // the solver to split cheap-to-share cones. Only shrink the solver inputs,
    // never the per-workload samples used by the exact post-cut evaluation.
    if (opts.transfer && m.pgoBitmaskBoundary && m.pgoBucketCount >= 2)
    {
        constexpr double auxiliaryFraction = 0.35;
        for (auto &row : weights)
            for (std::size_t axis = 1; axis < row.size(); ++axis)
                row[axis] = static_cast<uint64_t>(std::llround(
                    (1.0 - auxiliaryFraction) * row[0] + auxiliaryFraction * row[axis]));
    }

    // Ensure auxiliary balance axes (1..5: static footprint, workload/comm, burst PC) never cause
    // an Axis-0-feasible atom (whose true PGO dynamic runtime fits comfortably in one lane) to be
    // spuriously isolated onto its own dedicated core. Two passes guarantee post-clamp totals remain
    // strictly feasible under selectOversizedNodesPgo while preserving strong auxiliary balancing.
    if (opts.partitions > opts.forceIsolated.size() + 1)
    {
        std::vector<uint8_t> isForceIsoAll(nAtoms, 0u);
        for (uint32_t node : opts.forceIsolated)
            if (node < nAtoms) isForceIsoAll[node] = 1u;

        const uint64_t ordLanes = opts.partitions - static_cast<uint64_t>(opts.forceIsolated.size());
        uint64_t ordTot0 = 0;
        for (uint32_t a = 0; a < nAtoms; ++a)
            if (!isForceIsoAll[a]) ordTot0 += weights[a][0];
        const uint64_t ceilAvg0 = (ordTot0 + ordLanes - 1u) / ordLanes;
        const uint64_t cap0 = (ceilAvg0 * (opts.epsilonDen + opts.epsilonNum)) / opts.epsilonDen;
        for (int pass = 0; pass < 2; ++pass)
        {
            for (std::size_t ax = 1; ax < 6; ++ax)
            {
                uint64_t ordTot = 0;
                for (uint32_t a = 0; a < nAtoms; ++a)
                    if (!isForceIsoAll[a]) ordTot += weights[a][ax];
                if (ordTot == 0) continue;
                const uint64_t ceilAvg = (ordTot + ordLanes - 1u) / ordLanes;
                const uint64_t maxSafeAtom =
                    (ceilAvg * (opts.epsilonDen + opts.epsilonNum)) / opts.epsilonDen * 90u / 100u;
                if (maxSafeAtom == 0) continue;
                for (uint32_t a = 0; a < nAtoms; ++a)
                {
                    if (!isForceIsoAll[a] && weights[a][0] <= cap0 && weights[a][ax] > maxSafeAtom)
                        weights[a][ax] = maxSafeAtom;
                }
            }
        }
    }

    // Auto-downscale any axis whose total weight exceeds 5e8 so Mt-KaHyPar int32_t sums never overflow
    constexpr uint64_t kMaxSafeAxisSum = 500000000ULL;
    for (std::size_t ax = 0; ax < 6; ++ax)
    {
        uint64_t tot = 0;
        for (uint32_t a = 0; a < nAtoms; ++a) tot += weights[a][ax];
        if (tot > kMaxSafeAxisSum)
        {
            const double shrink = static_cast<double>(kMaxSafeAxisSum) / static_cast<double>(tot);
            for (uint32_t a = 0; a < nAtoms; ++a)
            {
                if (weights[a][ax] > 0)
                    weights[a][ax] = std::max<uint64_t>(
                        1ULL, static_cast<uint64_t>(std::llround(static_cast<double>(weights[a][ax]) * shrink)));
            }
        }
    }

    // 3. Compute per-atom dynamic activity ratio for piece hyperedge reweighting
    std::vector<double> atomAct(nAtoms, 0.25);
    for (uint32_t a = 0; a < nAtoms; ++a)
    {
        if (atomStatic[a] > 0)
            atomAct[a] = std::clamp(static_cast<double>(atomDyn[a]) / static_cast<double>(atomStatic[a]), 0.005, 4.0);
        else if (atomDyn[a] > 0)
            atomAct[a] = 1.0;
        else
            atomAct[a] = 0.01;
    }

    // Build state-cut hyperedges directly from canonical reader sets (zero 874M-element copies!)
    std::vector<uint32_t> localValSetId, localRsOffsets, localRsAtoms;
    const std::vector<uint32_t> *valSetIdPtr = &m.valueReaderSetId;
    const std::vector<uint32_t> *rsOffPtr = &m.readerSetOffsets;
    const std::vector<uint32_t> *rsAtomsPtr = &m.readerSetAtoms;
    if (!m.hasCanonicalReaderSets())
    {
        m.buildCanonicalReaderSets(localValSetId, localRsOffsets, localRsAtoms);
        valSetIdPtr = &localValSetId;
        rsOffPtr = &localRsOffsets;
        rsAtomsPtr = &localRsAtoms;
    }
    const uint32_t nRs = rsOffPtr->empty() ? 0u : static_cast<uint32_t>(rsOffPtr->size() - 1);
    auto getRsSpan = [&](uint32_t sid) noexcept -> std::span<const uint32_t> {
        const uint32_t off = (*rsOffPtr)[sid];
        return {rsAtomsPtr->data() + off, (*rsOffPtr)[sid + 1] - off};
    };

    std::size_t pieceMultiCount = 0;
    std::vector<uint32_t> pieceEdgeWeights(m.pieceCount(), 0u);
    for (uint32_t p = 0; p < m.pieceCount(); ++p)
    {
        const auto pins = m.pieceSpan(p);
        if (pins.size() <= 1) continue;
        ++pieceMultiCount;
        double sumAct = 0.0;
        for (uint32_t a : pins) sumAct += atomAct[a];
        const double meanAct = sumAct / static_cast<double>(pins.size());
        const double factor = opts.pieceStaticFloor + (1.0 - opts.pieceStaticFloor) * meanAct;
        const double w = static_cast<double>(m.pieceWeights[p]) * factor;
        pieceEdgeWeights[p] = static_cast<uint32_t>(
            std::clamp<int64_t>(std::llround(w), 1LL, static_cast<int64_t>(INT_MAX)));
    }

    // Exact km1-preserving hyperedge deduplication (merges identical sorted pin sets, summing weights)
    // while preserving the exact canonical first-seen order (pieces -> values in vi order -> negPairs).
    struct DedupEdge {
        std::span<const uint32_t> pins;
        uint64_t weight = 0;
    };
    std::vector<DedupEdge> dedupEdges;
    std::unordered_map<std::span<const uint32_t>, std::size_t, DedupSpanHash, DedupSpanEq> dedupIdx;
    dedupEdges.reserve(m.pieceCount() + nRs + 65536u);
    dedupIdx.reserve(m.pieceCount() + nRs + 65536u);
    auto addDedupEdge = [&](std::span<const uint32_t> pins, uint64_t w) -> std::size_t {
        if (pins.size() <= 1 || w == 0) return SIZE_MAX;
        auto [it, inserted] = dedupIdx.emplace(pins, dedupEdges.size());
        if (inserted) {
            dedupEdges.push_back({pins, w});
            return dedupEdges.size() - 1;
        } else {
            dedupEdges[it->second].weight += w;
            return it->second;
        }
    };
    for (uint32_t p = 0; p < m.pieceCount(); ++p)
    {
        const auto pins = m.pieceSpan(p);
        if (pins.size() > 1) addDedupEdge(pins, pieceEdgeWeights[p]);
    }

    std::vector<int64_t> rsDirectEdgeIdx(nRs, -1);
    std::unordered_map<uint64_t, std::size_t> extraPairEdgeIdx;
    extraPairEdgeIdx.reserve(m.valueCount() / 4u + 64u);
    std::deque<std::vector<uint32_t>> ownedValuePins;
    const uint32_t pinScaleArg = (opts.stateEdgeScale > 0.0) ? 1u : 0u;
    std::size_t stateEdgeCount = 0;

    for (uint32_t vi = 0; vi < m.valueCount(); ++vi)
    {
        const auto &ve = m.values[vi];
        const uint32_t sid = (*valSetIdPtr)[vi];
        const auto rspan = getRsSpan(sid);
        const double tau = (vi < m.valueFlipRateQ.size())
            ? (static_cast<double>(m.valueFlipRateQ[vi]) / static_cast<double>(kFlipRateScale))
            : 0.25;
        const double effScale = opts.stateEdgeScale *
            (opts.stateStaticFloor + (1.0 - opts.stateStaticFloor) * tau);
        const double w = 1.0 + (static_cast<double>(ve.width) / 64.0) * effScale;
        const uint32_t wInt = static_cast<uint32_t>(std::clamp<int64_t>(std::llround(w), 1LL, 65535LL));

        if (ve.writerAtom != wolvrix::lib::transform::kRepcutNoAtom)
        {
            if (rspan.empty()) continue;
            if (std::binary_search(rspan.begin(), rspan.end(), ve.writerAtom))
            {
                if (rspan.size() <= 1) continue;
                if (rsDirectEdgeIdx[sid] >= 0) {
                    dedupEdges[static_cast<std::size_t>(rsDirectEdgeIdx[sid])].weight += static_cast<uint64_t>(wInt);
                } else {
                    rsDirectEdgeIdx[sid] = static_cast<int64_t>(addDedupEdge(rspan, static_cast<uint64_t>(wInt)));
                }
                ++stateEdgeCount;
            }
            else
            {
                const uint64_t key = (static_cast<uint64_t>(sid) << 32) | static_cast<uint64_t>(ve.writerAtom);
                auto pit = extraPairEdgeIdx.find(key);
                if (pit != extraPairEdgeIdx.end()) {
                    dedupEdges[pit->second].weight += static_cast<uint64_t>(wInt);
                } else {
                    std::vector<uint32_t> pins;
                    pins.reserve(rspan.size() + 1);
                    const auto pos = std::lower_bound(rspan.begin(), rspan.end(), ve.writerAtom);
                    pins.insert(pins.end(), rspan.begin(), pos);
                    pins.push_back(ve.writerAtom);
                    pins.insert(pins.end(), pos, rspan.end());
                    ownedValuePins.push_back(std::move(pins));
                    const std::size_t eIdx = addDedupEdge(ownedValuePins.back(), static_cast<uint64_t>(wInt));
                    if (eIdx != SIZE_MAX) extraPairEdgeIdx.emplace(key, eIdx);
                }
                ++stateEdgeCount;
            }
        }
        else
        {
            if (!pinScaleArg || rspan.empty()) continue;
            std::vector<uint32_t> pins(rspan.begin(), rspan.end());
            for (const auto &user : m.inferredOwners.at(ve.inferredOwner).userAtoms)
                pins.insert(pins.end(), user.begin(), user.end());
            std::sort(pins.begin(), pins.end());
            pins.erase(std::unique(pins.begin(), pins.end()), pins.end());
            if (pins.size() > 1)
            {
                ownedValuePins.push_back(std::move(pins));
                addDedupEdge(ownedValuePins.back(), static_cast<uint64_t>(wInt));
                ++stateEdgeCount;
            }
        }
    }
    // Keep non-replicable negedge latch/state owners co-located with their consumers so fused
    // single-eval partitions never incur a mid-cycle cross-partition negedge spin-wait barrier.
    for (const auto &[na, da] : collectNegOwnerConsumerPairs(m))
        if (na != da)
        {
            ownedValuePins.push_back(std::vector<uint32_t>{std::min(na, da), std::max(na, da)});
            addDedupEdge(ownedValuePins.back(), 50000ULL);
            ++stateEdgeCount;
        }

    const std::size_t totalEdges = dedupEdges.size();
    std::filesystem::create_directories(outDir);
    // Each vertex can occur in many hyperedges in both graphs.
    std::vector<FastHgrWriter::Pin> labels;
    labels.reserve(nAtoms);
    for (uint32_t atom = 0; atom < nAtoms; ++atom) labels.emplace_back(atom + 1u);
    const auto hgrPath = outDir / "initial_pgo.hgr";
    // The full graph is read-only from here. Write it while constructing
    // the reduced graph, joining before publishing the model.
    auto fullGraph = std::async([&]() {
        FastHgrWriter output(hgrPath);
        output.putUint(totalEdges);
        output.putChar(' ');
        output.putUint(nAtoms);
        output.putStr(" 11 6\n");
        auto emitEdge = [&](std::span<const uint32_t> pins, uint32_t weight) {
            output.putUint(weight);
            for (const uint32_t atom : pins) output.putPin(labels.at(atom));
            output.putChar('\n');
        };
        for (const auto &e : dedupEdges)
        {
            const uint32_t cw = static_cast<uint32_t>(
                std::min<uint64_t>(std::max<uint64_t>(1ULL, e.weight), static_cast<uint64_t>(INT_MAX)));
            emitEdge(e.pins, cw);
        }
        for (const auto &load : weights)
        {
            for (std::size_t ax = 0; ax < 6; ++ax)
            {
                if (load[ax] > INT_MAX)
                    throw std::runtime_error("PGO six-axis node weight exceeds solver range");
                if (ax) output.putChar(' ');
                output.putUint(load[ax]);
            }
            output.putChar('\n');
        }
        output.close();
    });

    // 4. Isolate oversized nodes, contract heavy high-degree twin-atom clusters into feasible
    //    super-vertices (preventing Mt-KaHyPar maxnet-ignore blindness & km1 local-minimum scattering),
    //    and write reduced_pgo.hgr + isolation_pgo.json.
    const auto isolated = selectOversizedNodesPgo(
        weights, opts.partitions, opts.epsilonNum, opts.epsilonDen, opts.forceIsolated);
    std::vector<uint8_t> isIso(nAtoms, 0u);
    for (uint32_t node : isolated) isIso.at(node) = 1u;

    std::vector<std::vector<uint32_t>> contractedGroups;
    uint32_t contractedAtomTotal = 0;
    if (!rawHeavyClusters.empty() && opts.partitions > isolated.size() + 1u)
    {
        const uint64_t lanes = opts.partitions - static_cast<uint64_t>(isolated.size());
        std::array<uint64_t, 6> totOrd{};
        for (uint32_t a = 0; a < nAtoms; ++a)
            if (!isIso[a])
                for (std::size_t ax = 0; ax < 6; ++ax) totOrd[ax] += weights[a][ax];
        std::array<double, 6> cap{};
        for (std::size_t ax = 0; ax < 6; ++ax)
        {
            const uint64_t ceilAvg = (totOrd[ax] + lanes - 1u) / lanes;
            cap[ax] = static_cast<double>(ceilAvg) *
                      static_cast<double>(opts.epsilonDen + opts.epsilonNum) /
                      static_cast<double>(opts.epsilonDen);
        }
        auto maxRatio = [&](const std::array<uint64_t, 6> &w) -> double {
            double r = 0.0;
            for (std::size_t ax = 0; ax < 6; ++ax)
                if (cap[ax] > 0.0) r = std::max(r, static_cast<double>(w[ax]) / cap[ax]);
            return r;
        };

        for (const auto &rawAtoms : rawHeavyClusters)
        {
            std::vector<uint32_t> atoms;
            atoms.reserve(rawAtoms.size());
            for (uint32_t a : rawAtoms)
            {
                if (a < nAtoms && !isIso[a] && maxRatio(weights[a]) <= 0.30)
                    atoms.push_back(a);
            }
            if (atoms.size() < kMinContractClusterAtoms) continue;
            std::array<uint64_t, 6> sw{};
            for (uint32_t a : atoms)
                for (std::size_t ax = 0; ax < 6; ++ax) sw[ax] += weights[a][ax];
            const double mr = maxRatio(sw);
            const uint32_t chunks = contractionChunkCount(mr, m.pgoBitmaskBoundary);
            if (chunks == 1u)
            {
                contractedAtomTotal += static_cast<uint32_t>(atoms.size());
                contractedGroups.push_back(std::move(atoms));
                continue;
            }
            // Try contiguous slicing first to preserve local neighbor affinity
            std::vector<std::vector<uint32_t>> cand(chunks);
            std::vector<std::array<uint64_t, 6>> candW(chunks);
            const std::size_t chunkSz = (atoms.size() + chunks - 1u) / chunks;
            double worstR = 0.0;
            for (uint32_t c = 0; c < chunks; ++c)
            {
                const std::size_t beg = static_cast<std::size_t>(c) * chunkSz;
                const std::size_t end = std::min(atoms.size(), beg + chunkSz);
                for (std::size_t i = beg; i < end; ++i)
                {
                    cand[c].push_back(atoms[i]);
                    for (std::size_t ax = 0; ax < 6; ++ax) candW[c][ax] += weights[atoms[i]][ax];
                }
                worstR = std::max(worstR, maxRatio(candW[c]));
            }
            if (worstR > 0.88)
            {
                // Fallback to greedy min-load balancing across chunks
                cand.assign(chunks, {});
                candW.assign(chunks, {});
                std::vector<uint32_t> sortedAtoms = atoms;
                std::sort(sortedAtoms.begin(), sortedAtoms.end(), [&](uint32_t lhs, uint32_t rhs) {
                    const double rl = maxRatio(weights[lhs]);
                    const double rr = maxRatio(weights[rhs]);
                    if (rl != rr) return rl > rr;
                    return lhs < rhs;
                });
                for (uint32_t a : sortedAtoms)
                {
                    uint32_t bestC = 0;
                    double bestAfter = 1e18;
                    for (uint32_t c = 0; c < chunks; ++c)
                    {
                        std::array<uint64_t, 6> tmpW = candW[c];
                        for (std::size_t ax = 0; ax < 6; ++ax) tmpW[ax] += weights[a][ax];
                        const double afterR = maxRatio(tmpW);
                        if (afterR < bestAfter)
                        {
                            bestAfter = afterR;
                            bestC = c;
                        }
                    }
                    cand[bestC].push_back(a);
                    for (std::size_t ax = 0; ax < 6; ++ax) candW[bestC][ax] += weights[a][ax];
                }
                worstR = 0.0;
                for (uint32_t c = 0; c < chunks; ++c)
                {
                    std::sort(cand[c].begin(), cand[c].end());
                    worstR = std::max(worstR, maxRatio(candW[c]));
                }
            }
            if (worstR <= 0.95)
            {
                for (auto &grp : cand)
                {
                    if (!grp.empty())
                    {
                        contractedAtomTotal += static_cast<uint32_t>(grp.size());
                        contractedGroups.push_back(std::move(grp));
                    }
                }
            }
        }
        std::sort(contractedGroups.begin(), contractedGroups.end(),
                  [](const auto &a, const auto &b) { return a.front() < b.front(); });
        const std::size_t remNodes =
            contractedGroups.size() + (static_cast<std::size_t>(nAtoms) - isolated.size() - contractedAtomTotal);
        if (remNodes < lanes)
        {
            contractedGroups.clear();
            contractedAtomTotal = 0;
        }
    }

    std::vector<int32_t> dense(nAtoms, -1);
    std::vector<std::array<uint64_t, 6>> reducedWeights;
    reducedWeights.reserve(contractedGroups.size() + (nAtoms - isolated.size() - contractedAtomTotal));
    for (std::size_t g = 0; g < contractedGroups.size(); ++g)
    {
        std::array<uint64_t, 6> gw{};
        for (uint32_t node : contractedGroups[g])
        {
            dense.at(node) = static_cast<int32_t>(g + 1u);
            for (std::size_t ax = 0; ax < 6; ++ax) gw[ax] += weights[node][ax];
        }
        reducedWeights.push_back(gw);
    }
    for (uint32_t node = 0; node < nAtoms; ++node)
    {
        if (!isIso[node] && dense[node] < 0)
        {
            dense[node] = static_cast<int32_t>(reducedWeights.size() + 1u);
            reducedWeights.push_back(weights[node]);
        }
    }

    const auto reducedPath = outDir / "reduced_pgo.hgr";
    std::size_t keptEdges = 0;
    {
        FastHgrWriter reducedOut(reducedPath);
        std::string blankHdr(127, ' ');
        blankHdr.push_back('\n');
        reducedOut.putStr(blankHdr);
        std::vector<uint32_t> remappedPins;
        if (contractedGroups.empty())
        {
            for (const auto &e : dedupEdges)
            {
                const uint32_t cw = static_cast<uint32_t>(
                    std::min<uint64_t>(std::max<uint64_t>(1ULL, e.weight), static_cast<uint64_t>(INT_MAX)));
                remappedPins.clear();
                for (const uint32_t atom : e.pins)
                {
                    const int32_t mapped = dense.at(atom);
                    if (mapped > 0) remappedPins.push_back(static_cast<uint32_t>(mapped));
                }
                if (remappedPins.size() >= 2)
                {
                    reducedOut.putUint(cw);
                    for (uint32_t mp : remappedPins) reducedOut.putPin(labels[mp - 1]);
                    reducedOut.putChar('\n');
                    ++keptEdges;
                }
            }
        }
        else
        {
            // unordered_map owns the pin vectors. References remain valid
            // across rehash, so the ordered output list only needs a span.
            std::vector<DedupEdge> redEdges;
            std::unordered_map<std::vector<uint32_t>, std::size_t, DedupSpanHash> redIdx;
            redEdges.reserve(dedupEdges.size());
            redIdx.reserve(dedupEdges.size());
            for (const auto &e : dedupEdges)
            {
                remappedPins.clear();
                for (const uint32_t atom : e.pins)
                {
                    const int32_t mapped = dense.at(atom);
                    if (mapped > 0) remappedPins.push_back(static_cast<uint32_t>(mapped));
                }
                if (remappedPins.size() < 2) continue;
                if (!std::is_sorted(remappedPins.begin(), remappedPins.end()))
                    std::sort(remappedPins.begin(), remappedPins.end());
                remappedPins.erase(std::unique(remappedPins.begin(), remappedPins.end()), remappedPins.end());
                if (remappedPins.size() < 2) continue;
                auto [it, ins] = redIdx.try_emplace(remappedPins, redEdges.size());
                if (ins) redEdges.push_back({it->first, e.weight});
                else redEdges[it->second].weight += e.weight;
            }
            for (const auto &[pins, w] : redEdges)
            {
                const uint32_t cw = static_cast<uint32_t>(
                    std::min<uint64_t>(std::max<uint64_t>(1ULL, w), static_cast<uint64_t>(INT_MAX)));
                reducedOut.putUint(cw);
                for (uint32_t mp : pins) reducedOut.putPin(labels[mp - 1]);
                reducedOut.putChar('\n');
                ++keptEdges;
            }
        }
        for (const auto &row : reducedWeights)
        {
            for (std::size_t ax = 0; ax < 6; ++ax)
            {
                if (row[ax] > INT_MAX)
                    throw std::runtime_error("reduced PGO six-axis node weight exceeds solver range");
                if (ax) reducedOut.putChar(' ');
                reducedOut.putUint(row[ax]);
            }
            reducedOut.putChar('\n');
        }
        std::string hdr = std::to_string(keptEdges) + " " + std::to_string(reducedWeights.size()) + " 11 6";
        if (hdr.size() < 127) hdr.append(127 - hdr.size(), ' ');
        hdr.push_back('\n');
        reducedOut.seekAndWrite(0, hdr);
        reducedOut.close();
    }

    fullGraph.get();
    const auto isoJsonPath = outDir / "isolation_pgo.json";
    {
        std::ofstream isoOut(isoJsonPath, std::ios::out | std::ios::trunc);
        isoOut << "{\n"
               << "  \"nodes\": " << nAtoms << ",\n"
               << "  \"edges\": " << totalEdges << ",\n"
               << "  \"remaining_nodes\": " << reducedWeights.size() << ",\n"
               << "  \"remaining_edges\": " << keptEdges << ",\n"
               << "  \"dimensions\": 6,\n"
               << "  \"partitions\": " << opts.partitions << ",\n"
               << "  \"isolated\": [";
        for (std::size_t i = 0; i < isolated.size(); ++i)
            isoOut << (i ? ", " : "") << isolated[i];
        isoOut << "],\n  \"isolated_weights\": [";
        for (std::size_t i = 0; i < isolated.size(); ++i)
        {
            isoOut << (i ? ", [" : "[");
            for (std::size_t ax = 0; ax < 6; ++ax)
                isoOut << (ax ? ", " : "") << weights[isolated[i]][ax];
            isoOut << "]";
        }
        if (!contractedGroups.empty())
        {
            isoOut << "],\n  \"contracted_groups\": [";
            for (std::size_t g = 0; g < contractedGroups.size(); ++g)
            {
                isoOut << (g ? ", [" : "[");
                for (std::size_t i = 0; i < contractedGroups[g].size(); ++i)
                    isoOut << (i ? ", " : "") << contractedGroups[g][i];
                isoOut << "]";
            }
        }
        isoOut << "]\n}\n";
        if (!isoOut) throw std::runtime_error("isolation_pgo.json output failed");
    }

    if (!opts.outModelPath.empty())
    {
        ModelData updated = m;
        updated.atomHgrWeights = weights;
        if (timedModel)
        {
            // Both models must use the same capacity constraints.
            writeBinaryModel(updated, outDir / "postcut_model_activity_p2.bin");
            timedModel->atomHgrWeights = std::move(updated.atomHgrWeights);
            writeBinaryModel(*timedModel, opts.outModelPath);
        }
        else writeBinaryModel(updated, opts.outModelPath);
    }

    ReweightHgrStats st{};
    st.nodes = nAtoms;
    st.edges = totalEdges;
    st.pieceEdges = pieceMultiCount;
    st.stateEdges = stateEdgeCount;
    st.remainingNodes = static_cast<uint32_t>(reducedWeights.size());
    st.remainingEdges = keptEdges;
    st.contractedAtoms = contractedAtomTotal;
    st.contractedGroups = static_cast<uint32_t>(contractedGroups.size());
    st.effectiveStaticBlend = effectiveStaticBlend;
    st.isolated = isolated;
    for (uint32_t a = 0; a < nAtoms; ++a)
    {
        for (std::size_t ax = 0; ax < 6; ++ax)
        {
            st.axisTotals[ax] += weights[a][ax];
            st.axisMax[ax] = std::max(st.axisMax[ax], weights[a][ax]);
        }
    }
    return st;
}

int runSelfTest()
{
    ModelData m;
    m.atomCount = 4;
    m.atomSinkCount = {2, 10, 10, 10};
    m.atomBankedCount = {0, 2, 0, 0};
    m.atomDpicCalls = {0, 0, 0, 1};
    m.atomDpicOperandBits = {0, 0, 0, 50};
    m.atomDpicResultBits = {0, 0, 0, 50};
    m.atomHgrWeights.assign(4, {100, 100, 100, 100, 100, 100});

    // 3 demands: d0 -> atom 1 (cold in runtime, high static prior), d1 -> atom 2 (hot in runtime, low static prior), d2 -> atom 3 (DPI)
    m.demandOffsets = {0, 1, 2, 3};
    m.demandAtoms = {1, 2, 3};
    m.demandStaticFull = {1000, 1000, 500};
    m.demandFixedRaw0 = {1000, 1000, 500};
    m.demandFixedRaw1 = {0, 0, 0};
    m.demandFixedLeg0 = {500, 500, 250};
    m.demandFixedLeg1 = {0, 0, 0};

    m.ownerOffsets = {0, 0, 1};
    m.ownerAtoms = {1};

    // Build OpTableData matching m's exact staticExpWork
    OpTableData tab;
    tab.atomCount = 4;
    tab.demandCount = 3;
    tab.condItemCount = 1;
    tab.valueCount = 2;

    // Op 0: direct compute in demand 0 (cold at runtime: 0 fires, static prior 0.40)
    OpTableRecord op0{};
    op0.opSymHash = fnv1a64("_op_100");
    op0.demandId = 0;
    op0.condItemIdx = -1;
    op0.bodyWork = 500;
    op0.staticPrior = 0.40f;
    op0.fixedMask = 1u;
    op0.flags = static_cast<uint8_t>(OpPgoClass::kCompute);
    op0.staticExpWork = static_cast<uint32_t>(evalOpExpWork(op0, 0.40, 0.0, 0.0));

    // Op 1: inlined compute in demand 0 whose consumer is Op 0 (tests consumer-to-producer propagation!)
    OpTableRecord op1{};
    op1.opSymHash = fnv1a64("_op_101");
    op1.demandId = 0;
    op1.condItemIdx = -1;
    op1.bodyWork = 500;
    op1.auxLinkRec = 0; // inlined into op0
    op1.staticPrior = 0.40f;
    op1.fixedMask = 1u;
    op1.flags = static_cast<uint8_t>(OpPgoClass::kCompute);
    op1.staticExpWork = static_cast<uint32_t>(evalOpExpWork(op1, 0.40, 0.0, 0.0));

    // Op 2..7: 6 direct compute ops in demand 1 (hot at runtime: 3900/4000 fires, static prior 0.0625)
    OpTableRecord op2{};
    op2.opSymHash = fnv1a64("_op_200");
    op2.demandId = 1;
    op2.condItemIdx = -1;
    op2.bodyWork = 100;
    op2.staticPrior = 0.0625f;
    op2.fixedMask = 1u;
    op2.flags = static_cast<uint8_t>(OpPgoClass::kCompute);
    op2.staticExpWork = static_cast<uint32_t>(evalOpExpWork(op2, 0.0625, 0.0, 0.0));

    // Op 3: guarded write in demand 1 (condItem 0), hot at runtime
    OpTableRecord op3{};
    op3.opSymHash = fnv1a64("_op_201");
    op3.demandId = 1;
    op3.condItemIdx = 0;
    op3.bodyWork = 4;
    op3.dataProducerRec = 2;
    op3.staticPrior = 0.08f;
    op3.staticFlip = 0.04f;
    op3.enGroup = 1;
    op3.flags = static_cast<uint8_t>(OpPgoClass::kWriteGuarded);
    op3.staticExpWork = static_cast<uint32_t>(evalOpExpWork(op3, 0.08, 0.04, 0.0));

    // Op 4: direct compute in demand 2 (moderate runtime: 1000/4000 fires)
    OpTableRecord op4{};
    op4.opSymHash = fnv1a64("_op_300");
    op4.demandId = 2;
    op4.condItemIdx = -1;
    op4.bodyWork = 100;
    op4.staticPrior = 0.25f;
    op4.fixedMask = 1u;
    op4.flags = static_cast<uint8_t>(OpPgoClass::kCompute);
    op4.staticExpWork = static_cast<uint32_t>(evalOpExpWork(op4, 0.25, 0.0, 0.0));

    tab.ops = {op0, op1, op2, op3, op4};
    for (int extra = 0; extra < 15; ++extra)
    {
        OpTableRecord hotDup = op2;
        hotDup.opSymHash = fnv1a64("_op_200");
        tab.ops.push_back(hotDup);
    }

    m.demandFixedExp0 = {
        static_cast<uint64_t>(op0.staticExpWork) + static_cast<uint64_t>(op1.staticExpWork),
        16ULL * static_cast<uint64_t>(op2.staticExpWork),
        static_cast<uint64_t>(op4.staticExpWork),
    };
    m.demandFixedExp1 = {0, 0, 0};
    m.condItems.push_back(CondItem{
        .demandId = 1,
        .posOwnerSet = 1,
        .negOwnerSet = 0,
        .fixedMask = 1u,
        .expWork = op3.staticExpWork,
        .rawWork = 6,
        .legWork = 1,
    });

    m.pieceOffsets = {0};
    m.values = {
        ValueEntry{.key = 10, .writerAtom = 1, .inferredOwner = wolvrix::lib::transform::kRepcutNoAtom, .width = 64},
        ValueEntry{.key = 11, .writerAtom = 2, .inferredOwner = wolvrix::lib::transform::kRepcutNoAtom, .width = 64},
    };
    m.valueReaderOffsets = {0, 1, 2};
    m.valueReaderAtoms = {2, 3};

    ValueTableRecord v0{};
    v0.valSymHash = fnv1a64("_val_10");
    v0.writerOpRec = 0;
    v0.readerOffset = 0;
    v0.readerCount = 0;
    v0.staticTau = 0.30f;

    ValueTableRecord v1{};
    v1.valSymHash = fnv1a64("_val_11");
    v1.writerOpRec = 3;
    v1.readerOffset = 0;
    v1.readerCount = 1;
    v1.staticTau = 0.05f;

    tab.values = {v0, v1};
    tab.valueReaderOpRecs = {4};

    // Place atom 0 in isolated P0, atom 1 in P1 (cold), atom 2 in P2 (hot), atom 3 in P3 (medium + DPI)
    std::vector<uint32_t> assign = {0, 1, 2, 3};

    PgoProfileData prof;
    prof.warmupCycles = 1000;
    prof.sampledCycles = 4000;
    prof.partEvalMs[1] = 10.0;  // P1 cold
    prof.partEvalMs[2] = 180.0; // P2 very hot
    prof.partEvalMs[3] = 45.0;  // P3 medium (even with 1000 DPI bits!)

    prof.opSamples = {
        MappedOpSample{.opSymHash = op0.opSymHash, .minFires = 0, .maxFires = 0, .isCommitEn = 0, .copyCount = 1},
        MappedOpSample{.opSymHash = op2.opSymHash, .minFires = 3900, .maxFires = 3900, .isCommitEn = 0, .copyCount = 1},
        MappedOpSample{.opSymHash = op3.opSymHash, .minFires = 3600, .maxFires = 3600, .isCommitEn = 1, .copyCount = 1},
        MappedOpSample{.opSymHash = op4.opSymHash, .minFires = 1000, .maxFires = 1000, .isCommitEn = 0, .copyCount = 1},
    };
    prof.valSliceSamples = {
        MappedValSliceSample{.valSymHash = v0.valSymHash, .minFires = 4},
        MappedValSliceSample{.valSymHash = v1.valSymHash, .minFires = 3200},
    };

    // Test 1: lambda = 1.0 preserves exact staticExpWork
    {
        CalibrateOptions pureStaticOpts{.lambda = 1.0, .bankedRowOps = 4.0, .autoGammaDpic = false, .fixedGammaDpic = 6.5};
        const auto mStatic = calibratePostcutModel(m, tab, prof, assign, 1, 256, pureStaticOpts);
        if (mStatic.demandFixedExp0 != m.demandFixedExp0 || mStatic.condItems[0].expWork != m.condItems[0].expWork)
            throw std::runtime_error("self-test failed: lambda=1.0 did not conserve exact staticExpWork");
    }

    // Test 2: PGO calibration fixes cold/hot inversion and consumer-propagates op1
    CalibrateStats stats{};
    CalibrateOptions pgoOpts{.lambda = 0.05, .bankedRowOps = 0.5, .autoGammaDpic = true};
    const auto mPgo = calibratePostcutModel(m, tab, prof, assign, 1, 256, pgoOpts, &stats);

    if (stats.opsComputeDirect != 18 || stats.opsComputeConsProp != 1 || stats.opsWriteDirect != 1)
        throw std::runtime_error("self-test failed: unexpected DAG propagation counts");
    if (mPgo.demandFixedExp0[1] <= 10 * mPgo.demandFixedExp0[0])
        throw std::runtime_error("self-test failed: hot demand did not exceed cold demand by >10x after PGO");
    if (mPgo.valueFlipRateQ[1] <= 10 * mPgo.valueFlipRateQ[0])
        throw std::runtime_error("self-test failed: valueFlipRateQ did not separate hot vs cold cut values");
    if (mPgo.pgoGammaDpic >= 3.0)
        throw std::runtime_error("self-test failed: autoGammaDpic did not deflate overestimated DPI cost");

    const auto sumPgo = evaluateFull(mPgo, assign, 1);
    const auto psPgo = computePhaseScores(sumPgo.parts, 2, 1, defaultObjectiveParamsForModel(mPgo), sumPgo.activeTotalWordUnits);
    const double l1 = psPgo.load0[1] + psPgo.load1[1];
    const double l2 = psPgo.load0[2] + psPgo.load1[2];
    const double l3 = psPgo.load0[3] + psPgo.load1[3];
    if (!(l2 > l3 && l3 > l1))
        throw std::runtime_error("self-test failed: PGO partition loads do not match empirical eval_ms rank order");

    // Test 3: Binary I/O round-trip of OpTableData, PgoProfileData, and POSTCUT2 ModelData
    const auto tmpDir = std::filesystem::temp_directory_path() / "grhsim32_pgo_calibrate_selftest";
    std::filesystem::remove_all(tmpDir);
    std::filesystem::create_directories(tmpDir);
    writeOpTable(tab, tmpDir / "op_table.bin");
    writePgoProfile(prof, tmpDir / "profile.bin");
    writeBinaryModel(mPgo, tmpDir / "model_pgo.bin");

    const auto tab2 = readOpTable(tmpDir / "op_table.bin");
    const auto prof2 = readPgoProfile(tmpDir / "profile.bin");
    const auto mPgo2 = readBinaryModel(tmpDir / "model_pgo.bin");

    if (tab2.ops.size() != tab.ops.size() || prof2.opSamples.size() != prof.opSamples.size() ||
        !mPgo2.pgoCalibrated || mPgo2.valueFlipRateQ != mPgo.valueFlipRateQ)
    {
        std::filesystem::remove_all(tmpDir);
        throw std::runtime_error("self-test failed: binary I/O round-trip mismatch");
    }

    // Test 4: Phase P2 reweight-hgr synthesizes dynamic 6-axis HGR + active-weighted edges + updated POSTCUT2
    {
        ReweightHgrOptions rwOpts{};
        rwOpts.partitions = 2;
        rwOpts.outModelPath = tmpDir / "model_pgo_p2.bin";
        const auto rwDir = tmpDir / "p2_hgr";
        const auto rwStats = reweightHgrFromPgoModel(mPgo, rwDir, rwOpts);
        if (rwStats.nodes != 4 || rwStats.edges != 2)
            throw std::runtime_error("self-test failed: reweight-hgr node/edge count mismatch");

        const auto mP2 = readBinaryModel(rwOpts.outModelPath);
        if (!mP2.pgoCalibrated || mP2.atomHgrWeights.size() != 4)
            throw std::runtime_error("self-test failed: updated POSTCUT2 model invalid");
        if (mP2.atomHgrWeights[2][0] <= 5 * mP2.atomHgrWeights[1][0])
            throw std::runtime_error("self-test failed: reweight-hgr hot atom did not exceed cold atom on Axis 0");

        std::ifstream hgrIs(rwDir / "initial_pgo.hgr");
        std::string hdr, e0, e1;
        std::getline(hgrIs, hdr);
        std::getline(hgrIs, e0);
        std::getline(hgrIs, e1);
        uint64_t w0 = 0, w1 = 0;
        { std::istringstream ss(e0); ss >> w0; }
        { std::istringstream ss(e1); ss >> w1; }
        if (!(w1 > w0))
            throw std::runtime_error("self-test failed: hot state-cut edge weight did not exceed cold state-cut edge");
        if (!std::filesystem::is_regular_file(rwDir / "reduced_pgo.hgr") ||
            !std::filesystem::is_regular_file(rwDir / "isolation_pgo.json"))
        {
            throw std::runtime_error("self-test failed: reweight-hgr missing reduced_pgo.hgr or isolation_pgo.json");
        }
    }
    // Test 5: Phase P2.2 direct per-call-site DPI timing + GRHSIM_PGOP_V2 round-trip
    {
        ModelData mDpi = m;
        mDpi.atomDpicCalls = {0, 1, 0, 1};
        mDpi.atomDpicOperandBits = {0, 50, 0, 50}; // identical bit widths on atom 1 (light DPI) vs atom 3 (heavy DPI)
        mDpi.atomDpicResultBits = {0, 50, 0, 50};

        OpTableData tabDpi = tab;
        OpTableRecord dpiLight{};
        dpiLight.opSymHash = fnv1a64("_op_dpi_light");
        dpiLight.demandId = 0; // atom 1 (P1)
        dpiLight.condItemIdx = -1;
        dpiLight.bodyWork = 100;
        dpiLight.fixedMask = 0u;
        dpiLight.flags = static_cast<uint8_t>(OpPgoClass::kDpicCall);
        dpiLight.staticExpWork = 0;

        OpTableRecord dpiHeavy{};
        dpiHeavy.opSymHash = fnv1a64("_op_dpi_heavy");
        dpiHeavy.demandId = 2; // atom 3 (P3)
        dpiHeavy.condItemIdx = -1;
        dpiHeavy.bodyWork = 100;
        dpiHeavy.fixedMask = 0u;
        dpiHeavy.flags = static_cast<uint8_t>(OpPgoClass::kDpicCall);
        dpiHeavy.staticExpWork = 0;

        tabDpi.ops.push_back(dpiLight);
        tabDpi.ops.push_back(dpiHeavy);

        PgoProfileData profV2 = prof;
        profV2.hasCleanPartTiming = true;
        profV2.partEvalMs[1] = 15.0;  // P1: cold RTL (10 ms) + light DPI (5 ms)
        profV2.partEvalMs[2] = 180.0; // P2: hot RTL (180 ms), no DPI
        profV2.partEvalMs[3] = 240.0; // P3: medium RTL (40 ms) + heavy BPU-like DPI (200 ms)
        profV2.dpiSamples = {
            MappedDpiSample{.opSymHash = dpiLight.opSymHash, .callCount = 4000, .copyCount = 1, .totalMs = 5.0},
            MappedDpiSample{.opSymHash = dpiHeavy.opSymHash, .callCount = 4000, .copyCount = 1, .totalMs = 200.0},
        };

        writePgoProfile(profV2, tmpDir / "profile_v2.bin");
        const auto profV2Read = readPgoProfile(tmpDir / "profile_v2.bin");
        if (!profV2Read.hasCleanPartTiming || profV2Read.dpiSamples.size() != 2 ||
            std::abs(profV2Read.dpiSamples[1].totalMs - 200.0) > 1e-6)
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: GRHSIM_PGOP_V2 binary round-trip mismatch");
        }

        CalibrateStats stDpi{};
        const auto mPgoV2 = calibratePostcutModel(mDpi, tabDpi, profV2Read, assign, 1, 256, pgoOpts, &stDpi);
        if (!stDpi.usedDirectDpiTiming || !stDpi.usedCleanPartTiming ||
            stDpi.opsDpicTotal != 2 || stDpi.opsDpicTimed != 2 || mPgoV2.pgoGammaDpic != 0.0)
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: direct per-site DPI calibration did not engage");
        }
        if (mPgoV2.demandFixedExp0[2] <= 10 * mPgoV2.demandFixedExp0[0])
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: heavy DPI site did not exceed light DPI site by >10x");
        }
        const auto sumV2 = evaluateFull(mPgoV2, assign, 1);
        const auto psV2 = computePhaseScores(sumV2.parts, 2, 1, defaultObjectiveParamsForModel(mPgoV2), sumV2.activeTotalWordUnits);
        const double v1 = psV2.load0[1] + psV2.load1[1];
        const double v2 = psV2.load0[2] + psV2.load1[2];
        const double v3 = psV2.load0[3] + psV2.load1[3];
        if (!(v3 > v2 && v2 > v1))
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: V2 direct DPI partition rank order mismatch");
        }
        // Verify reweight-hgr reflects direct DPI work on atom 3
        ReweightHgrOptions rwOpts2{};
        rwOpts2.partitions = 2;
        rwOpts2.outModelPath = tmpDir / "model_pgo_v2_p2.bin";
        reweightHgrFromPgoModel(mPgoV2, tmpDir / "p2_v2_hgr", rwOpts2);
        const auto mV2P2 = readBinaryModel(rwOpts2.outModelPath);
        if (mV2P2.atomHgrWeights[3][0] <= 5 * mV2P2.atomHgrWeights[1][0])
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: reweight-hgr did not propagate direct DPI work to atom HGR weight");
        }

        // Verify per-op emittedStmtQ4 distinguishes wide priority-mux ops from simple scalar ops at identical rate
        PgoProfileData profStmt = prof;
        profStmt.opSamples[0].minFires = 2000;
        profStmt.opSamples[0].maxFires = 2000;
        profStmt.opSamples[0].emittedStmtQ4 = 64 * 16; // 64-statement wide priority mux in demand 0
        profStmt.opSamples[3].minFires = 2000;
        profStmt.opSamples[3].maxFires = 2000;
        profStmt.opSamples[3].emittedStmtQ4 = 2 * 16;  // 2-statement scalar op in demand 2
        CalibrateOptions noEmpOpts = pgoOpts;
        noEmpOpts.gammaEmp = 0.0;
        const auto mStmt = calibratePostcutModel(m, tab, profStmt, assign, 1, 256, noEmpOpts);
        if (mStmt.demandFixedExp0[0] <= 10 * mStmt.demandFixedExp0[2])
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: emittedStmtQ4 did not scale wide op >10x over scalar op");
        }

        // Test 6: Empirical receiver-pull / sender-publish comm scale calibration + POSTCUT3 round-trip
        PgoProfileData profComm = profV2Read;
        profComm.partInputApplyMs[1] = 1.0;
        profComm.partInputApplyMs[2] = 2.0;
        profComm.partInputApplyMs[3] = 2.0;
        profComm.partUpdatePushMs[1] = 0.5;
        profComm.partUpdatePushMs[2] = 1.0;
        profComm.partUpdatePushMs[3] = 0.5;
        // Amplify value widths so unscaled comm is significant relative to compute in this tiny 4-atom fixture
        ModelData mComm = mDpi;
        mComm.values[0].width = 4096;
        mComm.values[1].width = 4096;
        CalibrateStats stComm{};
        const auto mPgoV3 = calibratePostcutModel(mComm, tabDpi, profComm, assign, 1, 256, pgoOpts, &stComm);
        if (!stComm.usedCalibratedCommScale || !(mPgoV3.pgoRecvCommScale < 0.5) || !(mPgoV3.pgoSendCommScale < 0.6))
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: empirical comm scale calibration did not deflate overestimated comm weights");
        }
        writeBinaryModel(mPgoV3, tmpDir / "model_pgo_v3.bin");
        const auto mPgoV3Read = readBinaryModel(tmpDir / "model_pgo_v3.bin");
        if (!mPgoV3Read.pgoCalibrated ||
            std::abs(mPgoV3Read.pgoRecvCommScale - mPgoV3.pgoRecvCommScale) > 1e-9 ||
            std::abs(mPgoV3Read.pgoSendCommScale - mPgoV3.pgoSendCommScale) > 1e-9)
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: POSTCUT3 comm scale binary round-trip mismatch");
        }
        ReweightHgrOptions rwOpts3{};
        rwOpts3.partitions = 2;
        rwOpts3.outModelPath = tmpDir / "model_pgo_v3_p2.bin";
        reweightHgrFromPgoModel(mPgoV3Read, tmpDir / "p2_v3_hgr", rwOpts3);
        const auto mV3P2 = readBinaryModel(rwOpts3.outModelPath);
        if (std::abs(mV3P2.pgoRecvCommScale - mPgoV3.pgoRecvCommScale) > 1e-9 ||
            std::abs(mV3P2.pgoSendCommScale - mPgoV3.pgoSendCommScale) > 1e-9)
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: reweight-hgr did not preserve POSTCUT3 comm scales");
        }

        // Test 7: 16-partition joint 3x3 bounded ridge regression recovers indirect eval-side comm cost
        ModelData mR;
        mR.atomCount = 17; // atom 0 isolated (P0), atoms 1..16 in P1..P16
        mR.atomSinkCount.assign(17, 4);
        mR.atomBankedCount.assign(17, 0);
        mR.atomDpicCalls.assign(17, 0);
        mR.atomDpicOperandBits.assign(17, 0);
        mR.atomDpicResultBits.assign(17, 0);
        mR.atomHgrWeights.assign(17, {100, 100, 100, 100, 100, 100});
        mR.ownerOffsets = {0};
        mR.pieceOffsets = {0};

        OpTableData tabR;
        tabR.atomCount = 17;
        tabR.demandCount = 16;
        tabR.condItemCount = 0;
        tabR.valueCount = 16;

        mR.demandOffsets.push_back(0);
        for (uint32_t i = 0; i < 16; ++i)
        {
            mR.demandAtoms.push_back(i + 1);
            mR.demandOffsets.push_back(i + 1);
            mR.demandStaticFull.push_back(500);
            mR.demandFixedRaw0.push_back(500);
            mR.demandFixedRaw1.push_back(0);
            mR.demandFixedLeg0.push_back(250);
            mR.demandFixedLeg1.push_back(0);

            OpTableRecord rec{};
            rec.opSymHash = fnv1a64("_ridge_op_" + std::to_string(i));
            rec.demandId = i;
            rec.condItemIdx = -1;
            rec.bodyWork = 100;
            rec.staticPrior = 0.5f;
            rec.fixedMask = 1u;
            rec.flags = static_cast<uint8_t>(OpPgoClass::kCompute);
            rec.staticExpWork = static_cast<uint32_t>(evalOpExpWork(rec, 0.5, 0.0, 0.0));
            tabR.ops.push_back(rec);
            mR.demandFixedExp0.push_back(rec.staticExpWork);
            mR.demandFixedExp1.push_back(0);
        }

        // Create 16 cross-partition values with varied widths so actRecv and actSent vary independently of compute
        // while keeping realistic compute-to-comm ratio (~3:1) so baseline RTL correlation is healthy (>0.80).
        mR.valueReaderOffsets.push_back(0);
        for (uint32_t i = 0; i < 16; ++i)
        {
            const uint32_t wAtom = i + 1;
            const uint32_t rAtom = ((i + 5) % 16) + 1;
            const uint64_t width = 64ULL * (2ULL + ((i * 7ULL) % 16ULL));
            mR.values.push_back({1000 + i, wAtom, wolvrix::lib::transform::kRepcutNoAtom, width});
            mR.valueReaderAtoms.push_back(rAtom);
            mR.valueReaderOffsets.push_back(i + 1);

            ValueTableRecord vr{};
            vr.valSymHash = fnv1a64("_ridge_val_" + std::to_string(i));
            vr.writerOpRec = i;
            vr.readerOffset = 0;
            vr.readerCount = 0;
            vr.staticTau = 0.5f;
            tabR.values.push_back(vr);
        }

        std::vector<uint32_t> assignR(17, 0);
        for (uint32_t i = 0; i < 17; ++i) assignR[i] = i;

        PgoProfileData profR;
        profR.warmupCycles = 1000;
        profR.sampledCycles = 4000;
        profR.hasCleanPartTiming = true;
        for (uint32_t i = 0; i < 16; ++i)
        {
            const uint32_t fires = 1000u + 200u * i;
            profR.opSamples.push_back(MappedOpSample{
                .opSymHash = tabR.ops[i].opSymHash,
                .minFires = fires,
                .maxFires = fires,
                .isCommitEn = 0,
                .copyCount = 1,
                .emittedStmtQ4 = static_cast<uint16_t>((160 + 80 * (i % 5)) * 16),
                .sumFires = fires,
            });
            profR.valSliceSamples.push_back(MappedValSliceSample{
                .valSymHash = tabR.values[i].valSymHash,
                .minFires = 2000u,
            });
        }
        // Synthesize ground-truth timings where explicit ia/up are small (~0.15x) but eval_ms also carries
        // strong indirect comm cost: total true scale recv=0.65, send=1.50!
        CalibrateOptions probeOpts{};
        probeOpts.autoCommScale = false;
        probeOpts.gammaEmp = 0.0;
        const auto mRBase = calibratePostcutModel(mR, tabR, profR, assignR, 1, 256, probeOpts);
        const auto sRBase = evaluateFull(mRBase, assignR, 1);
        auto compObjR = defaultObjectiveParamsForModel(mRBase);
        compObjR.pgoRecvCommScale = 0.0;
        compObjR.pgoSendCommScale = 0.0;
        const auto compScR = computePhaseScores(sRBase.parts, 16, 1, compObjR, sRBase.activeTotalWordUnits);
        constexpr double kTrueKappa = 25.0;
        for (uint32_t p = 1; p <= 16; ++p)
        {
            const auto &pm = sRBase.parts[p];
            const double compU = compScR.load0[p] + compScR.load1[p];
            const double rawR = 10.0 * (static_cast<double>(pm.activeRecvWordUnits) / 1024.0) +
                                0.60 * static_cast<double>(pm.unbundledRecvWords);
            const double rawS = 4.0 * (static_cast<double>(pm.activeSentWordUnits) / 1024.0) +
                                0.20 * static_cast<double>(pm.uniqueSentWords);
            profR.partInputApplyMs[p] = (0.15 * rawR) / kTrueKappa;
            profR.partUpdatePushMs[p] = (0.20 * rawS) / kTrueKappa;
            profR.partEvalMs[p] = (compU + 0.50 * rawR + 1.30 * rawS) / kTrueKappa;
        }
        CalibrateStats stRidge{};
        CalibrateOptions ridgeOpts{};
        ridgeOpts.gammaEmp = 0.0;
        const auto mRidge = calibratePostcutModel(mR, tabR, profR, assignR, 1, 256, ridgeOpts, &stRidge);
        if (!stRidge.usedRidgeCommRegression ||
            !(mRidge.pgoRecvCommScale > 0.35 && mRidge.pgoRecvCommScale < 0.90) ||
            !(mRidge.pgoSendCommScale > 0.90 && mRidge.pgoSendCommScale < 2.00))
        {
            std::filesystem::remove_all(tmpDir);
            throw std::runtime_error("self-test failed: 3x3 ridge regression did not recover indirect eval-side comm scales");
        }

        // Test 8: GRHSIM_PGOP_V3 multi-workload / multi-bucket -> POSTCUT4 conservation + orthogonal 6-axis HGR
        {
            PgoProfileData profV3;
            profV3.warmupCycles = 1000;
            profV3.sampledCycles = 4000;
            profV3.hasCleanPartTiming = true;
            for (uint32_t p = 1; p <= 16; ++p) profV3.partEvalMs[p] = 50.0;
            profV3.numWorkloads = 2;
            profV3.numBuckets = 4; // B0,B1 = workload 0 (phase A / phase B); B2,B3 = workload 1 (phase A / phase B)
            profV3.numRateProfiles = 3;
            profV3.bucketWorkloadIds = {0, 0, 1, 1};
            profV3.bucketCycles = {2000, 2000, 2000, 2000};
            profV3.bucketWeights = {0.25, 0.25, 0.25, 0.25};
            // Profile 0: Workload-0 heavy, bursts in B0 (rate 1.0, 0.2, 0.1, 0.1 -> mean 0.35 -> 1400/4000)
            // Profile 1: Workload-1 heavy, bursts in B3 (rate 0.1, 0.1, 0.2, 1.0 -> mean 0.35 -> 1400/4000)
            // Profile 2: Balanced across workloads, bursts in B1 & B2 (0.1, 0.6, 0.6, 0.1 -> mean 0.35 -> 1400/4000)
            auto q14 = [](double r) -> uint16_t {
                return static_cast<uint16_t>(std::lround(r * static_cast<double>(kBucketRateQ14Scale)));
            };
            profV3.bucketRateTableQ14 = {
                q14(1.0), q14(0.2), q14(0.1), q14(0.1),
                q14(0.1), q14(0.1), q14(0.2), q14(1.0),
                q14(0.1), q14(0.6), q14(0.6), q14(0.1),
            };
            for (uint32_t i = 0; i < 16; ++i)
            {
                profV3.opSamples.push_back(MappedOpSample{
                    .opSymHash = tabR.ops[i].opSymHash,
                    .minFires = 1400,
                    .maxFires = 1400,
                    .isCommitEn = 0,
                    .copyCount = 1,
                    .emittedStmtQ4 = 160,
                    .sumFires = 1400,
                });
                profV3.opBucketProfileIdx.push_back(i % 3u);
                profV3.valSliceSamples.push_back(MappedValSliceSample{
                    .valSymHash = tabR.values[i].valSymHash,
                    .minFires = 1400,
                });
                profV3.valBucketProfileIdx.push_back(i % 3u);
            }

            writePgoProfile(profV3, tmpDir / "profile_v3.bin");
            const auto profV3Read = readPgoProfile(tmpDir / "profile_v3.bin");
            if (profV3Read.numWorkloads != 2 || profV3Read.numBuckets != 4 || profV3Read.numRateProfiles != 3)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: GRHSIM_PGOP_V3 binary round-trip mismatch");
            }

            CalibrateOptions v3Opts{};
            v3Opts.lambda = 0.0;
            v3Opts.gammaEmp = 0.0;
            v3Opts.autoCommScale = false;
            v3Opts.autoGammaDpic = false;
            v3Opts.fixedGammaDpic = 0.0;
            const auto mPost4 = calibratePostcutModel(mR, tabR, profV3Read, assignR, 1, 256, v3Opts);
            if (mPost4.pgoBucketCount != 4 || mPost4.pgoWorkloadCount != 2 ||
                mPost4.demandBucketExp0.size() != 16 * 4 || mPost4.valueBucketFlipQ.size() != 16 * 4)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: POSTCUT4 dimensions invalid");
            }
            writeBinaryModel(mPost4, tmpDir / "model_postcut4.bin");
            const auto mPost4Read = readBinaryModel(tmpDir / "model_postcut4.bin");
            if (mPost4Read.pgoBucketCount != 4 || mPost4Read.demandBucketExp0 != mPost4.demandBucketExp0 ||
                mPost4Read.valueBucketFlipQ != mPost4.valueBucketFlipQ)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: POSTCUT4 binary round-trip mismatch");
            }
            // Verify weighted-mean conservation between demandFixedExp0 and demandBucketExp0
            for (uint32_t d = 0; d < mPost4Read.demandCount(); ++d)
            {
                double wMean = 0.0;
                for (uint32_t b = 0; b < 4; ++b)
                    wMean += 0.25 * static_cast<double>(mPost4Read.demandBucketExp0[d * 4 + b]);
                if (std::llabs(static_cast<long long>(mPost4Read.demandFixedExp0[d]) - std::llround(wMean)) > 1)
                {
                    std::filesystem::remove_all(tmpDir);
                    throw std::runtime_error("self-test failed: POSTCUT4 demandFixedExp0 weighted-mean conservation broken");
                }
            }
            // Verify orthogonal 6-axis HGR separates Workload-0 (Axis 2), Workload-1 (Axis 4), and PC1 burst (Axis 5)
            ReweightHgrOptions rwOpts4{};
            rwOpts4.partitions = 5;
            rwOpts4.forceIsolated = {0};
            rwOpts4.outModelPath = tmpDir / "model_postcut4_p2.bin";
            reweightHgrFromPgoModel(mPost4Read, tmpDir / "p2_v4_hgr", rwOpts4);
            const auto mV4P2 = readBinaryModel(rwOpts4.outModelPath);
            // Changing wall-clock measurements must not move the candidate
            // generation weights. The calibrated costs stay available to rank cuts.
            auto stableOpts = v3Opts;
            stableOpts.transfer = stableOpts.bitmaskBoundary = true;
            stableOpts.gammaEmp = 0.35;
            stableOpts.activityModelPath = tmpDir / "activity.bin";
            auto timed = calibratePostcutModel(mR, tabR, profV3Read, assignR, 1, 256, stableOpts);
            const auto active = readBinaryModel(stableOpts.activityModelPath);
            auto varied = profV3Read;
            for (std::size_t p = 0; p < varied.partEvalMs.size(); ++p)
                varied.partEvalMs[p] *= p % 2 ? 0.5 : 1.5;
            calibratePostcutModel(mR, tabR, varied, assignR, 1, 256, stableOpts);
            const auto repeat = readBinaryModel(stableOpts.activityModelPath);
            if (active.demandBucketExp0 != repeat.demandBucketExp0 ||
                active.demandFixedExp0 != repeat.demandFixedExp0 ||
                active.valueBucketFlipQ != repeat.valueBucketFlipQ)
                throw std::runtime_error("activity model depends on elapsed time");
            auto stableGraph = rwOpts4;
            stableGraph.transfer = true;
            stableGraph.outModelPath = tmpDir / "timed_p2.bin";
            const auto stableDir = tmpDir / "stable";
            const auto measured = timed.demandBucketExp0;
            reweightHgrFromPgoModel(active, stableDir, stableGraph, &timed);
            const auto activityP2 = readBinaryModel(stableDir / "postcut_model_activity_p2.bin");
            const auto timedP2 = readBinaryModel(stableGraph.outModelPath);
            if (activityP2.atomHgrWeights != timedP2.atomHgrWeights ||
                activityP2.demandBucketExp0 != active.demandBucketExp0 ||
                timedP2.demandBucketExp0 != measured)
                throw std::runtime_error("inconsistent proposal and selection models");

            // Atom 1 (demand 0 -> profile 0) is Workload-0 heavy (0.6 vs 0.1),
            // Atom 2 (demand 1 -> profile 1) is Workload-1 heavy (0.1 vs 0.6),
            // Atom 3 (demand 2 -> profile 2) bursts in opposite intra-workload phase (B1/B2 vs B0/B3),
            // while all three have identical Axis 0!
            if (mV4P2.atomHgrWeights[1][0] != mV4P2.atomHgrWeights[2][0] ||
                mV4P2.atomHgrWeights[1][2] <= mV4P2.atomHgrWeights[2][2] ||
                mV4P2.atomHgrWeights[2][4] <= mV4P2.atomHgrWeights[1][4] ||
                mV4P2.atomHgrWeights[1][5] == mV4P2.atomHgrWeights[3][5])
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: POSTCUT4 6-axis HGR failed to separate workloads and burst PC1");
            }
        }

        // Test 9: Commit-batch write pricing distinguishes ungrouped every-cycle kMemoryWritePort (`isMem`)
        //         from grouped scalar kRegisterWritePort (`!isMem`) even at low enable firing rates.
        {
            ModelData mMem;
            mMem.atomCount = 5; // atom 0 isolated, 1 grouped scalar reg, 2 ungrouped mem, 3 sparse reg (enGroup=1), 4 non-sparse reg (enGroup=1)
            mMem.atomSinkCount = {0, 8, 8, 8, 8};
            mMem.atomBankedCount = {0, 0, 0, 0, 0};
            mMem.atomDpicCalls = {0, 0, 0, 0, 0};
            mMem.atomDpicOperandBits = {0, 0, 0, 0, 0};
            mMem.atomDpicResultBits = {0, 0, 0, 0, 0};
            mMem.atomHgrWeights.assign(5, {100, 100, 100, 100, 100, 100});
            mMem.demandOffsets = {0, 1, 2, 3, 4};
            mMem.demandAtoms = {1, 2, 3, 4};
            mMem.demandStaticFull = {100, 100, 100, 100};
            mMem.demandFixedRaw0 = {100, 100, 100, 100};
            mMem.demandFixedRaw1 = {0, 0, 0, 0};
            mMem.demandFixedLeg0 = {50, 50, 50, 50};
            mMem.demandFixedLeg1 = {0, 0, 0, 0};
            mMem.demandFixedExp0 = {0, 0, 0, 0};
            mMem.demandFixedExp1 = {0, 0, 0, 0};
            mMem.ownerOffsets = {0};
            mMem.pieceOffsets = {0};
            mMem.valueReaderOffsets = {0};

            OpTableData tabMem;
            tabMem.atomCount = 5;
            tabMem.demandCount = 4;
            PgoProfileData profMem;
            profMem.warmupCycles = 1000;
            profMem.sampledCycles = 4000;
            for (int k = 0; k < 8; ++k)
            {
                OpTableRecord regW{};
                regW.opSymHash = fnv1a64("_reg_w_" + std::to_string(k));
                regW.demandId = 0;
                regW.condItemIdx = -1;
                regW.bodyWork = 1;
                regW.staticPrior = 0.05f;
                regW.enGroup = 8;
                regW.fixedMask = 1u;
                regW.flags = static_cast<uint8_t>(OpPgoClass::kWriteGuarded); // !isMem
                regW.staticExpWork = 64;
                mMem.demandFixedExp0[0] += 64;
                tabMem.ops.push_back(regW);
                profMem.opSamples.push_back(MappedOpSample{
                    .opSymHash = regW.opSymHash, .minFires = 80, .maxFires = 80, .isCommitEn = 1, .copyCount = 1, .sumFires = 80});

                OpTableRecord memW{};
                memW.opSymHash = fnv1a64("_mem_w_" + std::to_string(k));
                memW.demandId = 1;
                memW.condItemIdx = -1;
                memW.bodyWork = 2;
                memW.staticPrior = 0.05f;
                memW.enGroup = 1;
                memW.fixedMask = 1u;
                memW.flags = static_cast<uint8_t>(OpPgoClass::kWriteGuarded) | 0x08u; // isMem
                memW.staticExpWork = 64;
                mMem.demandFixedExp0[1] += 64;
                tabMem.ops.push_back(memW);
                profMem.opSamples.push_back(MappedOpSample{
                    .opSymHash = memW.opSymHash, .minFires = 80, .maxFires = 80, .isCommitEn = 1, .copyCount = 1, .sumFires = 80});

                OpTableRecord spRegW = regW;
                spRegW.opSymHash = fnv1a64("_sp_reg_w_" + std::to_string(k));
                spRegW.demandId = 2;
                spRegW.enGroup = 1;
                spRegW.flags = static_cast<uint8_t>(OpPgoClass::kWriteSparseGuarded);
                mMem.demandFixedExp0[2] += 64;
                tabMem.ops.push_back(spRegW);
                profMem.opSamples.push_back(MappedOpSample{
                    .opSymHash = spRegW.opSymHash, .minFires = 80, .maxFires = 80, .isCommitEn = 1, .copyCount = 1, .sumFires = 80});

                OpTableRecord ungrpRegW = regW;
                ungrpRegW.opSymHash = fnv1a64("_ungrp_reg_w_" + std::to_string(k));
                ungrpRegW.demandId = 3;
                ungrpRegW.enGroup = 1;
                ungrpRegW.flags = static_cast<uint8_t>(OpPgoClass::kWriteGuarded);
                mMem.demandFixedExp0[3] += 64;
                tabMem.ops.push_back(ungrpRegW);
                profMem.opSamples.push_back(MappedOpSample{
                    .opSymHash = ungrpRegW.opSymHash, .minFires = 80, .maxFires = 80, .isCommitEn = 1, .copyCount = 1, .sumFires = 80});
            }
            std::vector<uint32_t> assignMem = {0, 1, 2, 3, 4};
            CalibrateOptions memOpts{};
            memOpts.gammaEmp = 0.0;
            memOpts.autoCommScale = false;
            const auto mMemCal = calibratePostcutModel(mMem, tabMem, profMem, assignMem, 1, 256, memOpts);
            if (mMemCal.demandFixedExp0[1] <= 15ULL * mMemCal.demandFixedExp0[0])
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: kMemoryWritePort commit work did not exceed grouped scalar register write work");
            }
            if (mMemCal.demandFixedExp0[3] <= 10ULL * mMemCal.demandFixedExp0[2])
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: non-sparse kWriteGuarded (enGroup=1) did not carry guard-check floor over sparse kWriteSparseGuarded");
            }
        }
        // Test 10: 4x4 ridge calibration self-calibrates pgoBankedRowOps for both dense and sparse accumulate banks
        {
            constexpr uint32_t kNParts = 15; // part 0 isolated, parts 1..14 ordinary
            ModelData mBnk;
            mBnk.atomCount = kNParts;
            mBnk.atomSinkCount.assign(kNParts, 0u);
            mBnk.atomBankedCount.assign(kNParts, 0u);
            mBnk.atomDpicCalls.assign(kNParts, 0u);
            mBnk.atomDpicOperandBits.assign(kNParts, 0u);
            mBnk.atomDpicResultBits.assign(kNParts, 0u);
            mBnk.atomHgrWeights.assign(kNParts, {100, 100, 100, 100, 100, 100});
            mBnk.ownerOffsets = {0};
            mBnk.pieceOffsets = {0};
            mBnk.demandOffsets.push_back(0);
            OpTableData tabBnk;
            tabBnk.atomCount = kNParts;
            tabBnk.demandCount = kNParts - 1;
            PgoProfileData profBnkDense;
            profBnkDense.warmupCycles = 1000;
            profBnkDense.sampledCycles = 4000;
            profBnkDense.hasCleanPartTiming = true;
            std::vector<uint32_t> assignBnk(kNParts);
            for (uint32_t p = 0; p < kNParts; ++p) assignBnk[p] = p;

            // Create synthetic cut values between adjacent ordinary parts so recv/send comm vary independently
            mBnk.valueReaderOffsets.push_back(0);
            for (uint32_t p = 1; p < kNParts; ++p)
            {
                const uint32_t d = p - 1;
                mBnk.demandAtoms.push_back(p);
                mBnk.demandOffsets.push_back(static_cast<uint32_t>(mBnk.demandAtoms.size()));
                constexpr uint32_t kOpsPerDem = 16u;
                const uint32_t compOps = kOpsPerDem * (1600u + 400u * ((p * 5u) % 7u));
                const uint32_t bankedRows = 200u + 700u * ((p * 3u) % 6u);
                mBnk.atomBankedCount[p] = bankedRows;
                mBnk.demandStaticFull.push_back(compOps);
                mBnk.demandFixedRaw0.push_back(compOps);
                mBnk.demandFixedRaw1.push_back(0u);
                mBnk.demandFixedLeg0.push_back(compOps / 2u);
                mBnk.demandFixedLeg1.push_back(0u);
                mBnk.demandFixedExp0.push_back(static_cast<uint64_t>(compOps) * 32ULL);
                mBnk.demandFixedExp1.push_back(0ULL);

                // Emit 16 compute ops per demand with realistic emittedStmtQ4 so x0 (~25k..60k)
                // matches XiangShan partition scale relative to bankedRows (200..3700).
                const uint16_t stmtQ4 = static_cast<uint16_t>(16u * (2000u + 450u * ((p * 5u) % 7u)));
                const uint32_t firstOpRec = static_cast<uint32_t>(tabBnk.ops.size());
                for (uint32_t k = 0; k < kOpsPerDem; ++k)
                {
                    OpTableRecord opR{};
                    opR.opSymHash = fnv1a64("_bnk_op_" + std::to_string(p) + "_" + std::to_string(k));
                    opR.demandId = d;
                    opR.condItemIdx = -1;
                    opR.bodyWork = compOps / kOpsPerDem;
                    opR.staticPrior = 0.5f;
                    opR.fixedMask = 1u;
                    opR.flags = static_cast<uint8_t>(OpPgoClass::kCompute);
                    opR.staticExpWork = (compOps / kOpsPerDem) * 32u;
                    tabBnk.ops.push_back(opR);
                    profBnkDense.opSamples.push_back(MappedOpSample{
                        .opSymHash = opR.opSymHash,
                        .minFires = 2000,
                        .maxFires = 2000,
                        .isCommitEn = 0,
                        .copyCount = 1,
                        .emittedStmtQ4 = stmtQ4,
                        .sumFires = 2000});
                }

                const uint32_t dstP = (p % (kNParts - 1)) + 1u;
                const uint32_t width = 64u * (80u + 40u * (p % 4u));
                ValueEntry ve{.key = 100ULL + p, .writerAtom = p, .inferredOwner = wolvrix::lib::transform::kRepcutNoAtom, .width = width};
                mBnk.values.push_back(ve);
                mBnk.valueReaderAtoms.push_back(dstP);
                mBnk.valueReaderOffsets.push_back(static_cast<uint32_t>(mBnk.valueReaderAtoms.size()));
                const uint64_t vHash = fnv1a64("_bnk_val_" + std::to_string(p));
                ValueTableRecord vr{};
                vr.valSymHash = vHash;
                vr.writerOpRec = firstOpRec;
                vr.readerOffset = 0u;
                vr.readerCount = 0u;
                vr.staticTau = 0.25f;
                tabBnk.values.push_back(vr);
                profBnkDense.valSliceSamples.push_back(MappedValSliceSample{.valSymHash = vHash, .minFires = 1000u + 200u * (p % 5u)});
            }
            tabBnk.valueCount = static_cast<uint32_t>(tabBnk.values.size());

            // Compute exact baseline features and generate noise-free dense (3.2 ops/row) and sparse (0.12 ops/row) timings
            PgoProfileData profBnkSparse = profBnkDense;
            CalibrateOptions probeOpts{};
            probeOpts.autoCommScale = false;
            probeOpts.autoBankedRowOps = false;
            probeOpts.bankedRowOps = 0.0;
            probeOpts.gammaEmp = 0.0;
            probeOpts.autoGammaDpic = false;
            probeOpts.fixedGammaDpic = 0.0;
            const auto mRef = calibratePostcutModel(mBnk, tabBnk, profBnkDense, assignBnk, 1, 256, probeOpts);
            const auto refSum = evaluateFull(mRef, assignBnk, 1);
            const auto refCommEval = buildCommunicationEvaluator(mRef);
            std::map<uint64_t, std::string> refDummyOrigins;
            for (const auto &v : refCommEval.model().values) refDummyOrigins.emplace(v.key, "all");
            const auto refBund = grhsim32::cutExposure(refCommEval.evaluate(assignBnk, kMaxParts), 256, refDummyOrigins);
            ObjectiveParams zp = defaultObjectiveParamsForModel(mRef);
            zp.bankedRowOps = 0.0;
            zp.pgoRecvCommScale = 0.0;
            zp.pgoSendCommScale = 0.0;
            const auto zsc = computePhaseScores(refSum.parts, refBund.words, 1, zp, refSum.activeTotalWordUnits);
            constexpr double kScaleMs = 0.05; // 20 units/ms
            for (uint32_t p = 1; p < kNParts; ++p)
            {
                const auto &pm = refSum.parts[p];
                const double x0 = zsc.load0[p] + zsc.load1[p];
                const double actR = static_cast<double>(pm.activeRecvWordUnits) / static_cast<double>(kFlipRateScale);
                const double actS = static_cast<double>(pm.activeSentWordUnits) / static_cast<double>(kFlipRateScale);
                const double x1 = 10.0 * actR + 1.8 * static_cast<double>(pm.bundledRecvWords) + 0.20 * static_cast<double>(pm.unbundledRecvWords);
                const double x2 = 4.0 * actS + 0.20 * static_cast<double>(pm.uniqueSentWords);
                const double x3 = static_cast<double>(pm.banked);
                profBnkDense.partEvalMs[p] = kScaleMs * (x0 + 3.2 * x3);
                profBnkDense.partInputApplyMs[p] = kScaleMs * (0.6 * x1);
                profBnkDense.partUpdatePushMs[p] = kScaleMs * (0.5 * x2);
                profBnkSparse.partEvalMs[p] = kScaleMs * (x0 + 0.12 * x3);
                profBnkSparse.partInputApplyMs[p] = kScaleMs * (0.6 * x1);
                profBnkSparse.partUpdatePushMs[p] = kScaleMs * (0.5 * x2);
            }

            CalibrateOptions fitOpts{};
            fitOpts.gammaEmp = 0.0;
            fitOpts.autoGammaDpic = false;
            fitOpts.fixedGammaDpic = 0.0;
            fitOpts.autoCommScale = true;
            fitOpts.autoBankedRowOps = true;
            fitOpts.bankedRowOps = 0.5;
            CalibrateStats stDense{}, stSparse{};
            const auto mDense = calibratePostcutModel(mBnk, tabBnk, profBnkDense, assignBnk, 1, 256, fitOpts, &stDense);
            const auto mSparse = calibratePostcutModel(mBnk, tabBnk, profBnkSparse, assignBnk, 1, 256, fitOpts, &stSparse);
            if (!stDense.usedCalibratedBankedOps || mDense.pgoBankedRowOps < 2.2 || mDense.pgoBankedRowOps > 4.0)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: 4x4 ridge did not recover dense bankedRowOps (~3.2), got " +
                                         std::to_string(mDense.pgoBankedRowOps));
            }
            if (!stSparse.usedCalibratedBankedOps || mSparse.pgoBankedRowOps < 0.05 || mSparse.pgoBankedRowOps > 0.35)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: 4x4 ridge did not recover sparse bankedRowOps (~0.12), got " +
                                         std::to_string(mSparse.pgoBankedRowOps));
            }
        }
        // Test 11: Stage-2 isolation release keeps cold huge-static atom unisolated while isolating genuinely hot oversized atom
        {
            constexpr uint32_t kNA = 32;
            ModelData mRel;
            mRel.pgoCalibrated = true;
            mRel.atomCount = kNA;
            mRel.atomSinkCount.assign(kNA, 1u);
            mRel.atomBankedCount.assign(kNA, 0u);
            mRel.atomDpicCalls.assign(kNA, 0u);
            mRel.atomDpicOperandBits.assign(kNA, 0u);
            mRel.atomDpicResultBits.assign(kNA, 0u);
            mRel.atomHgrWeights.assign(kNA, {100, 100, 100, 100, 100, 100});
            mRel.ownerOffsets = {0};
            mRel.pieceOffsets = {0};
            mRel.valueReaderOffsets = {0};
            mRel.demandOffsets.push_back(0);
            for (uint32_t a = 0; a < kNA; ++a)
            {
                mRel.demandAtoms.push_back(a);
                mRel.demandOffsets.push_back(static_cast<uint32_t>(mRel.demandAtoms.size()));
                // Atom 0: huge static footprint (8x avg) but cold dynamic work (0.4x avg) -> must NOT be isolated!
                const uint32_t sf = (a == 0) ? 8000u : 1000u;
                const uint32_t dyn = (a == 0) ? 400u : 1000u;
                mRel.demandStaticFull.push_back(sf);
                mRel.demandFixedRaw0.push_back(sf);
                mRel.demandFixedRaw1.push_back(0u);
                mRel.demandFixedLeg0.push_back(dyn);
                mRel.demandFixedLeg1.push_back(0u);
                mRel.demandFixedExp0.push_back(static_cast<uint64_t>(dyn) * 64ULL);
                mRel.demandFixedExp1.push_back(0ULL);
            }
            ReweightHgrOptions rwRel{};
            rwRel.partitions = 8;
            rwRel.epsilonNum = 5;
            rwRel.epsilonDen = 100;
            const auto stRel = reweightHgrFromPgoModel(mRel, tmpDir / "rw_rel_cold", rwRel);
            if (!stRel.isolated.empty())
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: cold huge-static atom was spuriously isolated");
            }
            // Now make atom 1 genuinely hot (> 2x lane avg on axis0) -> MUST be isolated!
            mRel.demandFixedExp0[1] = 12000ULL * 64ULL;
            const auto stHot = reweightHgrFromPgoModel(mRel, tmpDir / "rw_rel_hot", rwRel);
            if (stHot.isolated.size() != 1 || stHot.isolated[0] != 1u)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: genuinely hot oversized atom was not isolated");
            }
        }
        // Test 12: Heavy high-degree twin-atom cluster contraction + adaptive staticBlend
        {
            if (contractionChunkCount(0.55, true) != 1u ||
                contractionChunkCount(0.70, true) != 2u ||
                contractionChunkCount(0.70, false) != 1u ||
                contractionChunkCount(1.20, true) != 3u)
                throw std::runtime_error("self-test failed: contraction chunk capacity budget");
            constexpr uint32_t kCluster = 1024;
            constexpr uint32_t kHot = 176;
            constexpr uint32_t kN = kCluster + kHot;
            ModelData mCon;
            mCon.pgoCalibrated = true;
            mCon.atomCount = kN;
            mCon.atomSinkCount.assign(kN, 1u);
            mCon.atomBankedCount.assign(kN, 0u);
            mCon.atomDpicCalls.assign(kN, 0u);
            mCon.atomDpicOperandBits.assign(kN, 0u);
            mCon.atomDpicResultBits.assign(kN, 0u);
            mCon.atomHgrWeights.assign(kN, {10, 10, 10, 10, 10, 10});
            mCon.ownerOffsets = {0};
            mCon.valueReaderOffsets = {0};
            // Demand 0: giant cold 1024-atom cone (sf=100k, dyn=2k)
            mCon.demandOffsets.push_back(0);
            for (uint32_t a = 0; a < kCluster; ++a) mCon.demandAtoms.push_back(a);
            mCon.demandOffsets.push_back(static_cast<uint32_t>(mCon.demandAtoms.size()));
            mCon.demandStaticFull.push_back(100000u);
            mCon.demandFixedRaw0.push_back(100000u);
            mCon.demandFixedRaw1.push_back(0u);
            mCon.demandFixedLeg0.push_back(2000u);
            mCon.demandFixedLeg1.push_back(0u);
            mCon.demandFixedExp0.push_back(2000ULL * 64ULL);
            mCon.demandFixedExp1.push_back(0ULL);
            // Mirror as piece 0 + add cross-cluster piece connecting atom 0 and atom kCluster
            mCon.pieceOffsets.push_back(0);
            for (uint32_t a = 0; a < kCluster; ++a) mCon.pieceAtoms.push_back(a);
            mCon.pieceOffsets.push_back(static_cast<uint32_t>(mCon.pieceAtoms.size()));
            mCon.pieceWeights.push_back(50000u);
            mCon.pieceAtoms.push_back(0u);
            mCon.pieceAtoms.push_back(kCluster);
            mCon.pieceOffsets.push_back(static_cast<uint32_t>(mCon.pieceAtoms.size()));
            mCon.pieceWeights.push_back(100u);
            // Demands 1..kHot: individual hot atoms (sf=500, dyn=500 -> total hot dyn=88k across 8 lanes = 11k/lane)
            for (uint32_t i = 0; i < kHot; ++i)
            {
                mCon.demandAtoms.push_back(kCluster + i);
                mCon.demandOffsets.push_back(static_cast<uint32_t>(mCon.demandAtoms.size()));
                mCon.demandStaticFull.push_back(500u);
                mCon.demandFixedRaw0.push_back(500u);
                mCon.demandFixedRaw1.push_back(0u);
                mCon.demandFixedLeg0.push_back(500u);
                mCon.demandFixedLeg1.push_back(0u);
                mCon.demandFixedExp0.push_back(500ULL * 64ULL);
                mCon.demandFixedExp1.push_back(0ULL);
            }
            ReweightHgrOptions rwCon{};
            rwCon.partitions = 8;
            rwCon.staticBlend = 0.45;
            const auto stCon = reweightHgrFromPgoModel(mCon, tmpDir / "rw_contract", rwCon);
            if (stCon.contractedAtoms != kCluster || stCon.contractedGroups == 0 ||
                !stCon.isolated.empty() || stCon.effectiveStaticBlend > 0.16 ||
                stCon.remainingNodes != stCon.contractedGroups + kHot)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: heavy-cone super-vertex contraction mismatch");
            }
            std::ifstream isoIn(tmpDir / "rw_contract" / "isolation_pgo.json");
            std::string isoTxt((std::istreambuf_iterator<char>(isoIn)), std::istreambuf_iterator<char>());
            if (isoTxt.find("\"contracted_groups\"") == std::string::npos)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: isolation_pgo.json missing contracted_groups");
            }
        }
        // Test 13: Empirical Bayes MAP 4x4 ridge prevents suppressor-variable bankedRowOps explosion
        //          under realistic hardware noise when banked is negatively correlated with x0 and
        //          has near-zero marginal correlation with yRtl, while still recovering noisy dense banks.
        {
            constexpr uint32_t kNParts = 17; // part 0 isolated, parts 1..16 ordinary
            ModelData mSup;
            mSup.atomCount = kNParts;
            mSup.atomSinkCount.assign(kNParts, 0u);
            mSup.atomBankedCount.assign(kNParts, 0u);
            mSup.atomDpicCalls.assign(kNParts, 0u);
            mSup.atomDpicOperandBits.assign(kNParts, 0u);
            mSup.atomDpicResultBits.assign(kNParts, 0u);
            mSup.atomHgrWeights.assign(kNParts, {100, 100, 100, 100, 100, 100});
            mSup.ownerOffsets = {0};
            mSup.pieceOffsets = {0};
            mSup.demandOffsets.push_back(0);
            OpTableData tabSup;
            tabSup.atomCount = kNParts;
            tabSup.demandCount = kNParts - 1;
            PgoProfileData profSupSparse;
            profSupSparse.warmupCycles = 1000;
            profSupSparse.sampledCycles = 4000;
            profSupSparse.hasCleanPartTiming = true;
            std::vector<uint32_t> assignSup(kNParts);
            for (uint32_t p = 0; p < kNParts; ++p) assignSup[p] = p;

            mSup.valueReaderOffsets.push_back(0);
            for (uint32_t p = 1; p < kNParts; ++p)
            {
                const uint32_t d = p - 1;
                mSup.demandAtoms.push_back(p);
                mSup.demandOffsets.push_back(static_cast<uint32_t>(mSup.demandAtoms.size()));
                constexpr uint32_t kOpsPerDem = 16u;
                const uint32_t compLevel = (p * 5u) % 8u;
                const uint32_t compOps = kOpsPerDem * (1400u + 450u * compLevel);
                // Negatively correlated with x0 (mirrors Stage-1 static balance)
                const uint32_t bankedRows = 300u + 500u * (7u - compLevel) + 150u * (p % 3u);
                mSup.atomBankedCount[p] = bankedRows;
                mSup.demandStaticFull.push_back(compOps);
                mSup.demandFixedRaw0.push_back(compOps);
                mSup.demandFixedRaw1.push_back(0u);
                mSup.demandFixedLeg0.push_back(compOps / 2u);
                mSup.demandFixedLeg1.push_back(0u);
                mSup.demandFixedExp0.push_back(static_cast<uint64_t>(compOps) * 32ULL);
                mSup.demandFixedExp1.push_back(0ULL);

                const uint16_t stmtQ4 = static_cast<uint16_t>(16u * (1800u + 500u * compLevel));
                const uint32_t firstOpRec = static_cast<uint32_t>(tabSup.ops.size());
                for (uint32_t k = 0; k < kOpsPerDem; ++k)
                {
                    OpTableRecord opR{};
                    opR.opSymHash = fnv1a64("_sup_op_" + std::to_string(p) + "_" + std::to_string(k));
                    opR.demandId = d;
                    opR.condItemIdx = -1;
                    opR.bodyWork = compOps / kOpsPerDem;
                    opR.staticPrior = 0.5f;
                    opR.fixedMask = 1u;
                    opR.flags = static_cast<uint8_t>(OpPgoClass::kCompute);
                    opR.staticExpWork = (compOps / kOpsPerDem) * 32u;
                    tabSup.ops.push_back(opR);
                    profSupSparse.opSamples.push_back(MappedOpSample{
                        .opSymHash = opR.opSymHash,
                        .minFires = 2000,
                        .maxFires = 2000,
                        .isCommitEn = 0,
                        .copyCount = 1,
                        .emittedStmtQ4 = stmtQ4,
                        .sumFires = 2000});
                }

                const uint32_t dstP = (p % (kNParts - 1)) + 1u;
                const uint32_t width = 64u * (80u + 40u * (p % 4u));
                ValueEntry ve{.key = 200ULL + p, .writerAtom = p, .inferredOwner = wolvrix::lib::transform::kRepcutNoAtom, .width = width};
                mSup.values.push_back(ve);
                mSup.valueReaderAtoms.push_back(dstP);
                mSup.valueReaderOffsets.push_back(static_cast<uint32_t>(mSup.valueReaderAtoms.size()));
                const uint64_t vHash = fnv1a64("_sup_val_" + std::to_string(p));
                ValueTableRecord vr{};
                vr.valSymHash = vHash;
                vr.writerOpRec = firstOpRec;
                vr.readerOffset = 0u;
                vr.readerCount = 0u;
                vr.staticTau = 0.25f;
                tabSup.values.push_back(vr);
                profSupSparse.valSliceSamples.push_back(MappedValSliceSample{.valSymHash = vHash, .minFires = 1000u + 250u * (p % 5u)});
            }
            tabSup.valueCount = static_cast<uint32_t>(tabSup.values.size());

            CalibrateOptions probeOpts{};
            probeOpts.autoCommScale = false;
            probeOpts.autoBankedRowOps = false;
            probeOpts.bankedRowOps = 0.0;
            probeOpts.gammaEmp = 0.0;
            probeOpts.autoGammaDpic = false;
            probeOpts.fixedGammaDpic = 0.0;
            const auto mRef = calibratePostcutModel(mSup, tabSup, profSupSparse, assignSup, 1, 256, probeOpts);
            const auto refSum = evaluateFull(mRef, assignSup, 1);
            const auto refCommEval = buildCommunicationEvaluator(mRef);
            std::map<uint64_t, std::string> refDummyOrigins;
            for (const auto &v : refCommEval.model().values) refDummyOrigins.emplace(v.key, "all");
            const auto refBund = grhsim32::cutExposure(refCommEval.evaluate(assignSup, kMaxParts), 256, refDummyOrigins);
            ObjectiveParams zp = defaultObjectiveParamsForModel(mRef);
            zp.bankedRowOps = 0.0;
            zp.pgoRecvCommScale = 0.0;
            zp.pgoSendCommScale = 0.0;
            const auto zsc = computePhaseScores(refSum.parts, refBund.words, 1, zp, refSum.activeTotalWordUnits);
            constexpr double kScaleMs = 0.05;
            for (uint32_t p = 1; p < kNParts; ++p)
            {
                const auto &pm = refSum.parts[p];
                const double x0 = zsc.load0[p] + zsc.load1[p];
                const double actR = static_cast<double>(pm.activeRecvWordUnits) / static_cast<double>(kFlipRateScale);
                const double actS = static_cast<double>(pm.activeSentWordUnits) / static_cast<double>(kFlipRateScale);
                const double x1 = 10.0 * actR + 1.8 * static_cast<double>(pm.bundledRecvWords) + 0.20 * static_cast<double>(pm.unbundledRecvWords);
                const double x2 = 4.0 * actS + 0.20 * static_cast<double>(pm.uniqueSentWords);
                const double x3 = static_cast<double>(pm.banked);
                // Steep slope + negative intercept + CPI noise that would trigger suppressor blowup in naive centered OLS
                const double noise = 4500.0 * std::sin(static_cast<double>(p) * 2.13);
                profSupSparse.partEvalMs[p] = std::max(50.0, kScaleMs * (1.25 * x0 - 9000.0 + 0.15 * x3 + noise));
                profSupSparse.partInputApplyMs[p] = kScaleMs * (0.45 * x1);
                profSupSparse.partUpdatePushMs[p] = kScaleMs * (0.55 * x2);
            }
            CalibrateOptions supOpts{};
            supOpts.gammaEmp = 0.0;
            supOpts.autoGammaDpic = false;
            supOpts.fixedGammaDpic = 0.0;
            supOpts.autoCommScale = true;
            supOpts.autoBankedRowOps = true;
            supOpts.bankedRowOps = 0.5;
            const auto mSupCal = calibratePostcutModel(mSup, tabSup, profSupSparse, assignSup, 1, 256, supOpts);
            if (!(mSupCal.pgoBankedRowOps <= 0.85))
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error(
                    "self-test failed: noisy suppressor inflated pgoBankedRowOps=" +
                    std::to_string(mSupCal.pgoBankedRowOps));
            }
            // Test 14: Verify independent-prior Bayesian MAP respects monotonicity on recv comm scale
            // when x2 (send) has an unrelated high slope under noise (no data-peeking shared prior).
            PgoProfileData profMono = profSupSparse;
            for (uint32_t p = 1; p < kNParts; ++p)
            {
                const auto &pm = refSum.parts[p];
                const double x0 = zsc.load0[p] + zsc.load1[p];
                const double actR = static_cast<double>(pm.activeRecvWordUnits) / static_cast<double>(kFlipRateScale);
                const double actS = static_cast<double>(pm.activeSentWordUnits) / static_cast<double>(kFlipRateScale);
                const double x1 = 10.0 * actR + 1.8 * static_cast<double>(pm.bundledRecvWords) + 0.20 * static_cast<double>(pm.unbundledRecvWords);
                const double x2 = 4.0 * actS + 0.20 * static_cast<double>(pm.uniqueSentWords);
                const double noise = 3000.0 * std::cos(static_cast<double>(p) * 1.77);
                // Small true recv (0.25x), large true send (2.0x), small explicit ia/up (0.15x)
                profMono.partEvalMs[p] = std::max(50.0, kScaleMs * (x0 + 0.10 * x1 + 1.85 * x2 + noise));
                profMono.partInputApplyMs[p] = kScaleMs * (0.15 * x1);
                profMono.partUpdatePushMs[p] = kScaleMs * (0.15 * x2);
            }
            const auto mMono = calibratePostcutModel(mSup, tabSup, profMono, assignSup, 1, 256, supOpts);
            if (!(mMono.pgoRecvCommScale <= 0.50))
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error(
                    "self-test failed: noisy send slope leaked into pgoRecvCommScale=" +
                    std::to_string(mMono.pgoRecvCommScale));
            }
            // Test 15: Verify 1-step shared-mode-normalized correlated Gaussian comm prior:
            //   (A) On a machine with shared indirect coherency cost (+0.45 recv, +0.55 send) and moderate noise
            //       where low-SNR x2 is weaker than x1, borrows strength from x1 so send does not collapse to prSend=0.15.
            //   (B) On a machine with zero indirect eval-side comm cost (0.0 recv, 0.0 send), introduces zero upward bias.
            //   (C) Under heavy noisy upward drift on both x1 and x2 simultaneously, shared (+,+) mode keeps exact
            //       unit-variance ridge shrinkage (no 1+rho variance blowup).
            PgoProfileData profSharedCoh = profSupSparse;
            PgoProfileData profZeroInd = profSupSparse;
            PgoProfileData profUpDrift = profSupSparse;
            for (uint32_t p = 1; p < kNParts; ++p)
            {
                const auto &pm = refSum.parts[p];
                const double x0 = zsc.load0[p] + zsc.load1[p];
                const double actR = static_cast<double>(pm.activeRecvWordUnits) / static_cast<double>(kFlipRateScale);
                const double actS = static_cast<double>(pm.activeSentWordUnits) / static_cast<double>(kFlipRateScale);
                const double x1 = 10.0 * actR + 1.8 * static_cast<double>(pm.bundledRecvWords) + 0.20 * static_cast<double>(pm.unbundledRecvWords);
                const double x2 = 4.0 * actS + 0.20 * static_cast<double>(pm.uniqueSentWords);
                const double noise = 750.0 * std::cos(static_cast<double>(p) * 1.77);
                profSharedCoh.partEvalMs[p] = std::max(50.0, kScaleMs * (x0 + 0.45 * x1 + 0.55 * x2 + noise));
                profSharedCoh.partInputApplyMs[p] = kScaleMs * (0.15 * x1);
                profSharedCoh.partUpdatePushMs[p] = kScaleMs * (0.15 * x2);

                const double noiseZero = 500.0 * std::sin(static_cast<double>(p) * 2.13);
                profZeroInd.partEvalMs[p] = std::max(50.0, kScaleMs * (x0 + noiseZero));
                profZeroInd.partInputApplyMs[p] = kScaleMs * (0.15 * x1);
                profZeroInd.partUpdatePushMs[p] = kScaleMs * (0.15 * x2);

                const double noiseHeavy = 3500.0 * std::sin(static_cast<double>(p) * 1.37);
                profUpDrift.partEvalMs[p] = std::max(50.0, kScaleMs * (x0 + 0.70 * x1 + 1.10 * x2 + noiseHeavy));
                profUpDrift.partInputApplyMs[p] = kScaleMs * (0.15 * x1);
                profUpDrift.partUpdatePushMs[p] = kScaleMs * (0.15 * x2);
            }
            const auto mSharedCoh = calibratePostcutModel(mSup, tabSup, profSharedCoh, assignSup, 1, 256, supOpts);
            const auto mZeroInd = calibratePostcutModel(mSup, tabSup, profZeroInd, assignSup, 1, 256, supOpts);
            const auto mUpDrift = calibratePostcutModel(mSup, tabSup, profUpDrift, assignSup, 1, 256, supOpts);
            if (!(mSharedCoh.pgoSendCommScale >= 0.45 && mSharedCoh.pgoRecvCommScale >= 0.40))
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error(
                    "self-test failed: hierarchical comm prior failed to pool shared indirect coherency cost: recv=" +
                    std::to_string(mSharedCoh.pgoRecvCommScale) + " send=" + std::to_string(mSharedCoh.pgoSendCommScale));
            }
            if (!(mZeroInd.pgoRecvCommScale <= 0.25 && mZeroInd.pgoSendCommScale <= 0.30))
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error(
                    "self-test failed: hierarchical comm prior biased zero-indirect-cost machine upward: recv=" +
                    std::to_string(mZeroInd.pgoRecvCommScale) + " send=" + std::to_string(mZeroInd.pgoSendCommScale));
            }
            if (!(mUpDrift.pgoRecvCommScale <= 0.55 && mUpDrift.pgoSendCommScale <= 0.75))
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error(
                    "self-test failed: shared-mode-normalized comm prior inflated under heavy noise: recv=" +
                    std::to_string(mUpDrift.pgoRecvCommScale) + " send=" + std::to_string(mUpDrift.pgoSendCommScale));
            }
        }
        // Test 16: Supernode-tagged compute ops decode packed isCommitEn=(snCode<<1) cleanly while preserving
        //          exact emittedStmtQ4 work, and kWriteGuarded commit enables capture non-linear Bernoulli
        //          4*p*(1-p) branch misprediction (so 50%-toggling enable exceeds midpoint of 0% and 100%).
        {
            ModelData mSn;
            mSn.atomCount = 5;
            mSn.atomSinkCount.assign(5, 1u);
            mSn.atomBankedCount.assign(5, 0u);
            mSn.atomDpicCalls.assign(5, 0u);
            mSn.atomDpicOperandBits.assign(5, 0u);
            mSn.atomDpicResultBits.assign(5, 0u);
            mSn.atomHgrWeights.assign(5, {10, 10, 10, 10, 10, 10});
            mSn.ownerOffsets = {0};
            mSn.pieceOffsets = {0};
            mSn.valueReaderOffsets = {0};
            mSn.demandOffsets = {0, 1, 2, 3, 4};
            mSn.demandAtoms = {1, 2, 3, 4};
            mSn.demandStaticFull = {100, 100, 100, 100};
            mSn.demandFixedRaw0 = {100, 100, 100, 100};
            mSn.demandFixedRaw1 = {0, 0, 0, 0};
            mSn.demandFixedLeg0 = {50, 50, 50, 50};
            mSn.demandFixedLeg1 = {0, 0, 0, 0};
            mSn.demandFixedExp0 = {64, 64, 64, 64};
            mSn.demandFixedExp1 = {0, 0, 0, 0};

            OpTableData tabSn;
            tabSn.atomCount = 5;
            tabSn.demandCount = 4;
            for (uint32_t d = 0; d < 4; ++d)
            {
                OpTableRecord rec{};
                rec.opSymHash = fnv1a64("_sn_test_op_" + std::to_string(d));
                rec.demandId = d;
                rec.condItemIdx = -1;
                rec.bodyWork = 1;
                rec.staticPrior = (d == 1) ? 0.0f : ((d == 2) ? 0.5f : 1.0f);
                rec.enGroup = 1;
                rec.fixedMask = 1u;
                rec.flags = static_cast<uint8_t>((d == 0) ? OpPgoClass::kCompute : OpPgoClass::kWriteGuarded);
                rec.staticExpWork = 64;
                tabSn.ops.push_back(rec);
            }

            PgoProfileData profSn;
            profSn.warmupCycles = 1000;
            profSn.sampledCycles = 4000;
            // Demand 0: 52-statement compute op with packed snCode=16 in isCommitEn=(16<<1): bit0==0 -> compute!
            profSn.opSamples.push_back(MappedOpSample{
                .opSymHash = tabSn.ops[0].opSymHash,
                .minFires = 2000,
                .maxFires = 2000,
                .isCommitEn = static_cast<uint8_t>(16u << 1u),
                .copyCount = 1,
                .emittedStmtQ4 = 52u * 16u,
                .sumFires = 2000});
            // Demands 1, 2, 3: kWriteGuarded at p=0%, p=50% (max Bernoulli mispredict), p=100%
            profSn.opSamples.push_back(MappedOpSample{
                .opSymHash = tabSn.ops[1].opSymHash, .minFires = 0, .maxFires = 0, .isCommitEn = 1, .copyCount = 1, .sumFires = 0});
            profSn.opSamples.push_back(MappedOpSample{
                .opSymHash = tabSn.ops[2].opSymHash, .minFires = 2000, .maxFires = 2000, .isCommitEn = 1, .copyCount = 1, .sumFires = 2000});
            profSn.opSamples.push_back(MappedOpSample{
                .opSymHash = tabSn.ops[3].opSymHash, .minFires = 4000, .maxFires = 4000, .isCommitEn = 1, .copyCount = 1, .sumFires = 4000});

            std::vector<uint32_t> assignSn = {0, 1, 2, 3, 4};
            CalibrateOptions snOpts{};
            snOpts.lambda = 0.0;
            snOpts.gammaEmp = 0.0;
            snOpts.autoCommScale = false;
            snOpts.autoGammaDpic = false;
            snOpts.fixedGammaDpic = 0.0;
            const auto mSnCal = calibratePostcutModel(mSn, tabSn, profSn, assignSn, 1, 256, snOpts);
            auto transferOptions = snOpts;
            transferOptions.bitmaskBoundary = true;
            transferOptions.transfer = true;
            const auto moved = calibratePostcutModel(mSn, tabSn, profSn, assignSn, 1, 256, transferOptions);
            if (moved.demandFixedExp0[0] != static_cast<uint64_t>(std::llround(
                    64.0 * ((0.50 * 39.2 + 40.0 / 16) * 0.50 + 0.02))))
                throw std::runtime_error("packed dispatch transfer cost mismatch");
            auto withInline = tabSn;
            auto inlined = tabSn.ops.front();
            inlined.opSymHash = fnv1a64("_sn_test_inline");
            inlined.auxLinkRec = 0;
            inlined.bodyWork = 8;
            inlined.staticExpWork = 0;
            withInline.ops.push_back(inlined);
            const auto priced = calibratePostcutModel(mSn, withInline, profSn, assignSn, 1, 256, transferOptions);
            if (priced.demandFixedExp0[0] != moved.demandFixedExp0[0] + 32)
                throw std::runtime_error("inlined body must use its consumer rate");
            writeBinaryModel(priced, tmpDir / "transfer.bin");
            const auto restored = readBinaryModel(tmpDir / "transfer.bin");
            if (!defaultObjectiveParamsForModel(restored).pgoLayoutTransfer ||
                mSnCal.pgoLayoutTransfer || pgoStaticRecvBasis(4, 100, true) != 5.0 ||
                pgoStaticRecvBasis(4, 100, true, true) != 126.0)
                throw std::runtime_error("layout transfer receiver basis mismatch");
            // snCode=16, wStmt=52 -> effW = 20 + 0.60*32 = 39.2; (0.85*39.2 + 20/16)*0.50 + 0.02 = 17.305 units
            if (!(mSnCal.demandFixedExp0[0] > 64ULL * 16ULL && mSnCal.demandFixedExp0[0] < 64ULL * 20ULL))
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: packed snCode compute op emittedStmtQ4 work mismatch");
            }
            if (!(2ULL * mSnCal.demandFixedExp0[2] > mSnCal.demandFixedExp0[1] + mSnCal.demandFixedExp0[3] + 100ULL))
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: kWriteGuarded 50% Bernoulli misprediction concavity missing");
            }

            // Test 17: nonSingleEvalAtoms OpTable/ModelData round-trip, additive two-eval overhead,
            //          bitmask-boundary recv hinge relaxation, and banked overflow hinge preservation.
            if (pgoBankedOverflowHinge(3500ULL, 100000.0) <= 0.0 ||
                pgoBundledRecvOverflowHinge(3000ULL, 100000.0, true) != 0.0 ||
                pgoBundledRecvOverflowHinge(3000ULL, 100000.0, false) <= 0.0)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: banked/bundled-recv hinge bitmaskBoundary guard mismatch");
            }
            tabSn.nonSingleEvalAtoms = {1u, 3u};
            const auto opTabPath = tmpDir / "nse_optab.bin";
            writeOpTable(tabSn, opTabPath);
            const auto tabSnRead = readOpTable(opTabPath);
            if (tabSnRead.nonSingleEvalAtoms != tabSn.nonSingleEvalAtoms)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: OpTableData nonSingleEvalAtoms round-trip mismatch");
            }
            snOpts.bitmaskBoundary = true;
            const auto mNseCal = calibratePostcutModel(mSn, tabSnRead, profSn, assignSn, 1, 256, snOpts);
            const auto nseModelPath = tmpDir / "nse_model.bin";
            writeBinaryModel(mNseCal, nseModelPath);
            const auto mNseRead = readBinaryModel(nseModelPath);
            if (!mNseRead.pgoBitmaskBoundary ||
                !mNseRead.isAtomNonSingleEval(1u) ||
                mNseRead.isAtomNonSingleEval(2u) ||
                !mNseRead.isAtomNonSingleEval(3u))
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: ModelData atomNonSingleEval binary round-trip mismatch");
            }
            const auto sumSplit = evaluateFull(mNseRead, std::vector<uint32_t>{0, 1, 2, 3, 4}, 1);
            const auto sumColoc = evaluateFull(mNseRead, std::vector<uint32_t>{0, 1, 2, 1, 4}, 1);
            const auto psSplit = computePhaseScores(
                sumSplit.parts, 0ULL, 1, defaultObjectiveParamsForModel(mNseRead), 0ULL, 0ULL);
            const auto psColoc = computePhaseScores(
                sumColoc.parts, 0ULL, 1, defaultObjectiveParamsForModel(mNseRead), 0ULL, 0ULL);
            const auto psBase = computePhaseScores(
                evaluateFull(mSnCal, std::vector<uint32_t>{0, 1, 2, 3, 4}, 1).parts,
                0ULL, 1, defaultObjectiveParamsForModel(mSnCal), 0ULL, 0ULL);
            const double expectedTwoEvalAdd =
                pgoTwoEvalOverheadUnits(sumSplit.parts[1], /*ordMeanStatic=*/0.0, /*pgoLedger=*/true);
            if (expectedTwoEvalAdd < 50.0 ||
                std::abs((psSplit.load0[1] + psSplit.load1[1]) -
                         ((psBase.load0[1] + psBase.load1[1]) + expectedTwoEvalAdd)) > 1e-3 ||
                std::abs((psSplit.load0[2] + psSplit.load1[2]) -
                         (psBase.load0[2] + psBase.load1[2])) > 1e-6)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: pgoTwoEvalOverheadUnits did not apply additive dual-phase dispatch cost");
            }
            if (sumColoc.parts[1].nonSingleEvalAtoms != 2u || sumColoc.parts[3].nonSingleEvalAtoms != 0u ||
                psColoc.sumAll + 49.0 >= psSplit.sumAll)
            {
                std::filesystem::remove_all(tmpDir);
                throw std::runtime_error("self-test failed: co-locating nonSingleEvalAtoms counts mismatch");
            }
        }
    }
    std::filesystem::remove_all(tmpDir);

    std::cout << "grhsim32_pgo_calibrate self-test PASSED\n";
    return 0;
}

} // namespace

int main(int argc, char **argv)
{
    try
    {
        if (argc >= 2 && std::string(argv[1]) == "self-test")
            return runSelfTest();

        if (argc >= 4 && std::string(argv[1]) == "reweight-hgr")
        {
            const std::filesystem::path inModelPath = argv[2];
            const std::filesystem::path outDir = argv[3];
            ReweightHgrOptions rwOpts{};
            std::filesystem::path staticTable, activityPath;
            bool bitmaskPrior = false;
            for (int i = 4; i < argc; ++i)
            {
                const std::string arg = argv[i];
                auto needVal = [&]() -> std::string {
                    if (i + 1 >= argc) throw std::runtime_error("missing value for " + arg);
                    return argv[++i];
                };
                if (arg == "--partitions") rwOpts.partitions = static_cast<uint32_t>(std::stoul(needVal()));
                else if (arg == "--epsilon")
                {
                    const std::string s = needVal();
                    const auto slash = s.find('/');
                    if (slash != std::string::npos)
                    {
                        rwOpts.epsilonNum = std::stoull(s.substr(0, slash));
                        rwOpts.epsilonDen = std::stoull(s.substr(slash + 1));
                    }
                    else
                    {
                        const double eps = std::stod(s);
                        rwOpts.epsilonDen = 10000;
                        rwOpts.epsilonNum = static_cast<uint64_t>(std::llround(eps * 10000.0));
                    }
                }
                else if (arg == "--alpha-raw") rwOpts.alphaRaw = std::stod(needVal());
                else if (arg == "--static-blend") rwOpts.staticBlend = std::stod(needVal());
                else if (arg == "--hot-blend") rwOpts.hotBlend = std::stod(needVal());
                else if (arg == "--comm-blend") rwOpts.commBlend = std::stod(needVal());
                else if (arg == "--layout-transfer") rwOpts.transfer = true;
                else if (arg == "--activity-model") activityPath = needVal();
                else if (arg == "--static-op-table") staticTable = needVal();
                else if (arg == "--bitmask-boundary") bitmaskPrior = true;
                else if (arg == "--piece-static-floor") rwOpts.pieceStaticFloor = std::stod(needVal());
                else if (arg == "--state-edge-scale") rwOpts.stateEdgeScale = std::stod(needVal());
                else if (arg == "--state-static-floor") rwOpts.stateStaticFloor = std::stod(needVal());
                else if (arg == "--preserve-isolation") rwOpts.forceIsolated = readIsolatedFromJson(needVal());
                else if (arg == "--out-model") rwOpts.outModelPath = needVal();
                else throw std::runtime_error("unknown reweight-hgr option: " + arg);
            }
            if (rwOpts.outModelPath.empty())
                rwOpts.outModelPath = outDir / "postcut_model_pgo_p2.bin";

            auto m = readBinaryModel(inModelPath);
            if (!staticTable.empty())
                applyStaticPrior(m, readOpTable(staticTable), bitmaskPrior);
            else if (bitmaskPrior)
                throw std::runtime_error("reweight-hgr --bitmask-boundary requires --static-op-table");
            const auto st = activityPath.empty()
                ? reweightHgrFromPgoModel(m, outDir, rwOpts)
                : reweightHgrFromPgoModel(readBinaryModel(activityPath), outDir, rwOpts, &m);
            std::cout << "PGO_REWEIGHT_HGR nodes=" << st.nodes
                      << " edges=" << st.edges
                      << " (pieces=" << st.pieceEdges << " state=" << st.stateEdges << ")"
                      << " remaining_nodes=" << st.remainingNodes
                      << " remaining_edges=" << st.remainingEdges
                      << " contracted_atoms=" << st.contractedAtoms
                      << " contracted_groups=" << st.contractedGroups
                      << " static_blend=" << st.effectiveStaticBlend
                      << " isolated=[";
            for (std::size_t i = 0; i < st.isolated.size(); ++i)
                std::cout << (i ? "," : "") << st.isolated[i];
            std::cout << "] axis0_total=" << st.axisTotals[0]
                      << " axis1_total=" << st.axisTotals[1]
                      << " axis0_max=" << st.axisMax[0]
                      << " axis1_max=" << st.axisMax[1] << std::endl;
            return 0;
        }

        if (argc < 10 || std::string(argv[1]) != "calibrate")
        {
            std::cerr << "Usage:\n"
                      << "  " << argv[0] << " self-test\n"
                      << "  " << argv[0]
                      << " calibrate <in_postcut_model.bin> <op_table.bin> <pgo_profile.bin>"
                      << " <stage1_assign.txt> <isolated_count> <max_bundle_bits>"
                      << " <out_postcut_model_pgo.bin> <report.json>"
                      << " [--layout-transfer] [--activity-model <output>] [--lambda 0.05] [--banked-ops auto|<val>] [--gamma-dpic auto|<val>]\n"
                      << "  " << argv[0]
                      << " reweight-hgr <in_postcut_model_pgo.bin> <out_dir>"
                      << " [--partitions 32] [--epsilon 5/100] [--static-blend 0.45]"
                      << " [--layout-transfer] [--activity-model <input>] [--static-op-table <file> [--bitmask-boundary]]"
                      << " [--hot-blend 0.45] [--comm-blend 0.45] [--piece-static-floor 0.25]"
                      << " [--state-edge-scale 16] [--state-static-floor 0.05]"
                      << " [--preserve-isolation <isolation.json>] [--out-model <path>]\n";
            return 2;
        }

        const std::filesystem::path inModelPath = argv[2];
        const std::filesystem::path opTablePath = argv[3];
        const std::filesystem::path profilePath = argv[4];
        const std::filesystem::path stage1AssignPath = argv[5];
        const auto isolatedCount = static_cast<uint32_t>(std::stoul(argv[6]));
        const auto maxBundleBits = static_cast<uint32_t>(std::stoul(argv[7]));
        const std::filesystem::path outModelPath = argv[8];
        const std::filesystem::path reportPath = argv[9];

        CalibrateOptions opts{};
        for (int i = 10; i < argc; ++i)
        {
            const std::string arg = argv[i];
            auto needVal = [&]() -> std::string {
                if (i + 1 >= argc) throw std::runtime_error("missing value for " + arg);
                return argv[++i];
            };
            if (arg == "--layout-transfer") opts.transfer = true;
            else if (arg == "--activity-model") opts.activityModelPath = needVal();
            else if (arg == "--lambda") opts.lambda = std::stod(needVal());
            else if (arg == "--banked-ops")
            {
                const std::string v = needVal();
                if (v == "auto") opts.autoBankedRowOps = true;
                else { opts.autoBankedRowOps = false; opts.bankedRowOps = std::stod(v); }
            }
            else if (arg == "--gamma-emp") opts.gammaEmp = std::stod(needVal());
            else if (arg == "--rho-min") opts.rhoMin = std::stod(needVal());
            else if (arg == "--rho-max") opts.rhoMax = std::stod(needVal());
            else if (arg == "--comm-scale")
            {
                const std::string v = needVal();
                if (v == "auto") opts.autoCommScale = true;
                else if (v == "fixed") opts.autoCommScale = false;
                else throw std::runtime_error("invalid --comm-scale value (expected auto or fixed): " + v);
            }
            else if (arg == "--gamma-dpic")
            {
                const std::string v = needVal();
                if (v == "auto") opts.autoGammaDpic = true;
                else { opts.autoGammaDpic = false; opts.fixedGammaDpic = std::stod(v); }
            }
            else if (arg == "--bitmask-boundary")
            {
                opts.bitmaskBoundary = true;
            }
            else
            {
                throw std::runtime_error("unknown option: " + arg);
            }
        }

        const auto inModel = readBinaryModel(inModelPath);
        const auto opTable = readOpTable(opTablePath);
        const auto prof = readPgoProfile(profilePath);
        const auto stage1Assign = readAssignmentText(stage1AssignPath, inModel.atomCount);

        CalibrateStats stats{};
        const auto pgoModel = calibratePostcutModel(
            inModel, opTable, prof, stage1Assign, isolatedCount, maxBundleBits, opts, &stats);

        writeBinaryModel(pgoModel, outModelPath);
        writeCalibrationReport(
            reportPath, inModel, pgoModel, prof, stage1Assign, isolatedCount, maxBundleBits, opts, stats);

        std::cout << std::fixed << std::setprecision(4)
                  << "PGO_CALIBRATE sampled_cycles=" << prof.sampledCycles
                  << " ops_mapped=" << (stats.opsComputeDirect + stats.opsComputeConsProp + stats.opsComputeProdProp +
                                        stats.opsWriteDirect + stats.opsWriteProp)
                  << "/" << stats.opsTotal
                  << " dpi_timed=" << stats.opsDpicTimed << "/" << stats.opsDpicTotal
                  << " direct_dpi=" << (stats.usedDirectDpiTiming ? 1 : 0)
                  << " clean_timing=" << (stats.usedCleanPartTiming ? 1 : 0)
                  << " gamma_dpic=" << pgoModel.pgoGammaDpic
                  << " recv_comm_scale=" << pgoModel.pgoRecvCommScale
                  << " send_comm_scale=" << pgoModel.pgoSendCommScale
                  << " ridge_comm=" << (stats.usedRidgeCommRegression ? 1 : 0)
                  << " spearman_rho=" << stats.staticSpearmanRho << "->" << stats.pgoSpearmanRho
                  << " pearson_r=" << stats.staticPearsonR << "->" << stats.pgoPearsonR
                  << std::endl;
        return 0;
    }
    catch (const std::exception &ex)
    {
        std::cerr << "grhsim32_pgo_calibrate error: " << ex.what() << "\n";
        return 1;
    }
}
